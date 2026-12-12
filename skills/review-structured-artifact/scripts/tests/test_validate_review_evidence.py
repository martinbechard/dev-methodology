# Copyright (c) 2026 Martin.Bechard@DevConsult.ca
# AI attribution: Generated with AI assistance.
"""Focused tests for the portable review-evidence validator."""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).parents[1] / "validate_review_evidence.py"
SPEC = importlib.util.spec_from_file_location("portable_review_evidence", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
validator = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = validator
SPEC.loader.exec_module(validator)


class ReviewEvidenceTests(unittest.TestCase):
    """Prove the mechanical boundary and two-pass progression contract."""

    def test_distinct_unicode_fragments_on_one_line(self) -> None:
        with self._fixture() as fixture:
            fixture.candidate.write_text("Café 🙂. Next sentence.\n", encoding="utf-8")
            fixture.write_manifest()
            payload = json.loads(fixture.manifest.read_text())
            original = payload["review_units"][0]
            payload["review_units"] = []
            for index, (start, end, text) in enumerate(((0, 7, "Café 🙂."), (8, 22, "Next sentence."))):
                unit = {**original, "id": f"unit-{index}",
                        "location": f"candidate.md:1#chars={start}:{end}", "text": text,
                        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
                payload["review_units"].append(unit)
            self._save_fragment_manifest(fixture, payload)
            receipt = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD")
            self.assertTrue(receipt.valid, receipt.errors)
            payload["review_units"][1] = {**payload["review_units"][0], "id": "different-id"}
            self._save_fragment_manifest(fixture, payload)
            receipt = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD")
            self.assertFalse(receipt.valid)
            self.assertIn("repeats location", str(receipt.errors))

    def test_invalid_fragment_ranges_and_text_are_rejected(self) -> None:
        for suffix in ("#chars=0:0", "#chars=2:1", "#chars=0:9999", "#chars=-1:2", "#chars=01:2", "#chars=0:1"):
            with self.subTest(suffix=suffix), self._fixture() as fixture:
                payload = json.loads(fixture.manifest.read_text())
                payload["review_units"][0]["location"] += suffix
                self._save_fragment_manifest(fixture, payload)
                receipt = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD")
                self.assertFalse(receipt.valid, suffix)

    def test_fragment_cannot_change_candidate_identity(self) -> None:
        with self._fixture() as fixture:
            payload = json.loads(fixture.manifest.read_text())
            payload["review_units"][0]["location"] = "../other.md:1#chars=0:1"
            self._save_fragment_manifest(fixture, payload)
            receipt = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD")
            self.assertFalse(receipt.valid)
            self.assertIn("current candidate", str(receipt.errors))

    @staticmethod
    def _save_fragment_manifest(fixture, payload) -> None:
        payload.pop("manifest_sha256", None)
        payload["manifest_sha256"] = hashlib.sha256(json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")).hexdigest()
        fixture.manifest.write_text(json.dumps(payload), encoding="utf-8")

    def test_shared_and_private_catalogs_use_the_same_validation(self) -> None:
        for location in ("shared", "private"):
            with self.subTest(location=location), self._fixture() as fixture, tempfile.TemporaryDirectory() as directory:
                catalog = Path(directory) / location
                shutil.move(str(fixture.root / "skills"), catalog)
                fixture.canonical = catalog / "review-structured-artifact/references/review-checklist-structured.md"
                receipt = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD", skills_roots=(catalog,))
                self.assertTrue(receipt.valid, receipt.errors)
                self.assertEqual(receipt.checklists[0].canonical, str(fixture.canonical.resolve()))
                fixture.completed.write_text("", encoding="utf-8")
                invalid = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD", skills_roots=(catalog,))
                self.assertFalse(invalid.valid)

    def test_mixed_catalogs_require_the_exact_selected_sources(self) -> None:
        with self._fixture() as fixture, tempfile.TemporaryDirectory() as directory:
            supplement, completed = fixture.write_checklist_pair("review-example", "Supplement question?")
            private = Path(directory) / "private"
            private.mkdir()
            shutil.move(str(supplement.parent.parent), private / "review-example")
            supplement = private / "review-example/references/review-checklist-example.md"
            roots = (fixture.root / "skills", private)
            receipt = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD", skills_roots=roots,
                pairs=((fixture.canonical, fixture.completed), (supplement, completed)),
                expected_canonical_paths=(fixture.canonical, supplement))
            self.assertTrue(receipt.valid, receipt.errors)
            with self.assertRaisesRegex(ValueError, "outside the repository or selected skills roots"):
                validator.load_canonical_checklist(supplement, fixture.root)

    def test_external_authority_requires_selected_reference_root(self) -> None:
        with self._fixture() as fixture, tempfile.TemporaryDirectory() as directory:
            references = Path(directory)
            fixture.authority = references / "authority.md"
            fixture.authority.write_text("external authority\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "outside the selected reference roots"):
                fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD")
            receipt = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD", reference_roots=(references,))
            self.assertTrue(receipt.valid, receipt.errors)
            self.assertEqual(receipt.authorities[0].path, str(fixture.authority.resolve()))
            fixture.candidate = fixture.authority
            with self.assertRaisesRegex(ValueError, "candidate is outside the repository"):
                fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD", reference_roots=(references,))

    def test_selected_catalog_rejects_symlink_escape(self) -> None:
        with self._fixture() as fixture, tempfile.TemporaryDirectory() as directory:
            outside = Path(directory) / "review-checklist-structured.md"
            shutil.move(fixture.canonical, outside)
            fixture.canonical.symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "outside the repository or selected skills roots"):
                fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD", skills_roots=(fixture.root / "skills",))

    def test_changed_external_checklist_cannot_inherit_prior_evidence(self) -> None:
        with self._fixture() as fixture, tempfile.TemporaryDirectory() as directory:
            catalog = Path(directory) / "private"
            shutil.move(str(fixture.root / "skills"), catalog)
            fixture.canonical = catalog / "review-structured-artifact/references/review-checklist-structured.md"
            first = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD", skills_roots=(catalog,))
            fixture.prior.write_text(json.dumps(dataclasses.asdict(first)), encoding="utf-8")
            fixture.canonical.write_text(fixture.canonical.read_text().replace(fixture.question, "Changed question?"), encoding="utf-8")
            changed = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD", skills_roots=(catalog,),
                prior_receipt_path=fixture.prior, evidence_origin="prior")
            self.assertFalse(changed.valid)
            self.assertFalse(changed.prior_approval_eligible)
            (catalog / "review-structured-artifact/SKILL.md").unlink()
            with self.assertRaisesRegex(ValueError, "canonical checklist owner is not a file"):
                validator.load_canonical_checklist(fixture.canonical, fixture.root, skills_roots=(catalog,))

    def test_installed_cli_defaults_to_calling_project_and_own_catalog(self) -> None:
        with self._fixture() as fixture, tempfile.TemporaryDirectory() as directory:
            catalog = Path(directory) / "shared"
            shutil.move(str(fixture.root / "skills"), catalog)
            installed = catalog / "review-structured-artifact/scripts/validate_review_evidence.py"
            installed.parent.mkdir()
            shutil.copy2(MODULE_PATH, installed)
            canonical = catalog / "review-structured-artifact/references/review-checklist-structured.md"
            result = subprocess.run([sys.executable, str(installed), "--candidate", "candidate.md",
                "--authority", "authority.md", "--stage", "complete", "--pass-one-status", "not-required",
                "--verdict", "GOOD", "--expected-checklist", str(canonical), "--pair", str(canonical),
                "evidence/review.md", "--review-unit-manifest", "evidence/review-units.json"],
                cwd=fixture.root, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            receipt = json.loads(result.stdout)
            self.assertTrue(receipt["valid"])
            self.assertEqual(receipt["roots"]["project"], str(fixture.root.resolve()))

    def test_essential_defects_prevent_exhaustive_progression(self) -> None:
        with self._fixture() as fixture:
            receipt = fixture.validate(stage="pass-2", pass_one_status="material-defects", verdict="GOOD")
        self.assertFalse(receipt.valid)
        self.assertIn("material essential defects prohibit Pass 2 progression", receipt.errors)
        self.assertFalse(receipt.semantic_approval)

    def test_essentials_clear_is_not_final_approval(self) -> None:
        with self._fixture() as fixture:
            receipt = fixture.validate(stage="pass-1", pass_one_status="clear", verdict="GOOD", pairs=())
        self.assertFalse(receipt.valid)
        self.assertIn("Pass 1 cannot declare GOOD", receipt.errors)

    def test_final_review_requires_complete_current_coverage(self) -> None:
        with self._fixture() as fixture:
            fixture.completed.write_text("", encoding="utf-8")
            receipt = fixture.validate(stage="pass-2", pass_one_status="clear", verdict="GOOD")
        self.assertFalse(receipt.valid)
        self.assertIn("final review requires complete current checklist coverage", receipt.errors)

    def test_small_artifact_receives_one_complete_review(self) -> None:
        with self._fixture() as fixture:
            receipt = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD")
        self.assertTrue(receipt.valid, receipt.errors)
        self.assertEqual(receipt.expected_coverage, receipt.completed_coverage)
        self.assertFalse(receipt.semantic_approval)

    def test_declared_material_correction_returns_to_essentials(self) -> None:
        with self._fixture() as fixture:
            receipt = fixture.validate(stage="pass-2", pass_one_status="clear", verdict="GOOD", material_correction=True)
        self.assertFalse(receipt.valid)
        self.assertIn("a declared material correction must return to Pass 1", receipt.errors)

    def test_changed_candidate_cannot_inherit_stale_approval(self) -> None:
        with self._fixture() as fixture:
            first = fixture.validate(stage="pass-2", pass_one_status="clear", verdict="GOOD")
            fixture.prior.write_text(json.dumps(dataclasses.asdict(first)), encoding="utf-8")
            fixture.candidate.write_text("changed candidate\n", encoding="utf-8")
            receipt = fixture.validate(
                stage="pass-2", pass_one_status="clear", verdict="GOOD", prior_receipt_path=fixture.prior, evidence_origin="prior"
            )
        self.assertFalse(receipt.valid)
        self.assertFalse(receipt.prior_approval_eligible)
        self.assertIn("changed candidate, authority, or checklist cannot inherit prior approval", receipt.errors)

    def test_useful_repeated_example_passes_mechanics_and_remains_semantic(self) -> None:
        with self._fixture(question="Does the example explain the canonical contract?") as fixture:
            fixture.candidate.write_text(
                "The canonical contract owns the rule. Example: a reviewer applies that rule.\n",
                encoding="utf-8",
            )
            fixture.write_manifest()
            receipt = fixture.validate(stage="pass-2", pass_one_status="clear", verdict="GOOD")
        self.assertTrue(receipt.valid, receipt.errors)
        self.assertFalse(receipt.semantic_approval)

    def test_final_review_rejects_an_omitted_selected_supplement(self) -> None:
        with self._fixture() as fixture:
            supplement = fixture.write_checklist_pair("review-example", "Supplement question?")
            receipt = fixture.validate(
                stage="pass-2",
                pass_one_status="clear",
                verdict="GOOD",
                expected_canonical_paths=(fixture.canonical, supplement[0]),
            )
        self.assertFalse(receipt.valid)
        self.assertIn(
            "submitted canonical checklist pairs must exactly match the unique expected checklist set",
            receipt.errors,
        )

    def test_final_review_rejects_omitted_or_malformed_review_unit_evidence(self) -> None:
        with self._fixture() as fixture:
            omitted = fixture.validate(
                stage="pass-2",
                pass_one_status="clear",
                verdict="GOOD",
                review_unit_manifest_path=None,
            )
            fixture.manifest.write_text('{"schema":"wrong"}\n', encoding="utf-8")
            malformed = fixture.validate(stage="pass-2", pass_one_status="clear", verdict="GOOD")
        self.assertIn("final review requires a review-unit evidence manifest", omitted.errors)
        self.assertFalse(malformed.valid)
        self.assertTrue(any("review-unit manifest" in error for error in malformed.errors))

    def test_final_review_rejects_a_manifest_for_a_different_candidate(self) -> None:
        with self._fixture() as fixture:
            fixture.candidate.write_text("different candidate\n", encoding="utf-8")
            receipt = fixture.validate(stage="complete", pass_one_status="not-required", verdict="GOOD")
        self.assertFalse(receipt.valid)
        self.assertIn(
            "review-unit manifest candidate digest does not match the current candidate",
            receipt.errors,
        )

    def test_skill_package_checklist_uses_canonical_identifier_prefix(self) -> None:
        checklist_path = (
            validator.REPOSITORY_ROOT
            / "skills/review-a-skill/references/review-checklist-skill.md"
        )

        checklist = validator.load_canonical_checklist(checklist_path)

        expected_identifiers = tuple(
            validator.checklist_identifier("SKILL-PACKAGE", question)
            for question in checklist.questions
        )
        self.assertEqual(checklist.identifiers, expected_identifiers)
        self.assertEqual(checklist.identifiers[0], "SKILL-PACKAGE-69ffcb014471")
        self.assertTrue(
            all(identifier.startswith("SKILL-PACKAGE-") for identifier in checklist.identifiers)
        )

    def test_interface_patterns_checklist_uses_its_canonical_owner(self) -> None:
        checklist_path = (
            validator.REPOSITORY_ROOT
            / "skills/interface-patterns/references/review-checklist-interface-patterns.md"
        )

        checklist = validator.load_canonical_checklist(checklist_path)

        self.assertEqual(
            checklist.sha256,
            "80bb19e5354177501aaee41feac8fe6065a576eee14c02a3b29a99671a98fff5",
        )
        self.assertEqual(checklist.fields, validator.SHARED_COMPLETION_FIELDS)
        self.assertEqual(len(checklist.questions), 8)
        self.assertEqual(len(checklist.identifiers), 8)
        self.assertTrue(
            all(
                identifier.startswith("INTERFACE-PATTERNS-")
                for identifier in checklist.identifiers
            )
        )

    def test_full_receipt_accepts_the_interface_patterns_checklist(self) -> None:
        source_root = validator.REPOSITORY_ROOT
        generic_relative = validator.GENERIC_CHECKLIST_PATH
        interface_relative = Path(
            "skills/interface-patterns/references/review-checklist-interface-patterns.md"
        )
        source_paths = (
            generic_relative,
            Path("skills/review-structured-artifact/SKILL.md"),
            interface_relative,
            Path("skills/interface-patterns/SKILL.md"),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative_path in source_paths:
                destination = root / relative_path
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_root / relative_path, destination)
            generic = root / generic_relative
            interface = root / interface_relative
            evidence = root / "evidence"
            evidence.mkdir()
            candidate = evidence / "candidate.md"
            authority = evidence / "authority.md"
            manifest = evidence / "review-units.json"
            candidate.write_text("candidate\n", encoding="utf-8")
            authority.write_text("authority\n", encoding="utf-8")
            candidate_relative = candidate.relative_to(root).as_posix()
            authority_relative = authority.relative_to(root).as_posix()
            generic_completed = evidence / "generic.md"
            interface_completed = evidence / "interface.md"
            self._write_completed_checklist(
                generic,
                generic_completed,
                root,
                candidate_relative,
                authority_relative,
            )
            self._write_completed_checklist(
                interface,
                interface_completed,
                root,
                candidate_relative,
                authority_relative,
            )
            self._write_manifest(candidate, manifest, root)

            receipt = validator.validate_review_evidence(
                candidate_path=candidate,
                authority_paths=(authority,),
                pairs=(
                    (generic, generic_completed),
                    (interface, interface_completed),
                ),
                expected_canonical_paths=(generic, interface),
                review_unit_manifest_path=manifest,
                stage="complete",
                pass_one_status="not-required",
                declared_verdict="GOOD",
                repository_root=root,
            )

        self.assertTrue(receipt.valid, receipt.errors)
        self.assertEqual(receipt.expected_coverage, receipt.completed_coverage)
        self.assertFalse(receipt.semantic_approval)

    def test_canonical_checklist_requires_a_real_owning_skill(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            canonical = (
                root
                / "skills/interface-patterns/references/review-checklist-interface-patterns.md"
            )
            canonical.parent.mkdir(parents=True)
            canonical.write_text("# Checklist\n", encoding="utf-8")

            with self.assertRaisesRegex(
                ValueError, "canonical checklist owner is not a file"
            ):
                validator.load_canonical_checklist(canonical, root)

    def test_canonical_checklist_rejects_malformed_repository_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            owner = root / "skills/interface-patterns/SKILL.md"
            owner.parent.mkdir(parents=True)
            owner.write_text("# Interface Patterns\n", encoding="utf-8")
            malformed = (
                root
                / "skills/interface-patterns/checklists/review-checklist-interface-patterns.md"
            )
            malformed.parent.mkdir(parents=True)
            malformed.write_text("# Checklist\n", encoding="utf-8")

            with self.assertRaisesRegex(
                ValueError, "canonical checklist is not a repository review source"
            ):
                validator.load_canonical_checklist(malformed, root)

    def test_canonical_checklist_rejects_a_different_internal_owner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            canonical = (
                root
                / "skills/interface-patterns/references/review-checklist-interface-patterns.md"
            )
            canonical.parent.mkdir(parents=True)
            canonical.write_text("# Checklist\n", encoding="utf-8")
            different_owner = root / "skills/different-pattern/SKILL.md"
            different_owner.parent.mkdir(parents=True)
            different_owner.write_text("# Different Pattern\n", encoding="utf-8")
            owner = root / "skills/interface-patterns/SKILL.md"
            owner.symlink_to(different_owner)

            with self.assertRaisesRegex(
                ValueError,
                "canonical checklist owner does not resolve to its owning skill source",
            ):
                validator.load_canonical_checklist(canonical, root)

    def test_canonical_checklist_and_owner_must_resolve_inside_repository(self) -> None:
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            root = Path(directory)
            outside_root = Path(outside)
            outside_checklist = outside_root / "review-checklist-interface-patterns.md"
            outside_checklist.write_text("# Checklist\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "canonical checklist is outside the repository"):
                validator.load_canonical_checklist(outside_checklist, root)

            canonical = (
                root
                / "skills/interface-patterns/references/review-checklist-interface-patterns.md"
            )
            canonical.parent.mkdir(parents=True)
            canonical.write_text("# Checklist\n", encoding="utf-8")
            outside_owner = outside_root / "SKILL.md"
            outside_owner.write_text("# Interface Patterns\n", encoding="utf-8")
            owner = root / "skills/interface-patterns/SKILL.md"
            owner.symlink_to(outside_owner)
            with self.assertRaisesRegex(
                ValueError, "canonical checklist owner is outside the repository"
            ):
                validator.load_canonical_checklist(canonical, root)

    def test_repository_checklist_identifier_namespaces_are_disjoint(self) -> None:
        checklist_paths = {
            "STRUCT-": (
                validator.REPOSITORY_ROOT
                / "skills/review-structured-artifact/references/review-checklist-structured.md"
            ),
            "SKILL-DESIGN-": (
                validator.REPOSITORY_ROOT
                / "skills/review-a-skill-design/references/review-checklist-skill-design.md"
            ),
            "SKILL-PACKAGE-": (
                validator.REPOSITORY_ROOT
                / "skills/review-a-skill/references/review-checklist-skill.md"
            ),
        }
        identifier_sets = {
            prefix: set(validator.load_canonical_checklist(path).identifiers)
            for prefix, path in checklist_paths.items()
        }

        for prefix, identifiers in identifier_sets.items():
            self.assertTrue(identifiers)
            self.assertTrue(
                all(identifier.startswith(prefix) for identifier in identifiers)
            )
        self.assertTrue(identifier_sets["STRUCT-"].isdisjoint(identifier_sets["SKILL-DESIGN-"]))
        self.assertTrue(identifier_sets["STRUCT-"].isdisjoint(identifier_sets["SKILL-PACKAGE-"]))
        self.assertTrue(
            identifier_sets["SKILL-DESIGN-"].isdisjoint(
                identifier_sets["SKILL-PACKAGE-"]
            )
        )

    def _write_completed_checklist(
        self,
        canonical_path: Path,
        completed_path: Path,
        root: Path,
        candidate_relative: str,
        authority_relative: str,
    ) -> None:
        canonical = validator.load_canonical_checklist(canonical_path, root)
        values = {
            "Status": "pass",
            "Evidence type": "summary",
            "Evidence source": candidate_relative,
            "Evidence": "Current content is represented.",
            "Assessment": "Mechanical fields are complete.",
            "Correction": "None.",
            "Authority": authority_relative,
            "Impact": "None.",
            "Exact target location": f"{candidate_relative}:1",
        }
        records: list[str] = []
        for identifier, question in zip(canonical.identifiers, canonical.questions):
            question_values = {**values, "Question": question}
            fields = "".join(
                f"- {field}: {question_values[field]}\n" for field in canonical.fields
            )
            records.append(f"## {identifier}\n\n{fields}")
        completed_path.write_text("\n".join(records), encoding="utf-8")

    def _write_manifest(self, candidate: Path, manifest: Path, root: Path) -> None:
        candidate_relative = candidate.relative_to(root).as_posix()
        candidate_text = candidate.read_text(encoding="utf-8").splitlines()[0]
        payload = {
            "schema": validator.REVIEW_UNIT_MANIFEST_SCHEMA,
            "candidate": {
                "path": candidate_relative,
                "sha256": hashlib.sha256(candidate.read_bytes()).hexdigest(),
            },
            "review_units": [
                {
                    "id": "unit-1",
                    "location": f"{candidate_relative}:1",
                    "text": candidate_text,
                    "text_sha256": hashlib.sha256(
                        candidate_text.encode("utf-8")
                    ).hexdigest(),
                    "needed": {
                        "status": "pass",
                        "evidence": "The semantic judge selected this review unit.",
                        "correction": "None required.",
                    },
                    "clear": {
                        "status": "pass",
                        "evidence": "The semantic judge found the unit clear.",
                        "correction": "None required.",
                    },
                    "definite_reference": {
                        "status": "n/a",
                        "evidence": "The unit has no applicable definite reference.",
                        "correction": "None required.",
                    },
                }
            ],
        }
        payload["manifest_sha256"] = hashlib.sha256(
            json.dumps(
                payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")
        ).hexdigest()
        manifest.write_text(json.dumps(payload), encoding="utf-8")

    def _fixture(self, question: str = "Does the review cover the current question?"):
        return _FixtureContext(question)


class _FixtureContext:
    def __init__(self, question: str) -> None:
        self.question = question
        self.temporary = tempfile.TemporaryDirectory()

    def __enter__(self):
        self.root = Path(self.temporary.name)
        self.candidate = self.root / "candidate.md"
        self.authority = self.root / "authority.md"
        self.canonical = self.root / "skills/review-structured-artifact/references/review-checklist-structured.md"
        self.skill = self.root / "skills/review-structured-artifact/SKILL.md"
        self.completed = self.root / "evidence/review.md"
        self.manifest = self.root / "evidence/review-units.json"
        self.prior = self.root / "evidence/prior.json"
        self.canonical.parent.mkdir(parents=True)
        self.completed.parent.mkdir(parents=True)
        self.candidate.write_text("candidate\n", encoding="utf-8")
        self.authority.write_text("authority\n", encoding="utf-8")
        self.skill.write_text("# Review Structured Artifact\n", encoding="utf-8")
        fields = (
            "Status", "Question", "Evidence type", "Evidence source", "Evidence",
            "Assessment", "Correction", "Authority", "Impact", "Exact target location",
        )
        self.canonical.write_text(
            "# Checklist\n\n## Completion Format\n\n"
            + "".join(f"- {field}: required.\n" for field in fields)
            + f"\n## Questions\n\n- Question: {self.question}\n",
            encoding="utf-8",
        )
        identifier = validator.checklist_identifier("STRUCT", self.question)
        self.completed.write_text(
            f"## {identifier}\n\n"
            "- Status: pass\n"
            f"- Question: {self.question}\n"
            "- Evidence type: summary\n"
            "- Evidence source: candidate.md\n"
            "- Evidence: Current content is represented.\n"
            "- Assessment: Mechanical fields are complete.\n"
            "- Correction: None.\n"
            "- Authority: authority.md\n"
            "- Impact: None.\n"
            "- Exact target location: candidate.md:1\n",
            encoding="utf-8",
        )
        self.write_manifest()
        return self

    def __exit__(self, *args):
        self.temporary.cleanup()

    def validate(
        self,
        *,
        stage,
        pass_one_status,
        verdict,
        pairs=None,
        expected_canonical_paths=None,
        review_unit_manifest_path=Ellipsis,
        **kwargs,
    ):
        return validator.validate_review_evidence(
            candidate_path=self.candidate,
            authority_paths=(self.authority,),
            pairs=((self.canonical, self.completed),) if pairs is None else pairs,
            expected_canonical_paths=(
                (self.canonical,)
                if expected_canonical_paths is None
                else expected_canonical_paths
            ),
            review_unit_manifest_path=(
                self.manifest
                if review_unit_manifest_path is Ellipsis
                else review_unit_manifest_path
            ),
            stage=stage,
            pass_one_status=pass_one_status,
            declared_verdict=verdict,
            repository_root=self.root,
            **kwargs,
        )

    def write_checklist_pair(self, skill_name: str, question: str):
        canonical = self.root / f"skills/{skill_name}/references/review-checklist-{skill_name.removeprefix('review-')}.md"
        skill = self.root / f"skills/{skill_name}/SKILL.md"
        completed = self.root / f"evidence/{skill_name}.md"
        canonical.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(f"# {skill_name}\n", encoding="utf-8")
        canonical.write_text(
            self.canonical.read_text(encoding="utf-8").replace(self.question, question),
            encoding="utf-8",
        )
        prefix = skill_name.removeprefix("review-").upper()
        identifier = validator.checklist_identifier(prefix, question)
        completed.write_text(
            self.completed.read_text(encoding="utf-8")
            .replace(validator.checklist_identifier("STRUCT", self.question), identifier)
            .replace(self.question, question),
            encoding="utf-8",
        )
        return canonical, completed

    def write_manifest(self) -> None:
        candidate_text = self.candidate.read_text(encoding="utf-8").splitlines()[0]
        payload = {
            "schema": validator.REVIEW_UNIT_MANIFEST_SCHEMA,
            "candidate": {
                "path": "candidate.md",
                "sha256": hashlib.sha256(self.candidate.read_bytes()).hexdigest(),
            },
            "review_units": [
                {
                    "id": "unit-1",
                    "location": "candidate.md:1",
                    "text": candidate_text,
                    "text_sha256": hashlib.sha256(candidate_text.encode("utf-8")).hexdigest(),
                    "needed": {
                        "status": "pass",
                        "evidence": "The semantic judge selected this review unit.",
                        "correction": "None required.",
                    },
                    "clear": {
                        "status": "pass",
                        "evidence": "The semantic judge found the unit clear.",
                        "correction": "None required.",
                    },
                    "definite_reference": {
                        "status": "n/a",
                        "evidence": "The unit has no applicable definite reference.",
                        "correction": "None required.",
                    },
                }
            ],
        }
        payload["manifest_sha256"] = hashlib.sha256(
            json.dumps(
                payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")
        ).hexdigest()
        self.manifest.write_text(json.dumps(payload), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
