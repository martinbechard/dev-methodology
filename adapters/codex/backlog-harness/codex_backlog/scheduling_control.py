"""Safely bridge same-origin dashboard requests to one live harness control inbox."""
from __future__ import annotations

from .notifications import report_failure

import json
import fcntl
import os
from pathlib import Path
import re
import secrets
import threading
import time


REQUEST_FIELDS = {"schema_version", "request_id", "expected_run", "expected_revision", "capacity"}
REQUEST_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
RUN_ID = re.compile(r"[0-9a-f]{32}")


class SchedulingControlError(ValueError):
    """Carry the bounded HTTP status for a rejected control request."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _integer(value, minimum=0, maximum=None):
    return (isinstance(value, int) and not isinstance(value, bool) and value >= minimum
            and (maximum is None or value <= maximum))


def _request(value):
    if not isinstance(value, dict) or set(value) != REQUEST_FIELDS:
        return None
    if (value.get("schema_version") != 1 or not isinstance(value.get("request_id"), str)
            or REQUEST_ID.fullmatch(value["request_id"]) is None
            or not isinstance(value.get("expected_run"), str) or (value["expected_run"] != "next" and RUN_ID.fullmatch(value["expected_run"]) is None)
            or not _integer(value.get("expected_revision")) or not _integer(value.get("capacity"), 1, 8)):
        return None
    return {key: value[key] for key in ("schema_version", "request_id", "expected_run", "expected_revision", "capacity")}


def _runtime(value, require_fresh=True):
    if not isinstance(value, dict) or value.get("available") is not True:
        return None
    heartbeat, interval = value.get("heartbeat"), value.get("heartbeat_interval")
    if (not isinstance(heartbeat, (int, float)) or isinstance(heartbeat, bool)
            or not isinstance(interval, (int, float)) or isinstance(interval, bool) or interval <= 0):
        return None
    run = value.get("run")
    revision = value.get("scheduling_revision")
    mode = value.get("scheduling_mode")
    selected = value.get("selected_capacity")
    effective = value.get("effective_capacity")
    active = value.get("active_item_count")
    transition = value.get("scheduling_transition")
    request_id = value.get("scheduling_request_id")
    if (not isinstance(run, str) or RUN_ID.fullmatch(run) is None or not _integer(revision)
            or mode not in {"solo", "parallel"} or not _integer(selected, 1, 8)
            or not _integer(effective, 1, 8) or not _integer(active)
            or transition not in {"applied", "draining"}
            or (request_id is not None and (not isinstance(request_id, str) or REQUEST_ID.fullmatch(request_id) is None))
            or (mode == "solo") != (selected == 1)
            or effective != selected or (transition == "draining") != (active > effective)):
        return None
    result = {"run": run, "revision": revision, "request_id": request_id, "mode": mode,
            "selected_capacity": selected, "effective_capacity": effective,
            "active_item_count": active, "transition": transition, "heartbeat": heartbeat}
    if require_fresh and (time.time() - heartbeat > 3 * interval or value.get("status") in {"Stopped", "Stopping"}):
        return None
    return result


class SchedulingControlBridge:
    """Publish one durable request and project its acknowledgement without controlling workers."""

    def __init__(self, state_dir: Path | None):
        self.state_dir = state_dir
        self.control_dir = state_dir / "control" if state_dir is not None else None
        self.csrf = secrets.token_urlsafe(32)
        self.lock = threading.Lock()

    @staticmethod
    def _read(path: Path, maximum=16_384):
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(path, flags)
            try:
                stat = os.fstat(descriptor)
                if stat.st_size > maximum:
                    raise ValueError("The saved scheduling record exceeds the size limit")
                content = b""
                while len(content) <= maximum:
                    chunk = os.read(descriptor, min(4096, maximum + 1 - len(content)))
                    if not chunk:
                        break
                    content += chunk
            finally:
                os.close(descriptor)
            return json.loads(content)
        except FileNotFoundError:
            return None

    def _available(self):
        return (self.control_dir is not None and self.state_dir is not None
                and self.state_dir.is_dir() and not self.state_dir.is_symlink()
                and (not self.control_dir.exists() or self.control_dir.is_dir()) and not self.control_dir.is_symlink())

    @staticmethod
    def _result(value):
        if not isinstance(value, dict) or set(value) != {"schema_version", "request_id", "expected_run",
                "expected_revision", "request", "status", "capacity", "mode", "revision", "reason",
                "completed_at"}:
            return None
        request = _request(value.get("request"))
        if (value.get("schema_version") != 1 or request is None or value.get("status") not in {"applied", "rejected"}
                or value.get("request_id") != request["request_id"]
                or value.get("expected_run") != request["expected_run"]
                or value.get("expected_revision") != request["expected_revision"]
                or not _integer(value.get("revision")) or not isinstance(value.get("completed_at"), str)
                or not value["completed_at"].isdigit()
                or (value.get("reason") is not None and (not isinstance(value["reason"], str) or re.fullmatch(r"[a-z0-9_]{1,80}", value["reason"]) is None))):
            return None
        if value["status"] == "applied":
            if not _integer(value.get("capacity"), 1, 8) or value.get("mode") != ("solo" if value["capacity"] == 1 else "parallel"):
                return None
        elif value.get("capacity") is not None or value.get("mode") is not None:
            return None
        return {**value, "request": request}

    @staticmethod
    def _scheduling(value):
        if not isinstance(value, dict) or set(value) != {"schema_version", "revision", "capacity", "mode", "request", "updated_at"}:
            return None
        request = _request(value.get("request"))
        if (value.get("schema_version") != 1 or request is None or not _integer(value.get("revision"))
                or not _integer(value.get("capacity"), 1, 8)
                or value.get("mode") != ("solo" if value["capacity"] == 1 else "parallel")
                or not isinstance(value.get("updated_at"), str) or not value["updated_at"].isdigit()):
            return None
        if value["capacity"] != request["capacity"] or value["revision"] != request["expected_revision"] + 1:
            return None
        return {**value, "request": request}

    def observe(self, live):
        """Return confirmed heartbeat state plus any durable request/result evidence."""
        last_observed = _runtime(live, require_fresh=False)
        confirmed = _runtime(live)
        result = pending = saved = None
        storage_error = None
        if self._available():
            try:
                raw_saved = self._read(self.control_dir / "scheduling.json")
                saved = self._scheduling(raw_saved) if raw_saved is not None else None
                if raw_saved is not None and saved is None:
                    raise ValueError("invalid saved settings")
                raw_pending = self._read(self.control_dir / "request.json")
                raw_result = self._read(self.control_dir / "result.json")
                if raw_pending is not None:
                    pending = _request(raw_pending)
                    if pending is None:
                        raise ValueError("invalid pending request")
                if raw_result is not None:
                    result = self._result(raw_result)
                    if result is None:
                        raise ValueError("invalid control result")
            except (OSError, ValueError, TypeError, UnicodeError, json.JSONDecodeError):
                report_failure('scheduling_control.observe', 'Scheduling settings could not be read', 'Check the current harness state before changing scheduling.')
                storage_error = "control_records_unavailable"
        elif self.control_dir is not None:
            storage_error = "control_storage_unavailable"
        return {"enabled": self.control_dir is not None, "csrf": self.csrf if self.control_dir is not None else None,
                "online": confirmed is not None, "confirmed": confirmed, "last_observed": last_observed,
                "pending": pending, "result": result, "saved": saved, "error": storage_error}

    @staticmethod
    def _encode(request):
        return (json.dumps(request, sort_keys=True, separators=(",", ":")) + "\n").encode()

    def _publish(self, request):
        if self.control_dir is None:
            raise SchedulingControlError(503, "Harness scheduling control is not configured")
        temporary = self.control_dir / ("." + request["request_id"] + "." + secrets.token_hex(12) + ".tmp")
        target = self.control_dir / "request.json"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            content = self._encode(request)
            written = 0
            while written < len(content):
                count = os.write(descriptor, content[written:])
                if count <= 0:
                    raise OSError("Scheduling request write did not advance")
                written += count
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        try:
            os.link(temporary, target)
            directory = os.open(self.control_dir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temporary.unlink(missing_ok=True)

    def submit(self, value, live):
        """Durably submit or recover one exact scheduling request."""
        request = _request(value)
        if request is None:
            raise SchedulingControlError(400, "Choose Single item or a parallel limit from 2 to 8")
        confirmed = _runtime(live)
        if self._available():
            retained = self._read(self.control_dir / ("receipt-" + request["request_id"] + ".json"))
            if retained is not None:
                result = self._result(retained)
                if result is None:
                    raise SchedulingControlError(503, "Saved scheduling receipt is unreadable")
                if result["request"] != request:
                    raise SchedulingControlError(409, "This request identifier belongs to another mode change")
                return {"status": result["status"], "request": request,
                        **{key: result[key] for key in ("capacity", "mode", "revision", "reason")}}
        if request["expected_run"] == "next":
            return self._submit_offline(request)
        if confirmed is None:
            # Saved results remain recoverable after the scheduler stops.
            if self._available():
                result = self._result(self._read(self.control_dir / "result.json"))
                if result and result["request"] == request:
                    return {"status": result["status"], "request": request,
                            **{key: result[key] for key in ("capacity", "mode", "revision", "reason")}}
            raise SchedulingControlError(409, "The harness stopped. Refresh to save a setting for its next run.")
        with self.lock:
            if not self._available():
                raise SchedulingControlError(503, "Harness scheduling control storage is unavailable")
            try:
                pending = self._read(self.control_dir / "request.json")
                result = self._read(self.control_dir / "result.json")
                scheduling = self._read(self.control_dir / "scheduling.json")
            except (OSError, ValueError, TypeError, UnicodeError, json.JSONDecodeError) as error:
                raise SchedulingControlError(503, "Harness scheduling control records are unavailable") from error
            normalized_result = self._result(result) if result is not None else None
            if result is not None and normalized_result is None:
                raise SchedulingControlError(503, "Harness scheduling result is unreadable")
            if normalized_result is not None and normalized_result["request"]["request_id"] == request["request_id"]:
                if normalized_result["request"] != request:
                    raise SchedulingControlError(409, "This request identifier belongs to another mode change")
                return {"status": normalized_result["status"], "request": request,
                        **{key: normalized_result[key] for key in ("capacity", "mode", "revision", "reason")}}
            normalized_scheduling = self._scheduling(scheduling) if scheduling is not None else None
            if scheduling is not None and normalized_scheduling is None:
                raise SchedulingControlError(503, "Harness scheduling state is unreadable")
            accepted = normalized_scheduling["request"] if normalized_scheduling is not None else None
            if accepted is not None and accepted["request_id"] == request["request_id"]:
                if accepted != request:
                    raise SchedulingControlError(409, "This request identifier belongs to another mode change")
                return {"status": "submitted", "request": request}
            if pending is not None:
                normalized = _request(pending)
                if normalized is None:
                    raise SchedulingControlError(503, "Harness scheduling request is unreadable")
                if normalized != request:
                    raise SchedulingControlError(409, "Another work-item mode change is pending")
                if request["expected_run"] != confirmed["run"] or request["expected_revision"] != confirmed["revision"]:
                    raise SchedulingControlError(409, "Harness scheduling changed; review the current mode")
                return {"status": "submitted", "request": request}
            if request["expected_run"] != confirmed["run"] or request["expected_revision"] != confirmed["revision"]:
                raise SchedulingControlError(409, "Harness scheduling changed; review the current mode")
            try:
                self.control_dir.mkdir(exist_ok=True)
                self._publish(request)
            except FileExistsError:
                raise SchedulingControlError(409, "Another work-item mode change is pending") from None
            except OSError as error:
                raise SchedulingControlError(503, "Harness scheduling request could not be saved") from error
            return {"status": "submitted", "request": request}


    def _replace(self, name, value):
        """Durably publish an accepted setting or its receipt under the offline lease."""
        target = self.control_dir / name
        temporary = self.control_dir / ("." + name + "." + secrets.token_hex(12) + ".tmp")
        try:
            with temporary.open("xb") as stream:
                stream.write(self._encode(value))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            descriptor = os.open(self.control_dir, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            temporary.unlink(missing_ok=True)

    def _submit_offline(self, request):
        """Save the next-run choice while excluding scheduler startup and other writers."""
        with self.lock:
            if not self._available():
                raise SchedulingControlError(503, "Harness scheduling control storage is unavailable")
            try:
                with (self.state_dir / "provider-coordination.lock").open("a+") as lease:
                    try:
                        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        raise SchedulingControlError(409, "The harness started or another setting is being saved. Refresh and try again.") from None
                    self.control_dir.mkdir(exist_ok=True)
                    raw = self._read(self.control_dir / "scheduling.json")
                    saved = self._scheduling(raw) if raw is not None else None
                    if raw is not None and saved is None:
                        raise SchedulingControlError(503, "Saved scheduling settings are unreadable")
                    revision = saved["revision"] if saved else 0
                    if saved and saved["request"]["request_id"] == request["request_id"]:
                        if saved["request"] != request:
                            raise SchedulingControlError(409, "This request identifier belongs to another mode change")
                        # The durable accepted state proves success even if receipt writing failed.
                        return {"status": "applied", "request": request, "capacity": saved["capacity"],
                                "mode": saved["mode"], "revision": revision, "reason": None}
                    if request["expected_revision"] != revision:
                        raise SchedulingControlError(409, "Scheduling settings changed. Refresh before saving your choice.")
                    pending = self._read(self.control_dir / "request.json")
                    if pending is not None:
                        previous = _request(pending)
                        if previous is None:
                            raise SchedulingControlError(503, "The previous scheduling request is unreadable")
                        # No scheduler can consume this run-bound request while we own
                        # its lease. Retain its exact disposition before replacing it.
                        accepted = saved is not None and saved["request"] == previous
                        receipt = {"schema_version": 1, "request_id": previous["request_id"],
                                   "expected_run": previous["expected_run"], "expected_revision": previous["expected_revision"],
                                   "request": previous, "status": "applied" if accepted else "rejected",
                                   "capacity": saved["capacity"] if accepted else None,
                                   "mode": saved["mode"] if accepted else None, "revision": revision,
                                   "reason": None if accepted else "stopped_run", "completed_at": str(time.time_ns())}
                        self._replace("receipt-" + previous["request_id"] + ".json", receipt)
                        (self.control_dir / "request.json").unlink()
                    saved = {"schema_version": 1, "revision": revision + 1, "capacity": request["capacity"],
                             "mode": "solo" if request["capacity"] == 1 else "parallel",
                             "request": request, "updated_at": str(time.time_ns())}
                    self._replace("scheduling.json", saved)
                    receipt = {"schema_version": 1, "request_id": request["request_id"],
                               "expected_run": request["expected_run"], "expected_revision": request["expected_revision"],
                               "request": request, "status": "applied", "capacity": saved["capacity"],
                               "mode": saved["mode"], "revision": saved["revision"], "reason": None,
                               "completed_at": saved["updated_at"]}
                    self._replace("result.json", receipt)
                    return {"status": "applied", "request": request,
                            **{key: receipt[key] for key in ("capacity", "mode", "revision", "reason")}}
            except SchedulingControlError:
                raise
            except (OSError, ValueError, TypeError) as error:
                raise SchedulingControlError(503, "Scheduling settings could not be saved. Refresh to check the saved choice before retrying.") from error
