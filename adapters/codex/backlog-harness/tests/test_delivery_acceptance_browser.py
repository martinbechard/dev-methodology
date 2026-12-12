# Copyright (c) 2026 Martin.Bechard@DevConsult.ca
# AI attribution: Generated with AI assistance.
# Responsibility: Runs the delivery-acceptance Playwright workflow against the exact local candidate assets.

"""Focused browser acceptance for delivery disposition and follow-up actions."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import threading

import pytest

from codex_backlog.dashboard import create_dashboard_server
from codex_backlog.analytics import collect_snapshot
from codex_backlog.work_item_provider import configured_provider


REPOSITORY = Path(__file__).resolve().parents[4]


def test_delivery_acceptance_browser(tmp_path: Path) -> None:
    """Exercise the populated desktop and narrow workflows without permitting live writes."""
    node = shutil.which("node")
    playwright_modules = os.environ.get("PLAYWRIGHT_NODE_PATH")
    if not node or not playwright_modules:
        pytest.skip("Node.js and PLAYWRIGHT_NODE_PATH are required for browser acceptance")
    module_root = Path(playwright_modules)
    if not (module_root / "playwright" / "package.json").is_file():
        pytest.fail("PLAYWRIGHT_NODE_PATH must contain the installed playwright package")

    configured_port = int(os.environ.get("DELIVERY_ACCEPTANCE_PORT", "0"))
    project = tmp_path / "project"
    shutil.copytree(REPOSITORY / "backlog", project / "backlog")
    shutil.copy2(REPOSITORY / "PROJECT.yaml", project / "PROJECT.yaml")
    subprocess.run(["git", "init", "-q", "-b", "main", str(project)], check=True)
    subprocess.run(["git", "-C", str(project), "config", "user.email", "fixture@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(project), "config", "user.name", "Delivery acceptance fixture"], check=True)
    subprocess.run(["git", "-C", str(project), "add", "backlog", "PROJECT.yaml"], check=True)
    subprocess.run(["git", "-C", str(project), "commit", "-q", "-m", "Create populated dashboard fixture"], check=True)
    provider = configured_provider(project)
    for error in provider.inventory().get("global_errors", []):
        marker = ": backlog/"
        if marker not in error:
            pytest.fail(f"Unexpected fixture inventory error: {error}")
        invalid = project / f"backlog/{error.split(marker, 1)[1]}"
        invalid.unlink()
    if provider.inventory().get("global_errors"):
        pytest.fail("The populated browser fixture still has unreadable provider records")

    def populated_snapshot(repository: Path, states: list[Path]) -> dict:
        """Retain every readable project record while unrelated malformed failed archives stay reported."""
        snapshot = collect_snapshot(repository, states, work_item_provider=provider)
        snapshot["inventory_unavailable"] = False
        return snapshot

    server = create_dashboard_server(
        project,
        [],
        tmp_path / "analytics",
        port=configured_port,
        collector=populated_snapshot,
        work_item_provider=provider,
    )
    # The browser script intercepts its controlled action fixture. This guard keeps every
    # non-intercepted request read-only if that fixture regresses.
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        setattr(server.RequestHandlerClass, f"do_{method}", server.RequestHandlerClass._no_mutation)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        environment = {
            **os.environ,
            "DASHBOARD_URL": f"http://127.0.0.1:{server.server_address[1]}",
            "BASE_URL": f"http://127.0.0.1:{server.server_address[1]}",
            "NODE_PATH": str(module_root),
        }
        default_scripts = (
            "item_identity_browser.cjs",
            "react_acceptance_browser.cjs",
            "decision_processing_browser.cjs",
            "dashboard_decision_controls_browser.cjs",
        )
        requested = os.environ.get("DELIVERY_BROWSER_CASES")
        scripts = tuple(part.strip() for part in requested.split(",") if part.strip()) if requested else default_scripts
        for script_name in scripts:
            script = Path(__file__).with_name(script_name)
            result = subprocess.run(
                [node, str(script)],
                env=environment,
                text=True,
                capture_output=True,
                timeout=180,
                check=False,
            )
            assert result.returncode == 0, f"{script_name}\n{result.stdout}{result.stderr}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
