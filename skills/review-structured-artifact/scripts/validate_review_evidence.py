#!/usr/bin/env python3
# Copyright (c) 2026 Martin.Bechard@DevConsult.ca
# AI attribution: Generated with AI assistance.
"""Validate mechanical review-evidence facts without making a semantic decision."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import re
from pathlib import Path
from typing import Optional, Sequence


QUESTION_PREFIX = "- Question: "
FIELD_PATTERN = re.compile(r"^- ([A-Z][^:]*):\s*(.*)$")
RECORD_HEADING_PATTERN = re.compile(r"^## ([A-Z][A-Z0-9-]*-[0-9a-f]{12}|Q\d{3})\s*$", re.MULTILINE)
NEXT_HEADING_PATTERN = re.compile(r"^##\s+", re.MULTILINE)
VALID_STATUSES = frozenset({"pass", "fail", "question", "n/a"})
VALID_EVIDENCE_TYPES = frozenset({"exact quotation", "summary", "assessment", "not applicable"})
VALID_STAGES = frozenset({"pass-1", "pass-2", "complete"})
VALID_PASS_ONE_STATUSES = frozenset({"material-defects", "clear", "not-required"})
VALID_VERDICTS = frozenset({"GOOD", "NEEDS_CORRECTION", "BLOCKED", "NOT_APPLICABLE"})
REVIEW_UNIT_CHECKS = ("needed", "clear", "definite_reference")
REVIEW_UNIT_MANIFEST_SCHEMA = "review-structured-artifact.review-unit-evidence.v1"
REVIEW_RECEIPT_SCHEMA = "review-structured-artifact.validation-receipt.v3"
GENERIC_CHECKLIST_PATH = "skills/review-structured-artifact/references/review-checklist-structured.md"
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
LOCATION_PATTERN = re.compile(
    r"^(?P<path>.+?):(?P<start>[1-9][0-9]*)(?:-(?P<end>[1-9][0-9]*))?"
    r"(?:#chars=(?P<char_start>0|[1-9][0-9]*):(?P<char_end>0|[1-9][0-9]*))?$"
)
SHARED_COMPLETION_FIELDS = (
    "Status",
    "Question",
    "Evidence type",
    "Evidence source",
    "Evidence",
    "Assessment",
    "Correction",
    "Authority",
    "Impact",
    "Exact target location",
)
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


@dataclasses.dataclass(frozen=True)
class FileIdentity:
    """Identify one current selected file by path and SHA-256."""

    path: str
    sha256: str


@dataclasses.dataclass(frozen=True)
class CanonicalChecklist:
    """Represent canonical fields, questions, and stable item identifiers."""

    path: str
    sha256: str
    fields: tuple[str, ...]
    questions: tuple[str, ...]
    identifiers: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class ValidationResult:
    """Report one canonical-to-completed checklist comparison."""

    canonical: str
    canonical_sha256: str
    completed: str
    completed_sha256: str
    expected_count: int
    completed_count: int
    valid: bool
    errors: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class ReviewUnitManifestResult:
    """Report the identity and structural validity of review-unit evidence."""

    path: str
    sha256: str
    manifest_sha256: str
    review_unit_count: int
    valid: bool
    errors: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class ReviewValidationReceipt:
    """Report input identities and mechanical progression checks."""

    schema: str
    valid: bool
    semantic_approval: bool
    stage: str
    pass_one_status: str
    declared_verdict: str
    candidate: FileIdentity
    roots: dict[str, object]
    authorities: tuple[FileIdentity, ...]
    expected_checklists: tuple[str, ...]
    checklists: tuple[ValidationResult, ...]
    review_unit_manifest: Optional[ReviewUnitManifestResult]
    expected_coverage: int
    completed_coverage: int
    evidence_sha256: str
    prior_approval_eligible: bool
    errors: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class _CompletedRecord:
    identifier: str
    fields: tuple[tuple[str, str], ...]


def checklist_identifier(prefix: str, question: str) -> str:
    """Return the stable identifier derived from exact UTF-8 question text."""
    digest = hashlib.sha256(question.strip().encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{digest}"


def load_canonical_checklist(
    path: Path, repository_root: Optional[Path] = None,
    *, skills_roots: Sequence[Path] = (),
) -> CanonicalChecklist:
    """Load one skill-owned canonical checklist from a selected catalog."""
    root = (repository_root or REPOSITORY_ROOT).resolve()
    relative = _canonical_relative_path(path, root, skills_roots)
    source_bytes = path.read_bytes()
    text = source_bytes.decode("utf-8")
    fields = _completion_fields(text)
    questions = _objective_questions(text)
    if not fields and "review-checklist-structured.md" in text:
        fields = SHARED_COMPLETION_FIELDS
    if not fields:
        raise ValueError(f"canonical checklist has no Completion Format fields: {path}")
    if not questions:
        raise ValueError(f"canonical checklist has no objective questions: {path}")
    if len(questions) != len(set(questions)):
        raise ValueError(f"canonical checklist repeats an objective question: {path}")
    prefix = _identifier_prefix(relative.name)
    identifiers = tuple(checklist_identifier(prefix, question) for question in questions)
    if len(identifiers) != len(set(identifiers)):
        raise ValueError(f"canonical checklist has colliding item identifiers: {path}")
    return CanonicalChecklist(
        relative.as_posix(),
        hashlib.sha256(source_bytes).hexdigest(),
        fields,
        questions,
        identifiers,
    )


def validate_completed_checklist(
    canonical_path: Path,
    completed_path: Path,
    repository_root: Optional[Path] = None,
    *, skills_roots: Sequence[Path] = (),
) -> ValidationResult:
    """Compare one completed checklist with its current canonical source."""
    root = (repository_root or REPOSITORY_ROOT).resolve()
    canonical = load_canonical_checklist(canonical_path, root, skills_roots=skills_roots)
    completed_bytes = completed_path.read_bytes()
    completed_text = completed_bytes.decode("utf-8")
    completed_relative = _repository_relative_file(completed_path, root, "completed checklist")
    records = _completed_records(completed_text)
    errors: list[str] = []
    observed_identifiers = tuple(record.identifier for record in records)
    if observed_identifiers != canonical.identifiers:
        errors.append(
            "completed identifiers must be "
            + ", ".join(canonical.identifiers)
            + "; found "
            + (", ".join(observed_identifiers) or "none")
        )
    if len(records) != len(canonical.questions):
        errors.append(f"expected {len(canonical.questions)} completed questions, found {len(records)}")
    if _non_record_section_interrupts_completion(completed_text, len(canonical.questions)):
        errors.append("a non-record section appears before all canonical records")
    for index, record in enumerate(records):
        identifier = canonical.identifiers[index] if index < len(canonical.identifiers) else record.identifier
        field_values: dict[str, str] = {}
        duplicate_fields: set[str] = set()
        for field, value in record.fields:
            if field in field_values:
                duplicate_fields.add(field)
            else:
                field_values[field] = value
        for field in sorted(duplicate_fields):
            errors.append(f"{identifier} repeats field {field}")
        for field in canonical.fields:
            if not field_values.get(field, "").strip():
                errors.append(f"{identifier} must complete field {field}")
        status = field_values.get("Status", "").strip()
        if status and status not in VALID_STATUSES:
            errors.append(f"{identifier} has invalid Status {status!r}")
        evidence_type = field_values.get("Evidence type", "").strip()
        if evidence_type and evidence_type not in VALID_EVIDENCE_TYPES:
            errors.append(f"{identifier} has invalid Evidence type {evidence_type!r}")
        if status == "n/a" and evidence_type != "not applicable":
            errors.append(f"{identifier} with Status n/a must use Evidence type not applicable")
        if index < len(canonical.questions):
            observed_question = field_values.get("Question", "")
            expected_question = canonical.questions[index]
            if observed_question != expected_question:
                errors.append(
                    f"{identifier} wording differs from canonical source: "
                    f"expected {expected_question!r}, found {observed_question!r}"
                )
        location = field_values.get("Exact target location", "").strip()
        if location:
            location_error = _validate_exact_target_location(location, root)
            if location_error:
                errors.append(f"{identifier} {location_error}")
    return ValidationResult(
        canonical=canonical.path,
        canonical_sha256=canonical.sha256,
        completed=completed_relative.as_posix(),
        completed_sha256=hashlib.sha256(completed_bytes).hexdigest(),
        expected_count=len(canonical.questions),
        completed_count=len(records),
        valid=not errors,
        errors=tuple(errors),
    )


def validate_checklist_pairs(
    pairs: Sequence[tuple[Path, Path]],
    repository_root: Optional[Path] = None,
    *, skills_roots: Sequence[Path] = (),
) -> tuple[ValidationResult, ...]:
    """Validate checklist pairs independently in caller order."""
    return tuple(
        validate_completed_checklist(canonical, completed, repository_root, skills_roots=skills_roots)
        for canonical, completed in pairs
    )


def validate_review_evidence(
    *,
    candidate_path: Path,
    authority_paths: Sequence[Path],
    pairs: Sequence[tuple[Path, Path]],
    expected_canonical_paths: Sequence[Path] = (),
    review_unit_manifest_path: Optional[Path] = None,
    stage: str,
    pass_one_status: str,
    declared_verdict: str,
    material_correction: bool = False,
    prior_receipt_path: Optional[Path] = None,
    evidence_origin: str = "fresh",
    repository_root: Optional[Path] = None,
    skills_roots: Sequence[Path] = (),
    reference_roots: Sequence[Path] = (),
) -> ReviewValidationReceipt:
    """Validate current identities, coverage, and declared stage progression.

    The caller supplies semantic facts such as materiality and verdict. This
    function checks only whether those declarations follow the mechanical
    protocol. ``semantic_approval`` is always false.
    """
    root = (repository_root or REPOSITORY_ROOT).resolve()
    skill_roots = tuple(Path(value).resolve() for value in skills_roots) or (root / "skills",)
    references = tuple(Path(value).resolve() for value in reference_roots)
    roots = {
        "project": str(root),
        "skills": [str(value) for value in skill_roots],
        "references": [str(value) for value in references],
    }
    candidate = _file_identity(candidate_path, root, "candidate")
    authorities = tuple(
        _reference_identity(path, root, (*skill_roots, *references))
        for path in authority_paths
    )
    errors: list[str] = []
    if stage not in VALID_STAGES:
        errors.append(f"invalid stage {stage!r}")
    if pass_one_status not in VALID_PASS_ONE_STATUSES:
        errors.append(f"invalid Pass 1 status {pass_one_status!r}")
    if declared_verdict not in VALID_VERDICTS:
        errors.append(f"invalid declared verdict {declared_verdict!r}")
    if stage == "pass-1" and declared_verdict == "GOOD":
        errors.append("Pass 1 cannot declare GOOD")
    if pass_one_status == "material-defects":
        if stage != "pass-1":
            errors.append("material essential defects prohibit Pass 2 progression")
        if pairs:
            errors.append("material essential defects prohibit exhaustive checklist evidence")
        if declared_verdict != "NEEDS_CORRECTION":
            errors.append("material essential defects require NEEDS_CORRECTION")
    if stage == "pass-2" and pass_one_status != "clear":
        errors.append("Pass 2 requires a clear provisional Pass 1")
    if stage == "complete" and pass_one_status != "not-required":
        errors.append("small-artifact complete review requires Pass 1 status not-required")
    if stage == "pass-1" and pass_one_status == "not-required":
        errors.append("Pass 1 cannot use status not-required")
    if material_correction and stage != "pass-1":
        errors.append("a declared material correction must return to Pass 1")

    expected_checklists, expected_errors = _expected_checklist_set(expected_canonical_paths, root, skill_roots)
    errors.extend(expected_errors)
    checklists = validate_checklist_pairs(pairs, root, skills_roots=skill_roots) if pairs else ()
    submitted_checklists = tuple(result.canonical for result in checklists)
    if len(submitted_checklists) != len(set(submitted_checklists)):
        errors.append("submitted canonical checklist pairs must be unique")
    expected_coverage = sum(result.expected_count for result in checklists)
    completed_coverage = sum(result.completed_count for result in checklists)
    review_unit_manifest = (
        validate_review_unit_manifest(review_unit_manifest_path, candidate, root)
        if review_unit_manifest_path is not None
        else None
    )
    if stage in {"pass-2", "complete"}:
        if not expected_checklists:
            errors.append("final review requires an explicit expected canonical checklist set")
        if not any(Path(value).parts[-3:] == Path(GENERIC_CHECKLIST_PATH).parts[-3:] for value in expected_checklists):
            errors.append("final review expected checklist set must include the generic checklist")
        if set(submitted_checklists) != set(expected_checklists) or len(submitted_checklists) != len(expected_checklists):
            errors.append(
                "submitted canonical checklist pairs must exactly match the unique expected checklist set"
            )
        for result in checklists:
            errors.extend(result.errors)
        if expected_coverage != completed_coverage or any(not result.valid for result in checklists):
            errors.append("final review requires complete current checklist coverage")
        if review_unit_manifest is None:
            errors.append("final review requires a review-unit evidence manifest")
        elif not review_unit_manifest.valid:
            errors.extend(review_unit_manifest.errors)

    prior_approval_eligible = True
    if prior_receipt_path is not None:
        _repository_relative_file(prior_receipt_path, root, "prior receipt")
        prior = json.loads(prior_receipt_path.read_text(encoding="utf-8"))
        prior_approval_eligible = _same_review_inputs(
            prior, candidate, authorities, expected_checklists, checklists, review_unit_manifest, roots
        )
        if evidence_origin == "prior" and not prior_approval_eligible:
            errors.append("changed candidate, authority, or checklist cannot inherit prior approval")
    if evidence_origin not in {"fresh", "prior"}:
        errors.append(f"invalid evidence origin {evidence_origin!r}")

    evidence_sha256 = _evidence_digest(
        candidate, authorities, expected_checklists, checklists, review_unit_manifest, roots
    )
    return ReviewValidationReceipt(
        schema=REVIEW_RECEIPT_SCHEMA,
        valid=not errors,
        semantic_approval=False,
        stage=stage,
        pass_one_status=pass_one_status,
        declared_verdict=declared_verdict,
        candidate=candidate,
        roots=roots,
        authorities=authorities,
        expected_checklists=expected_checklists,
        checklists=checklists,
        review_unit_manifest=review_unit_manifest,
        expected_coverage=expected_coverage,
        completed_coverage=completed_coverage,
        evidence_sha256=evidence_sha256,
        prior_approval_eligible=prior_approval_eligible,
        errors=tuple(dict.fromkeys(errors)),
    )


def validate_review_unit_manifest(
    path: Path,
    candidate: FileIdentity,
    repository_root: Optional[Path] = None,
) -> ReviewUnitManifestResult:
    """Validate a digest-bound review-unit manifest without judging its semantics."""
    root = (repository_root or REPOSITORY_ROOT).resolve()
    relative = _repository_relative_file(path, root, "review-unit evidence manifest")
    source_bytes = path.read_bytes()
    errors: list[str] = []
    manifest_sha256 = ""
    review_unit_count = 0
    try:
        document = json.loads(source_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        errors.append(f"review-unit manifest is not valid UTF-8 JSON: {error}")
        document = None

    if isinstance(document, dict):
        _check_exact_keys(
            document,
            {"schema", "candidate", "review_units", "manifest_sha256"},
            "review-unit manifest",
            errors,
        )
        if document.get("schema") != REVIEW_UNIT_MANIFEST_SCHEMA:
            errors.append(f"review-unit manifest must use schema {REVIEW_UNIT_MANIFEST_SCHEMA}")
        candidate_record = document.get("candidate")
        if not isinstance(candidate_record, dict):
            errors.append("review-unit manifest candidate must be an object")
        else:
            _check_exact_keys(candidate_record, {"path", "sha256"}, "manifest candidate", errors)
            if candidate_record.get("path") != candidate.path:
                errors.append("review-unit manifest candidate path does not match the current candidate")
            if candidate_record.get("sha256") != candidate.sha256:
                errors.append("review-unit manifest candidate digest does not match the current candidate")

        declared_digest = document.get("manifest_sha256")
        if isinstance(declared_digest, str):
            manifest_sha256 = declared_digest
        if not SHA256_PATTERN.fullmatch(manifest_sha256):
            errors.append("review-unit manifest manifest_sha256 must be 64 lowercase hexadecimal characters")
        else:
            digest_payload = dict(document)
            digest_payload.pop("manifest_sha256", None)
            computed_digest = _json_digest(digest_payload)
            if manifest_sha256 != computed_digest:
                errors.append("review-unit manifest digest does not match its canonical JSON content")

        units = document.get("review_units")
        if not isinstance(units, list):
            errors.append("review-unit manifest review_units must be an array")
        else:
            review_unit_count = len(units)
            if not units:
                errors.append("review-unit manifest must contain at least one review unit")
            _validate_review_units(units, candidate, root, errors)
    elif document is not None:
        errors.append("review-unit manifest must be a JSON object")

    return ReviewUnitManifestResult(
        path=relative.as_posix(),
        sha256=hashlib.sha256(source_bytes).hexdigest(),
        manifest_sha256=manifest_sha256,
        review_unit_count=review_unit_count,
        valid=not errors,
        errors=tuple(dict.fromkeys(errors)),
    )


def _validate_review_units(
    units: list[object], candidate: FileIdentity, root: Path, errors: list[str]
) -> None:
    candidate_lines = _normalized_text(root / candidate.path).splitlines()
    identifiers: set[str] = set()
    locations: set[str] = set()
    for index, value in enumerate(units):
        label = f"review unit {index + 1}"
        if not isinstance(value, dict):
            errors.append(f"{label} must be an object")
            continue
        _check_exact_keys(
            value,
            {"id", "location", "text", "text_sha256", *REVIEW_UNIT_CHECKS},
            label,
            errors,
        )
        identifier = value.get("id")
        if not isinstance(identifier, str) or not identifier.strip():
            errors.append(f"{label} id must be a nonempty string")
        elif identifier in identifiers:
            errors.append(f"review-unit manifest repeats id {identifier!r}")
        else:
            identifiers.add(identifier)
        location = value.get("location")
        if not isinstance(location, str) or not location.strip():
            errors.append(f"{label} location must be a nonempty string")
            resolved_text = None
        else:
            if location in locations:
                errors.append(f"review-unit manifest repeats location {location!r}")
            locations.add(location)
            resolved_text = _resolve_review_unit_text(location, candidate, candidate_lines, label, errors)
        text_value = value.get("text")
        if not isinstance(text_value, str) or not text_value.strip():
            errors.append(f"{label} text must be a nonempty string")
        elif resolved_text is not None and _normalize_line_endings(text_value) != resolved_text:
            errors.append(f"{label} text does not match the candidate at its location")
        text_sha256 = value.get("text_sha256")
        if not isinstance(text_sha256, str) or not SHA256_PATTERN.fullmatch(text_sha256):
            errors.append(f"{label} text_sha256 must be 64 lowercase hexadecimal characters")
        elif isinstance(text_value, str) and text_sha256 != hashlib.sha256(
            _normalize_line_endings(text_value).encode("utf-8")
        ).hexdigest():
            errors.append(f"{label} text digest does not match its text")
        for check in REVIEW_UNIT_CHECKS:
            _validate_review_unit_check(value.get(check), label, check, errors)


def _validate_review_unit_check(
    value: object, unit_label: str, check: str, errors: list[str]
) -> None:
    label = f"{unit_label} {check}"
    if not isinstance(value, dict):
        errors.append(f"{label} result must be an object")
        return
    _check_exact_keys(value, {"status", "evidence", "correction"}, f"{label} result", errors)
    status = value.get("status")
    if status not in VALID_STATUSES:
        errors.append(f"{label} has invalid status {status!r}")
    for field in ("evidence", "correction"):
        field_value = value.get(field)
        if not isinstance(field_value, str) or not field_value.strip():
            errors.append(f"{label} {field} must be a nonempty string")


def _resolve_review_unit_text(
    location: str,
    candidate: FileIdentity,
    candidate_lines: list[str],
    label: str,
    errors: list[str],
) -> Optional[str]:
    match = LOCATION_PATTERN.fullmatch(location)
    if match is None:
        errors.append(f"{label} location must use repository/path:start-end with optional #chars=start:end")
        return None
    if match.group("path") != candidate.path:
        errors.append(f"{label} location must identify the current candidate")
        return None
    start = int(match.group("start"))
    end = int(match.group("end") or start)
    if end < start or end > len(candidate_lines):
        errors.append(f"{label} location does not resolve to current candidate lines")
        return None
    text = "\n".join(candidate_lines[start - 1 : end])
    if match.group("char_start") is not None:
        # Slice decoded Unicode code points, after the existing line normalization.
        char_start = int(match.group("char_start"))
        char_end = int(match.group("char_end"))
        if not 0 <= char_start < char_end <= len(text):
            errors.append(f"{label} character range does not resolve to candidate text")
            return None
        return text[char_start:char_end]
    return text


def _check_exact_keys(
    value: dict[str, object], expected: set[str], label: str, errors: list[str]
) -> None:
    missing = sorted(expected - set(value))
    extra = sorted(set(value) - expected)
    if missing:
        errors.append(f"{label} is missing fields: {', '.join(missing)}")
    if extra:
        errors.append(f"{label} has unsupported fields: {', '.join(extra)}")


def _normalize_line_endings(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _normalized_text(path: Path) -> str:
    return _normalize_line_endings(path.read_bytes().decode("utf-8"))


def _json_digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _expected_checklist_set(
    paths: Sequence[Path], root: Path, skills_roots: Sequence[Path] = ()
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    expected: list[str] = []
    errors: list[str] = []
    for path in paths:
        try:
            expected.append(_canonical_relative_path(path, root, skills_roots).as_posix())
        except ValueError as error:
            errors.append(str(error))
    if len(expected) != len(set(expected)):
        errors.append("expected canonical checklist paths must be unique")
    return tuple(expected), tuple(errors)


def _file_identity(path: Path, root: Path, label: str) -> FileIdentity:
    relative = _repository_relative_file(path, root, label)
    return FileIdentity(relative.as_posix(), hashlib.sha256(path.read_bytes()).hexdigest())


def _identity_path(path: Path, project_root: Path) -> Path:
    """Keep project paths relative and external selected sources unambiguous."""
    resolved = path.resolve()
    return resolved.relative_to(project_root) if resolved.is_relative_to(project_root) else resolved


def _reference_identity(path: Path, project_root: Path, allowed_roots: Sequence[Path]) -> FileIdentity:
    resolved = path.resolve()
    if not any(resolved.is_relative_to(root) for root in (project_root, *allowed_roots)):
        raise ValueError(f"authority is outside the selected reference roots: {path}")
    if not resolved.is_file():
        raise ValueError(f"authority is not a file: {path}")
    return FileIdentity(_identity_path(resolved, project_root).as_posix(), hashlib.sha256(resolved.read_bytes()).hexdigest())


def _canonical_relative_path(
    path: Path, repository_root: Path, skills_roots: Sequence[Path] = ()
) -> Path:
    resolved = path.resolve()
    roots = tuple(Path(value).resolve() for value in skills_roots) or (repository_root / "skills",)
    matches = [root for root in roots if resolved.is_relative_to(root)]
    if not matches:
        raise ValueError(f"canonical checklist is outside the repository or selected skills roots: {path}")
    skill_root = max(matches, key=lambda root: len(root.parts))
    relative = _repository_relative_file(resolved, skill_root, "canonical checklist")
    parts = relative.parts
    if (
        len(parts) != 3
        or parts[1] != "references"
        or not parts[2].startswith("review-checklist-")
        or not parts[2].endswith(".md")
    ):
        raise ValueError(f"canonical checklist is not a repository review source: {relative}")
    owner = Path(parts[0], "SKILL.md")
    resolved_owner = _repository_relative_file(skill_root / owner, skill_root, "canonical checklist owner")
    if resolved_owner != owner:
        raise ValueError(
            "canonical checklist owner does not resolve to its owning skill source: "
            f"{owner}"
        )
    return _identity_path(resolved, repository_root)


def _repository_relative_file(path: Path, repository_root: Path, label: str) -> Path:
    resolved = path.resolve()
    try:
        relative = resolved.relative_to(repository_root)
    except ValueError as error:
        raise ValueError(f"{label} is outside the repository: {path}") from error
    if not resolved.is_file():
        raise ValueError(f"{label} is not a file: {relative}")
    return relative


def _identifier_prefix(filename: str) -> str:
    target = filename.removeprefix("review-checklist-").removesuffix(".md")
    if target == "structured":
        return "STRUCT"
    if target == "skill":
        return "SKILL-PACKAGE"
    return target.upper()


def _completion_fields(text: str) -> tuple[str, ...]:
    heading = "## Completion Format"
    start = text.find(heading)
    if start < 0:
        return ()
    body_start = start + len(heading)
    next_heading = NEXT_HEADING_PATTERN.search(text, body_start)
    section = text[body_start : next_heading.start() if next_heading else len(text)]
    return tuple(
        match.group(1)
        for line in section.splitlines()
        if (match := FIELD_PATTERN.fullmatch(line)) is not None
    )


def _objective_questions(text: str) -> tuple[str, ...]:
    completion_heading = "## Completion Format"
    completion_start = text.find(completion_heading)
    search_start = completion_start + len(completion_heading) if completion_start >= 0 else 0
    first_question_heading = NEXT_HEADING_PATTERN.search(text, search_start)
    question_text = text[first_question_heading.start() :] if first_question_heading else ""
    return tuple(
        line[len(QUESTION_PREFIX) :]
        for line in question_text.splitlines()
        if line.startswith(QUESTION_PREFIX)
    )


def _completed_records(text: str) -> tuple[_CompletedRecord, ...]:
    headings = tuple(RECORD_HEADING_PATTERN.finditer(text))
    records: list[_CompletedRecord] = []
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        section = text[heading.end() : end]
        next_non_record_heading = NEXT_HEADING_PATTERN.search(section)
        if next_non_record_heading:
            section = section[: next_non_record_heading.start()]
        fields = tuple(
            (match.group(1), match.group(2))
            for line in section.splitlines()
            if (match := FIELD_PATTERN.fullmatch(line)) is not None
        )
        records.append(_CompletedRecord(heading.group(1), fields))
    return tuple(records)


def _non_record_section_interrupts_completion(text: str, expected_count: int) -> bool:
    completed_records = 0
    for heading in re.finditer(r"^## ([^\n]+)\s*$", text, re.MULTILINE):
        if RECORD_HEADING_PATTERN.fullmatch(f"## {heading.group(1)}"):
            completed_records += 1
            continue
        if 0 < completed_records < expected_count:
            return True
    return False


def _validate_exact_target_location(location: str, root: Path) -> Optional[str]:
    if location in {"not applicable", "n/a"}:
        return None
    path_text, separator, line_text = location.rpartition(":")
    candidate_path = path_text if separator and line_text.isdigit() else location
    if candidate_path.startswith(("http://", "https://")):
        return None
    path = Path(candidate_path)
    if path.is_absolute():
        return "uses an absolute target location"
    resolved = (root / path).resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return "uses a target location outside the repository"
    if not resolved.exists():
        return f"uses an unresolved repository-local target location {location!r}"
    return None


def _same_review_inputs(
    prior: dict[str, object],
    candidate: FileIdentity,
    authorities: tuple[FileIdentity, ...],
    expected_checklists: tuple[str, ...],
    checklists: tuple[ValidationResult, ...],
    review_unit_manifest: Optional[ReviewUnitManifestResult],
    roots: dict[str, object],
) -> bool:
    return (
        prior.get("roots") == roots
        and prior.get("candidate") == dataclasses.asdict(candidate)
        and prior.get("authorities") == [dataclasses.asdict(value) for value in authorities]
        and prior.get("expected_checklists") == list(expected_checklists)
        and prior.get("checklists") == [dataclasses.asdict(value) for value in checklists]
        and prior.get("review_unit_manifest")
        == (dataclasses.asdict(review_unit_manifest) if review_unit_manifest is not None else None)
    )


def _evidence_digest(
    candidate: FileIdentity,
    authorities: tuple[FileIdentity, ...],
    expected_checklists: tuple[str, ...],
    checklists: tuple[ValidationResult, ...],
    review_unit_manifest: Optional[ReviewUnitManifestResult],
    roots: dict[str, object],
) -> str:
    encoded = json.dumps(
        {
            "candidate": dataclasses.asdict(candidate),
            "roots": roots,
            "authorities": [dataclasses.asdict(value) for value in authorities],
            "expected_checklists": list(expected_checklists),
            "checklists": [dataclasses.asdict(value) for value in checklists],
            "review_unit_manifest": (
                dataclasses.asdict(review_unit_manifest)
                if review_unit_manifest is not None
                else None
            ),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path.cwd(), help="Project containing the candidate and completed evidence; defaults to the working directory.")
    parser.add_argument("--skills-root", type=Path, action="append", default=[], help="Directory containing selected skill packages; repeat for shared and private skills. Defaults to this validator's installed skill catalog.")
    parser.add_argument("--reference-root", type=Path, action="append", default=[], help="Additional read-only authority source directory; does not permit candidates or completed evidence outside the project.")
    parser.add_argument("--pair", action="append", nargs=2, metavar=("CANONICAL", "COMPLETED"), default=[])
    parser.add_argument("--expected-checklist", action="append", default=[])
    parser.add_argument("--candidate")
    parser.add_argument("--authority", action="append", default=[])
    parser.add_argument("--review-unit-manifest")
    parser.add_argument("--stage", choices=sorted(VALID_STAGES))
    parser.add_argument("--pass-one-status", choices=sorted(VALID_PASS_ONE_STATUSES))
    parser.add_argument("--verdict", choices=sorted(VALID_VERDICTS))
    parser.add_argument("--material-correction", action="store_true")
    parser.add_argument("--prior-receipt")
    parser.add_argument("--evidence-origin", choices=("fresh", "prior"), default="fresh")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the mechanical validator and emit one JSON result or receipt."""
    arguments = _argument_parser().parse_args(argv)
    project_root = arguments.project_root.resolve()
    skills_roots = tuple(arguments.skills_root) or (Path(__file__).resolve().parents[2],)
    for selected_root in (project_root, *skills_roots, *arguments.reference_root):
        if not selected_root.is_dir():
            raise SystemExit(f"selected root is not a directory: {selected_root}")
    pairs = tuple((Path(canonical), Path(completed)) for canonical, completed in arguments.pair)
    full_options = (arguments.candidate, arguments.stage, arguments.pass_one_status, arguments.verdict)
    if any(full_options) and not all(full_options):
        raise SystemExit("--candidate, --stage, --pass-one-status, and --verdict must be supplied together")
    if all(full_options):
        receipt = validate_review_evidence(
            candidate_path=Path(arguments.candidate),
            authority_paths=tuple(Path(value) for value in arguments.authority),
            pairs=pairs,
            expected_canonical_paths=tuple(Path(value) for value in arguments.expected_checklist),
            review_unit_manifest_path=(
                Path(arguments.review_unit_manifest) if arguments.review_unit_manifest else None
            ),
            stage=arguments.stage,
            pass_one_status=arguments.pass_one_status,
            declared_verdict=arguments.verdict,
            material_correction=arguments.material_correction,
            prior_receipt_path=Path(arguments.prior_receipt) if arguments.prior_receipt else None,
            evidence_origin=arguments.evidence_origin,
            repository_root=project_root,
            skills_roots=skills_roots,
            reference_roots=arguments.reference_root,
        )
        print(json.dumps(dataclasses.asdict(receipt), sort_keys=True))
        return 0 if receipt.valid else 1
    if not pairs:
        raise SystemExit("at least one --pair is required for checklist-only validation")
    results = validate_checklist_pairs(pairs, project_root, skills_roots=skills_roots)
    payload = {"valid": all(result.valid for result in results), "checklists": [dataclasses.asdict(result) for result in results]}
    print(json.dumps(payload, sort_keys=True))
    return 0 if payload["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
