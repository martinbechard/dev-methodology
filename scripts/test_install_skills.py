# Copyright (c) 2026 Martin.Bechard@DevConsult.ca
# AI attribution: Modified with AI assistance.
# Summary: Verifies bundle deployment, MCP configuration, ownership, cleanup, and removal.

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import ModuleType
from unittest.mock import patch


INSTALLER_PATH = Path(__file__).with_name("install-skills.py")
README_PATH = INSTALLER_PATH.parents[1] / "README.md"
BUILD_SKILL_DOCS_PATH = Path(__file__).with_name("build-skill-docs.py")
BUILD_SKILL_DOCS_MODULE_NAME = "install_test_build_skill_docs"
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SKILL_FILE_CONTENT = "---\nname: alpha\ndescription: Alpha skill.\n---\n"
UPDATED_SKILL_FILE_CONTENT = "---\nname: alpha\ndescription: Updated alpha skill.\n---\n"
SECOND_SKILL_FILE_CONTENT = "---\nname: beta\ndescription: Beta skill.\n---\n"
SYMLINK_TARGET_SKILL_FILE_CONTENT = "---\nname: alpha\ndescription: Symlink target skill.\n---\n"
CACHE_FILE_CONTENT = "compiled"
SOURCE_OPENAI_METADATA = "display_name: Source Alpha\n"
MANIFEST_SCHEMA_VERSION = 1
BUNDLE_ID = "dev-methodology"
SKILL_ARTIFACT_TYPE = "skill"
AGENT_ARTIFACT_TYPE = "agent"
AGENT_FILE_CONTENT = 'name = "reviewer"\ndescription = "Review."\ndeveloper_instructions = "Review."\n'


def load_installer() -> ModuleType:
    spec = importlib.util.spec_from_file_location("install_skills", INSTALLER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load install-skills.py")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_build_skill_docs() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        BUILD_SKILL_DOCS_MODULE_NAME,
        BUILD_SKILL_DOCS_PATH,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load build-skill-docs.py")

    module = importlib.util.module_from_spec(spec)
    sys.modules[BUILD_SKILL_DOCS_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


class InstallSkillsTests(unittest.TestCase):
    def create_skill(self, root: Path, name: str, content: str = SKILL_FILE_CONTENT) -> Path:
        skill = root / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(content, encoding="utf-8")
        return skill

    def create_detection_skill(self, root: Path) -> Path:
        skill = self.create_skill(root, "detect-technology-skills")
        registry = skill / "references/technology-skill-detection-registry.yaml"
        registry.parent.mkdir()
        registry.write_text("schema: technology-skill-detection-registry\n", encoding="utf-8")
        return skill

    def artifact_digest(self, path: Path) -> str:
        digest = hashlib.sha256()
        paths = (
            [path]
            if path.is_file()
            else sorted(item for item in path.rglob("*") if item.is_file())
        )
        for item in paths:
            relative_path = (
                item.name if path.is_file() else item.relative_to(path).as_posix()
            )
            digest.update(relative_path.encode("utf-8"))
            digest.update(item.read_bytes())
        return digest.hexdigest()

    def write_manifest(
        self,
        destination: Path,
        adapter: str,
        artifacts: list[dict[str, str]],
    ) -> None:
        manifest = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "bundle_id": BUNDLE_ID,
            "adapter": adapter,
            "source": "test-source",
            "updated_at": "2026-01-01T00:00:00+00:00",
            "artifacts": artifacts,
        }
        destination.mkdir(parents=True, exist_ok=True)
        (destination / ".dev-methodology-install.json").write_text(
            json.dumps(manifest, sort_keys=True),
            encoding="utf-8",
        )

    def create_manifest(
        self,
        destination: Path,
        skill_names: list[str],
        *,
        adapter: str = "generic",
    ) -> None:
        self.write_manifest(
            destination,
            adapter,
            [
                {
                    "type": SKILL_ARTIFACT_TYPE,
                    "name": skill_name,
                    "path": skill_name,
                    "sha256": self.artifact_digest(destination / skill_name),
                }
                for skill_name in skill_names
            ],
        )

    def create_agent_manifest(
        self,
        destination: Path,
        agent_names: list[str],
        *,
        adapter: str = "codex",
        extension: str = ".toml",
    ) -> None:
        self.write_manifest(
            destination,
            adapter,
            [
                {
                    "type": AGENT_ARTIFACT_TYPE,
                    "name": agent_name,
                    "path": f"{agent_name}{extension}",
                    "sha256": self.artifact_digest(destination / f"{agent_name}{extension}"),
                }
                for agent_name in agent_names
            ],
        )

    def write_agent_generation_manifest(
        self,
        source: Path,
        adapter: str,
        *,
        delivery: str = "by-reference",
        inline: bool | None = None,
        digest: str | None = None,
        referenced_fixed_skills: tuple[str, ...] = (),
    ) -> Path:
        """Write generation metadata that owns every native agent in source."""

        extension = ".toml" if adapter == "codex" else ".md"
        agents = sorted(source.glob(f"*{extension}"))
        manifest = {
            "generationOptions": {
                "coreSkillDelivery": delivery,
                "inlineCoreSkills": delivery == "inline" if inline is None else inline,
            },
            "adapters": {
                adapter: {
                    "agents": [
                        {
                            "name": agent.stem,
                            "output": f"{adapter}/agents/{agent.name}",
                            "referencedFixedSkills": list(referenced_fixed_skills),
                            "sha256": digest or hashlib.sha256(agent.read_bytes()).hexdigest(),
                        }
                        for agent in agents
                    ]
                }
            },
        }
        manifest_path = source.parent / "agent-generation-manifest.json"
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return manifest_path

    def write_actual_codex_agent_generation_plan(self, root: Path) -> Path:
        """Render the repository's current Codex role plan into an isolated fixture."""

        build_skill_docs = load_build_skill_docs()
        skill_payload = build_skill_docs.build_payload()
        roles = build_skill_docs.load_role_definitions(set(skill_payload["skills"]))
        outputs = build_skill_docs.expected_role_outputs(roles)
        generated_root = root / "generated" / "adapters"
        agents_source = generated_root / "codex" / "agents"
        agents_source.mkdir(parents=True)
        for output_path, content in outputs.items():
            if output_path.parent == build_skill_docs.CODEX_AGENT_OUTPUT_ROOT:
                (agents_source / output_path.name).write_text(content, encoding="utf-8")
        (generated_root / "agent-generation-manifest.json").write_text(
            outputs[build_skill_docs.AGENT_GENERATION_MANIFEST_PATH],
            encoding="utf-8",
        )
        return agents_source

    def read_manifest_skill_names(self, destination: Path) -> list[str]:
        manifest = json.loads(
            (destination / ".dev-methodology-install.json").read_text(encoding="utf-8")
        )
        return [
            artifact["name"]
            for artifact in manifest["artifacts"]
            if artifact["type"] == SKILL_ARTIFACT_TYPE
        ]

    def read_manifest_agent_names(self, destination: Path) -> list[str]:
        manifest = json.loads(
            (destination / ".dev-methodology-install.json").read_text(encoding="utf-8")
        )
        return [
            artifact["name"]
            for artifact in manifest["artifacts"]
            if artifact["type"] == AGENT_ARTIFACT_TYPE
        ]

    def _tree_snapshot(self, root: Path) -> tuple[tuple[str, str, bytes], ...]:
        if not root.exists():
            return ()
        return tuple(
            (
                path.relative_to(root).as_posix(),
                "directory" if path.is_dir() else "file",
                b"" if path.is_dir() else path.read_bytes(),
            )
            for path in sorted(root.rglob("*"))
        )

    def test_installs_skill_directories_and_ignores_generated_cache(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            alpha = self.create_skill(source, "alpha")
            self.create_skill(source, "beta", SECOND_SKILL_FILE_CONTENT)
            cache = alpha / "__pycache__"
            cache.mkdir()
            (cache / "ignored.pyc").write_text(CACHE_FILE_CONTENT, encoding="utf-8")

            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(["--source", str(source), "--dest", str(destination)])

            self.assertEqual(exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertEqual((destination / "alpha" / "SKILL.md").read_text(encoding="utf-8"), SKILL_FILE_CONTENT)
            self.assertEqual((destination / "beta" / "SKILL.md").read_text(encoding="utf-8"), SECOND_SKILL_FILE_CONTENT)
            self.assertFalse((destination / "alpha" / "__pycache__").exists())

    def test_dry_run_ignores_cache_only_retired_skill_directories(self) -> None:
        """Ignore retired skill shells whose only files are Python bytecode caches."""

        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, "alpha")
            for retired_name in ("agent-claim", "agent-claim-command"):
                cache = source / retired_name / "scripts" / "__pycache__"
                cache.mkdir(parents=True)
                (cache / "claim.cpython-311.pyc").write_bytes(b"compiled")

            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--dry-run",
                    ]
                )

        self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
        self.assertNotIn("agent-claim", output.getvalue())

    def test_dry_run_rejects_incomplete_intended_skill_directory(self) -> None:
        """Reject maintained source content when its package lacks SKILL.md."""

        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, "alpha")
            incomplete_source = source / "intended-skill" / "scripts"
            incomplete_source.mkdir(parents=True)
            (incomplete_source / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")

            error_output = io.StringIO()
            with redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--dry-run",
                    ]
                )

        self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
        self.assertIn(
            "skill source contains incomplete skill directories: intended-skill",
            error_output.getvalue(),
        )

    def test_skip_invalid_publishes_valid_skills_and_preserves_owned_copy(self) -> None:
        """Publish valid skills while retaining an installed copy of an invalid source."""

        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, "alpha")
            incomplete_source = source / "intended-skill" / "scripts"
            incomplete_source.mkdir(parents=True)
            (incomplete_source / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
            installed = self.create_skill(destination, "intended-skill")
            self.create_manifest(destination, ["intended-skill"])
            (installed / "SKILL.md").write_text(
                "---\nname: intended-skill\ndescription: Locally retained.\n---\n",
                encoding="utf-8",
            )
            installed_bytes = (installed / "SKILL.md").read_bytes()

            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--skip-invalid",
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertTrue((destination / "alpha/SKILL.md").is_file())
            self.assertEqual(
                installed_bytes,
                (destination / "intended-skill/SKILL.md").read_bytes(),
            )
            self.assertEqual(
                ["alpha", "intended-skill"],
                self.read_manifest_skill_names(destination),
            )
            self.assertIn(
                "error: skipped invalid skill directory intended-skill: missing non-empty SKILL.md",
                output.getvalue(),
            )
            self.assertIn(
                "partial publication: skipped 1 invalid skill directory",
                output.getvalue(),
            )

    def test_project_wiki_template_resolves_from_source_and_installed_catalogs(
        self,
    ) -> None:
        """Resolve the project wiki template through one portable catalog path."""

        installer = load_installer()
        source_catalog_root = REPOSITORY_ROOT / "skills"
        catalog_relative_template = Path(
            "route-documentation-work/assets/templates/project-wiki-template.md"
        )
        project_wiki_create_text = (
            source_catalog_root / "project-wiki-create" / "SKILL.md"
        ).read_text(encoding="utf-8")

        self.assertIn("active skill catalog root", project_wiki_create_text)
        self.assertIn(
            "available route-documentation-work skill entry",
            project_wiki_create_text,
        )
        self.assertIn(
            "repository's skills directory as that catalog root",
            project_wiki_create_text,
        )
        self.assertNotIn(
            "skills/route-documentation-work/assets/templates/project-wiki-template.md",
            project_wiki_create_text,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            installed_catalog_root = Path(temp_dir) / "installed-skills"
            with redirect_stdout(io.StringIO()):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source_catalog_root),
                        "--dest",
                        str(installed_catalog_root),
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            expected_template = (
                source_catalog_root / catalog_relative_template
            ).read_bytes()
            self.assertIn(b"# TODO Project Wiki Methodology", expected_template)
            for catalog_root in (source_catalog_root, installed_catalog_root):
                with self.subTest(catalog_root=catalog_root):
                    template = catalog_root / catalog_relative_template
                    self.assertTrue(template.is_file())
                    self.assertEqual(expected_template, template.read_bytes())

    def test_skips_existing_skills_unless_replace_is_requested(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            alpha = self.create_skill(source, "alpha")

            first_output = io.StringIO()
            with redirect_stdout(first_output):
                first_exit_code = installer.main(["--source", str(source), "--dest", str(destination)])
            (alpha / "SKILL.md").write_text(UPDATED_SKILL_FILE_CONTENT, encoding="utf-8")

            output = io.StringIO()
            with redirect_stdout(output):
                second_exit_code = installer.main(["--source", str(source), "--dest", str(destination)])

            self.assertEqual(first_exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertEqual(second_exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertIn("skipped alpha", output.getvalue())
            self.assertEqual((destination / "alpha" / "SKILL.md").read_text(encoding="utf-8"), SKILL_FILE_CONTENT)

            replace_output = io.StringIO()
            with redirect_stdout(replace_output):
                replace_exit_code = installer.main(["--source", str(source), "--dest", str(destination), "--replace"])

            self.assertEqual(replace_exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertEqual((destination / "alpha" / "SKILL.md").read_text(encoding="utf-8"), UPDATED_SKILL_FILE_CONTENT)

    def test_owned_customization_requires_discrepancy_analysis_override(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            alpha = self.create_skill(source, "alpha")

            with redirect_stdout(io.StringIO()):
                first_exit_code = installer.main(["--source", str(source), "--dest", str(destination)])
            self.assertEqual(installer.SUCCESS_EXIT_CODE, first_exit_code)

            customized_content = "---\nname: alpha\ndescription: Customer customization.\n---\n"
            (destination / "alpha" / "SKILL.md").write_text(customized_content, encoding="utf-8")
            (alpha / "SKILL.md").write_text(UPDATED_SKILL_FILE_CONTENT, encoding="utf-8")

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                protected_exit_code = installer.main(
                    ["--source", str(source), "--dest", str(destination), "--replace"]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, protected_exit_code)
            self.assertIn("require discrepancy analysis", error_output.getvalue())
            self.assertEqual(
                customized_content,
                (destination / "alpha" / "SKILL.md").read_text(encoding="utf-8"),
            )

            with redirect_stdout(io.StringIO()):
                approved_exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--replace-customized",
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, approved_exit_code)
            self.assertEqual(
                UPDATED_SKILL_FILE_CONTENT,
                (destination / "alpha" / "SKILL.md").read_text(encoding="utf-8"),
            )

    def test_scope_defaults_destinations_for_each_adapter(self) -> None:
        installer = load_installer()

        home = Path("/home/example")
        project = Path("/workspace/example")
        expected = {
            "generic": (Path(".agents/skills"), None),
            "codex": (Path(".agents/skills"), Path(".codex/agents")),
            "claude": (Path(".claude/skills"), Path(".claude/agents")),
            "gemini": (Path(".gemini/skills"), Path(".gemini/agents")),
            "junie": (Path(".junie/skills"), Path(".junie/agents")),
        }
        for adapter_name, (skills_path, agents_path) in expected.items():
            with self.subTest(adapter=adapter_name):
                adapter = installer.ADAPTERS[adapter_name]
                self.assertEqual(
                    (home / skills_path, home / agents_path if agents_path is not None else None),
                    installer.default_destinations(adapter, "user", home=home),
                )
                self.assertEqual(
                    (
                        project / skills_path,
                        project / agents_path if agents_path is not None else None,
                    ),
                    installer.default_destinations(adapter, "project", project_root=project),
                )

    def test_main_installs_to_user_and_project_scope_destinations(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for scope, base_method in (("user", "home"), ("project", "cwd")):
                with self.subTest(scope=scope):
                    case_root = root / scope
                    base = case_root / "base"
                    source = case_root / "source"
                    agents_source = case_root / "agents-source"
                    base.mkdir(parents=True)
                    self.create_skill(source, "alpha")
                    agents_source.mkdir(parents=True)
                    (agents_source / "reviewer.toml").write_text(
                        AGENT_FILE_CONTENT,
                        encoding="utf-8",
                    )
                    self.write_agent_generation_manifest(agents_source, "codex")

                    with patch.object(installer.Path, base_method, return_value=base):
                        exit_code = installer.main(
                            [
                                "--adapter",
                                "codex",
                                "--source",
                                str(source),
                                "--scope",
                                scope,
                                "--configure-mcp",
                                "false",
                                "--install-agents",
                                "--agents-source",
                                str(agents_source),
                            ]
                        )

                    self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
                    self.assertTrue((base / ".agents/skills/alpha/SKILL.md").is_file())
                    self.assertTrue((base / ".codex/agents/reviewer.toml").is_file())

    def test_codex_project_deployment_creates_mcp_config_when_none_exists(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "project"
            source = root / "source"
            executable = root / "bin" / "mcp-agent-ops"
            self.create_skill(source, "alpha")
            project.mkdir()
            executable.parent.mkdir()
            executable.write_text("server", encoding="utf-8")

            with patch.object(installer.Path, "cwd", return_value=project):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--mcp-agent-ops-executable",
                        str(executable),
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            config_path = project / ".codex/config.toml"
            config = config_path.read_text(encoding="utf-8")
            self.assertIn("[mcp_servers.mcp-agent-ops]", config)
            self.assertIn(f'command = "{executable.resolve()}"', config)
            self.assertIn(
                f'MCP_AGENT_OPS_SKILL_ROOTS = "{(project / ".agents/skills").resolve()}"',
                config,
            )
            self.assertIn(
                f'MCP_AGENT_OPS_WORKSPACE_ROOTS = "{project.resolve()}"',
                config,
            )
            self.assertFalse(config_path.with_suffix(".toml.bak").exists())

    def test_each_terminology_family_skill_configures_reference_loading(self) -> None:
        installer = load_installer()

        for skill_name in sorted(installer.MCP_REFERENCE_SKILL_NAMES):
            with self.subTest(skill=skill_name), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                project = root / "project"
                source = root / "source"
                user_home = root / "user-home"
                executable = root / "bin" / "mcp-agent-ops"
                self.create_skill(source, skill_name)
                project.mkdir()
                user_home.mkdir()
                executable.parent.mkdir()
                executable.write_text("server", encoding="utf-8")

                with (
                    patch.object(installer.Path, "cwd", return_value=project),
                    patch.object(installer.Path, "home", return_value=user_home),
                    redirect_stdout(io.StringIO()),
                ):
                    exit_code = installer.main(
                        [
                            "--adapter",
                            "codex",
                            "--source",
                            str(source),
                            "--scope",
                            "project",
                            "--mcp-agent-ops-executable",
                            str(executable),
                        ]
                    )

                self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
                config = (project / ".codex/config.toml").read_text(encoding="utf-8")
                expected_roots = os.pathsep.join(
                    (
                        *(
                            str((user_home / relative_path).resolve())
                            for relative_path in installer.MCP_USER_REFERENCE_RELATIVE_PATHS
                        ),
                    )
                )
                self.assertIn(
                    f'MCP_AGENT_OPS_REFERENCE_ROOTS = "{expected_roots}"',
                    config,
                )
                self.assertNotIn(
                    'MCP_AGENT_OPS_REFERENCE_NAMES = "terminology.md"',
                    config,
                )

    def test_retained_terminology_skill_keeps_reference_configuration(self) -> None:
        installer = load_installer()

        for skill_name in sorted(installer.MCP_REFERENCE_SKILL_NAMES):
            with self.subTest(skill=skill_name), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                project = root / "project"
                initial_source = root / "initial-source"
                later_source = root / "later-source"
                user_home = root / "user-home"
                executable = root / "bin" / "mcp-agent-ops"
                self.create_skill(initial_source, skill_name)
                self.create_skill(later_source, "alpha")
                project.mkdir()
                user_home.mkdir()
                executable.parent.mkdir()
                executable.write_text("server", encoding="utf-8")

                with (
                    patch.object(installer.Path, "cwd", return_value=project),
                    patch.object(installer.Path, "home", return_value=user_home),
                    redirect_stdout(io.StringIO()),
                ):
                    initial_exit_code = installer.main(
                        [
                            "--adapter",
                            "codex",
                            "--source",
                            str(initial_source),
                            "--scope",
                            "project",
                            "--mcp-agent-ops-executable",
                            str(executable),
                        ]
                    )
                    retained_exit_code = installer.main(
                        [
                            "--adapter",
                            "codex",
                            "--source",
                            str(later_source),
                            "--scope",
                            "project",
                            "--cleanup",
                            "false",
                        ]
                    )

                self.assertEqual(installer.SUCCESS_EXIT_CODE, initial_exit_code)
                self.assertEqual(installer.SUCCESS_EXIT_CODE, retained_exit_code)
                self.assertTrue(
                    (project / ".agents/skills" / skill_name / "SKILL.md").is_file()
                )
                config = (project / ".codex/config.toml").read_text(encoding="utf-8")
                self.assertIn("MCP_AGENT_OPS_REFERENCE_ROOTS", config)
                self.assertNotIn(
                    'MCP_AGENT_OPS_REFERENCE_NAMES = "terminology.md"',
                    config,
                )

    def test_cleanup_of_last_owned_family_skill_removes_reference_configuration(
        self,
    ) -> None:
        installer = load_installer()

        for skill_name in sorted(installer.MCP_REFERENCE_SKILL_NAMES):
            with self.subTest(skill=skill_name), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                project = root / "project"
                initial_source = root / "initial-source"
                later_source = root / "later-source"
                user_home = root / "user-home"
                executable = root / "bin" / "mcp-agent-ops"
                self.create_skill(initial_source, skill_name)
                self.create_skill(later_source, "alpha")
                project.mkdir()
                user_home.mkdir()
                executable.parent.mkdir()
                executable.write_text("server", encoding="utf-8")

                with (
                    patch.object(installer.Path, "cwd", return_value=project),
                    patch.object(installer.Path, "home", return_value=user_home),
                    redirect_stdout(io.StringIO()),
                ):
                    initial_exit_code = installer.main(
                        [
                            "--adapter",
                            "codex",
                            "--source",
                            str(initial_source),
                            "--scope",
                            "project",
                            "--mcp-agent-ops-executable",
                            str(executable),
                        ]
                    )
                    cleanup_exit_code = installer.main(
                        [
                            "--adapter",
                            "codex",
                            "--source",
                            str(later_source),
                            "--scope",
                            "project",
                        ]
                    )

                self.assertEqual(installer.SUCCESS_EXIT_CODE, initial_exit_code)
                self.assertEqual(installer.SUCCESS_EXIT_CODE, cleanup_exit_code)
                self.assertFalse(
                    (project / ".agents/skills" / skill_name).exists()
                )
                config = (project / ".codex/config.toml").read_text(encoding="utf-8")
                self.assertNotIn("MCP_AGENT_OPS_REFERENCE_ROOTS", config)
                self.assertNotIn("MCP_AGENT_OPS_REFERENCE_NAMES", config)

    def test_unowned_terminology_skill_keeps_reference_configuration(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "project"
            source = root / "source"
            user_home = root / "user-home"
            executable = root / "bin" / "mcp-agent-ops"
            self.create_skill(source, "alpha")
            self.create_skill(project / ".agents/skills", "terminology-standard")
            user_home.mkdir()
            executable.parent.mkdir()
            executable.write_text("server", encoding="utf-8")

            with (
                patch.object(installer.Path, "cwd", return_value=project),
                patch.object(installer.Path, "home", return_value=user_home),
                redirect_stdout(io.StringIO()),
            ):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--mcp-agent-ops-executable",
                        str(executable),
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            config = (project / ".codex/config.toml").read_text(encoding="utf-8")
            self.assertIn("MCP_AGENT_OPS_REFERENCE_ROOTS", config)
            self.assertNotIn(
                'MCP_AGENT_OPS_REFERENCE_NAMES = "terminology.md"',
                config,
            )

    def test_user_scope_reconciles_existing_terminology_reference_configuration(
        self,
    ) -> None:
        installer = load_installer()

        for adapter_name in ("codex", "junie"):
            with self.subTest(adapter=adapter_name), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                source = root / "source"
                later_source = root / "later-source"
                user_home = root / "user-home"
                invocation = root / "invocation"
                self.create_skill(source, "terminology-standard")
                self.create_skill(later_source, "alpha")
                user_home.mkdir()
                invocation.mkdir()
                custom_reference = user_home / "custom-reference"
                old_roots = os.pathsep.join(map(str, (user_home / ".agents/references",
                                                    user_home / ".codex/references", custom_reference)))
                if adapter_name == "codex":
                    config_path = user_home / ".codex/config.toml"
                    original = (
                        '[mcp_servers.mcp-agent-ops]\n'
                        'enabled = true\n'
                        'required = false\n'
                        'command = "/installed/server"\n'
                        f'startup_timeout_sec = {installer.MCP_STARTUP_TIMEOUT_SECONDS}\n'
                        f'tool_timeout_sec = {installer.MCP_TOOL_TIMEOUT_SECONDS}\n\n'
                        '[mcp_servers.mcp-agent-ops.env]\n'
                        'MCP_AGENT_OPS_SKILL_ROOTS = "/stale/skills"\n'
                        f'MCP_AGENT_OPS_REFERENCE_ROOTS = "{old_roots}"\n'
                        'MCP_AGENT_OPS_REFERENCE_NAMES = "terminology.md"\n'
                        'MCP_AGENT_OPS_DETECTION_REGISTRY = "/stale/registry.yaml"\n'
                        'MCP_AGENT_OPS_WORKSPACE_ROOTS = "/stale/workspace"\n'
                    )
                else:
                    config_path = user_home / ".junie/mcp.json"
                    original = json.dumps(
                        {
                            "mcpServers": {
                                "mcp-agent-ops": {
                                    "command": "/installed/server",
                                    "args": [],
                                    "env": {
                                        "MCP_AGENT_OPS_SKILL_ROOTS": "/stale/skills",
                                        "MCP_AGENT_OPS_REFERENCE_ROOTS": old_roots,
                                        "MCP_AGENT_OPS_REFERENCE_NAMES": "terminology.md",
                                        "MCP_AGENT_OPS_DETECTION_REGISTRY": "/stale/registry.yaml",
                                        "MCP_AGENT_OPS_WORKSPACE_ROOTS": "/stale/workspace",
                                    },
                                }
                            }
                        },
                        indent=2,
                    ) + "\n"
                config_path.parent.mkdir(parents=True)
                config_path.write_text(original, encoding="utf-8")

                with (
                    patch.object(installer.Path, "home", return_value=user_home),
                    patch.object(installer.Path, "cwd", return_value=invocation),
                    patch.object(installer.shutil, "which", return_value=None),
                    redirect_stdout(io.StringIO()),
                ):
                    exit_code = installer.main(
                        [
                            "--adapter",
                            adapter_name,
                            "--source",
                            str(source),
                            "--scope",
                            "user",
                        ]
                    )

                self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
                self.assertEqual(
                    original,
                    config_path.with_suffix(config_path.suffix + ".bak").read_text(
                        encoding="utf-8"
                    ),
                )
                active = config_path.read_text(encoding="utf-8")
                self.assertIn("MCP_AGENT_OPS_REFERENCE_ROOTS", active)
                self.assertNotIn("MCP_AGENT_OPS_REFERENCE_NAMES", active)
                self.assertNotIn("terminology.md", active)
                expected_roots = os.pathsep.join(
                    str((user_home / relative_path).resolve())
                    for relative_path in installer.MCP_USER_REFERENCE_RELATIVE_PATHS
                )
                expected_roots += os.pathsep + str(custom_reference.resolve())
                if adapter_name == "codex":
                    self.assertIn(
                        f'MCP_AGENT_OPS_REFERENCE_ROOTS = "{expected_roots}"',
                        active,
                    )
                else:
                    environment = json.loads(active)["mcpServers"][
                        installer.MCP_AGENT_OPS_SERVER_NAME
                    ]["env"]
                    self.assertEqual(
                        expected_roots,
                        environment["MCP_AGENT_OPS_REFERENCE_ROOTS"],
                    )

                with (
                    patch.object(installer.Path, "home", return_value=user_home),
                    patch.object(installer.Path, "cwd", return_value=invocation),
                    patch.object(installer.shutil, "which", return_value=None),
                    redirect_stdout(io.StringIO()),
                ):
                    cleanup_result = installer.main([
                        "--adapter", adapter_name, "--source", str(later_source), "--scope", "user",
                    ])
                self.assertEqual(installer.SUCCESS_EXIT_CODE, cleanup_result)
                cleaned = config_path.read_text(encoding="utf-8")
                if adapter_name == "codex":
                    _, environment = installer._codex_mcp_agent_ops_settings(cleaned)
                else:
                    _, environment = installer._junie_mcp_agent_ops_settings(cleaned)
                self.assertEqual(str(custom_reference.resolve()), environment["MCP_AGENT_OPS_REFERENCE_ROOTS"])

    def test_codex_deployment_updates_config_without_mcp_servers_and_saves_backup(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "project"
            source = root / "source"
            executable = root / "mcp-agent-ops"
            config_path = project / ".codex/config.toml"
            self.create_skill(source, "alpha")
            project.mkdir()
            executable.write_text("server", encoding="utf-8")
            config_path.parent.mkdir()
            original = 'model = "gpt-5"\n'
            config_path.write_text(original, encoding="utf-8")

            with patch.object(installer.Path, "cwd", return_value=project):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--mcp-agent-ops-executable",
                        str(executable),
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertEqual(
                original,
                config_path.with_suffix(".toml.bak").read_text(encoding="utf-8"),
            )
            active_config = config_path.read_text(encoding="utf-8")
            self.assertIn(original, active_config)
            self.assertIn("[mcp_servers.mcp-agent-ops]", active_config)

    def test_codex_deployment_keeps_existing_mcp_agent_ops_config_without_rediscovery(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "project"
            source = root / "source"
            config_path = project / ".codex/config.toml"
            self.create_skill(source, "alpha")
            project.mkdir()
            config_path.parent.mkdir()
            skills_destination = (project / ".agents/skills").resolve()
            detection_registry = (
                skills_destination / installer.MCP_DETECTION_REGISTRY_RELATIVE_PATH
            ).resolve()
            original = (
                '[mcp_servers.mcp-agent-ops]\n'
                'enabled = true\n'
                'required = false\n'
                'command = "/installed/server"\n'
                f'startup_timeout_sec = {installer.MCP_STARTUP_TIMEOUT_SECONDS}\n'
                f'tool_timeout_sec = {installer.MCP_TOOL_TIMEOUT_SECONDS}\n\n'
                '[mcp_servers.mcp-agent-ops.env]\n'
                f'MCP_AGENT_OPS_SKILL_ROOTS = "{skills_destination}"\n'
                f'MCP_AGENT_OPS_DETECTION_REGISTRY = "{detection_registry}"\n'
                f'MCP_AGENT_OPS_WORKSPACE_ROOTS = "{project.resolve()}"\n'
            )
            config_path.write_text(original, encoding="utf-8")

            with (
                patch.object(installer.Path, "cwd", return_value=project),
                patch.object(installer.shutil, "which", return_value=None),
                redirect_stdout(io.StringIO()),
            ):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertEqual(original, config_path.read_text(encoding="utf-8"))
            self.assertFalse(config_path.with_suffix(".toml.bak").exists())
            self.assertFalse(config_path.with_name("config.mcp-agent-ops.toml").exists())

    def test_codex_project_root_reconciles_target_only_stale_mcp_noninteractively(
        self,
    ) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            invocation = root / "invocation"
            project = root / "selected-project"
            source = root / "source"
            config_path = project / ".codex/config.toml"
            invocation.mkdir()
            project.mkdir()
            self.create_skill(source, "alpha")
            config_path.parent.mkdir()
            skills_destination = project / ".agents/skills"
            detection_registry = (
                skills_destination / installer.MCP_DETECTION_REGISTRY_RELATIVE_PATH
            ).resolve()
            original = (
                '[mcp_servers.mcp-agent-ops]\n'
                'enabled = false\n'
                'required = false\n'
                'command = "/installed/server"\n'
                f'startup_timeout_sec = {installer.MCP_STARTUP_TIMEOUT_SECONDS}\n'
                f'tool_timeout_sec = {installer.MCP_TOOL_TIMEOUT_SECONDS}\n\n'
                '[mcp_servers.mcp-agent-ops.env]\n'
                f'MCP_AGENT_OPS_SKILL_ROOTS = "{skills_destination.resolve()}"\n'
                f'MCP_AGENT_OPS_DETECTION_REGISTRY = "{detection_registry}"\n'
                f'MCP_AGENT_OPS_WORKSPACE_ROOTS = "{project.resolve()}"\n'
            )
            config_path.write_text(original, encoding="utf-8")

            output = io.StringIO()
            with (
                patch.object(installer.Path, "cwd", return_value=invocation),
                patch.object(installer.shutil, "which", return_value=None),
                patch.object(installer.sys.stdin, "isatty", return_value=False),
                redirect_stdout(output),
            ):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                    ]
                )

            active = config_path.read_text(encoding="utf-8")
            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertEqual(
                original,
                config_path.with_suffix(".toml.bak").read_text(encoding="utf-8"),
            )
            self.assertEqual(1, active.count("[mcp_servers.mcp-agent-ops]"))
            self.assertIn("enabled = true", active)
            self.assertIn('command = "/installed/server"', active)
            self.assertIn(
                f'MCP_AGENT_OPS_SKILL_ROOTS = "{skills_destination.resolve()}"',
                active,
            )
            self.assertIn(
                f'MCP_AGENT_OPS_DETECTION_REGISTRY = "{detection_registry}"',
                active,
            )
            self.assertIn(
                f'MCP_AGENT_OPS_WORKSPACE_ROOTS = "{project.resolve()}"',
                active,
            )
            self.assertFalse(config_path.with_name("config.mcp-agent-ops.toml").exists())
            self.assertEqual([], list(invocation.iterdir()))
            self.assertNotIn("MCP configuration skipped", output.getvalue())

    def test_codex_project_root_reconciles_stale_mcp_identity_through_candidate(
        self,
    ) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "selected-project"
            source = root / "source"
            config_path = project / ".codex/config.toml"
            self.create_skill(source, "alpha")
            project.mkdir()
            config_path.parent.mkdir()
            original = (
                '[mcp_servers.github]\ncommand = "github-mcp"\n\n'
                '[mcp_servers.mcp-agent-ops-helper]\ncommand = "helper-mcp"\n\n'
                '[mcp_servers.mcp-agent-ops]\ncommand = "/installed/server"\n\n'
                '[mcp_servers.mcp-agent-ops.env]\n'
                'MCP_AGENT_OPS_SKILL_ROOTS = "/stale/.agents/skills"\n'
                'MCP_AGENT_OPS_DETECTION_REGISTRY = "/stale/registry.yaml"\n'
                'MCP_AGENT_OPS_WORKSPACE_ROOTS = "/stale"\n'
            )
            config_path.write_text(original, encoding="utf-8")

            with (
                patch.object(installer.shutil, "which", return_value=None),
                patch.object(installer.sys.stdin, "isatty", return_value=True),
                patch("builtins.input", return_value="y"),
                redirect_stdout(io.StringIO()),
            ):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                    ]
                )

            skills_destination = project / ".agents/skills"
            detection_registry = (
                skills_destination / installer.MCP_DETECTION_REGISTRY_RELATIVE_PATH
            ).resolve()
            active = config_path.read_text(encoding="utf-8")
            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertEqual(
                original,
                config_path.with_suffix(".toml.bak").read_text(encoding="utf-8"),
            )
            self.assertIn('[mcp_servers.github]\ncommand = "github-mcp"', active)
            self.assertIn(
                '[mcp_servers.mcp-agent-ops-helper]\ncommand = "helper-mcp"',
                active,
            )
            self.assertEqual(1, active.count("[mcp_servers.mcp-agent-ops]"))
            self.assertIn('command = "/installed/server"', active)
            self.assertIn(
                f'MCP_AGENT_OPS_SKILL_ROOTS = "{skills_destination.resolve()}"',
                active,
            )
            self.assertIn(
                f'MCP_AGENT_OPS_DETECTION_REGISTRY = "{detection_registry}"',
                active,
            )
            self.assertIn(
                f'MCP_AGENT_OPS_WORKSPACE_ROOTS = "{project.resolve()}"',
                active,
            )
            self.assertFalse(config_path.with_name("config.mcp-agent-ops.toml").exists())

    def test_codex_deployment_preserves_other_servers_until_candidate_is_accepted(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "project"
            source = root / "source"
            executable = root / "mcp-agent-ops"
            config_path = project / ".codex/config.toml"
            self.create_skill(source, "alpha")
            project.mkdir()
            executable.write_text("server", encoding="utf-8")
            config_path.parent.mkdir(parents=True)
            original = '[mcp_servers.github]\ncommand = "github-mcp"\n'
            config_path.write_text(original, encoding="utf-8")

            output = io.StringIO()
            with (
                patch.object(installer.Path, "cwd", return_value=project),
                patch.object(installer.sys.stdin, "isatty", return_value=True),
                patch("builtins.input", return_value="n"),
                redirect_stdout(output),
            ):
                declined_exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--mcp-agent-ops-executable",
                        str(executable),
                    ]
                )

            candidate_path = project / ".codex/config.mcp-agent-ops.toml"
            self.assertEqual(installer.SUCCESS_EXIT_CODE, declined_exit_code)
            self.assertEqual(original, config_path.read_text(encoding="utf-8"))
            self.assertIn("[mcp_servers.github]", candidate_path.read_text(encoding="utf-8"))
            self.assertIn(
                "[mcp_servers.mcp-agent-ops]",
                candidate_path.read_text(encoding="utf-8"),
            )
            self.assertFalse(config_path.with_suffix(".toml.bak").exists())
            self.assertIn("kept active MCP config", output.getvalue())

            with (
                patch.object(installer.Path, "cwd", return_value=project),
                patch.object(installer.sys.stdin, "isatty", return_value=True),
                patch("builtins.input", return_value="y"),
                redirect_stdout(io.StringIO()),
            ):
                accepted_exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--mcp-agent-ops-executable",
                        str(executable),
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, accepted_exit_code)
            self.assertEqual(
                original,
                config_path.with_suffix(".toml.bak").read_text(encoding="utf-8"),
            )
            self.assertIn("[mcp_servers.github]", config_path.read_text(encoding="utf-8"))
            self.assertIn("[mcp_servers.mcp-agent-ops]", config_path.read_text(encoding="utf-8"))
            self.assertFalse(candidate_path.exists())

    def test_junie_project_deployment_adds_server_to_empty_mcp_catalog(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "project"
            source = root / "source"
            executable = root / "mcp-agent-ops"
            config_path = project / ".junie/mcp.json"
            self.create_skill(source, "alpha")
            project.mkdir()
            executable.write_text("server", encoding="utf-8")
            config_path.parent.mkdir(parents=True)
            config_path.write_text('{"mcpServers": {}}\n', encoding="utf-8")

            with patch.object(installer.Path, "cwd", return_value=project):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "junie",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--mcp-agent-ops-executable",
                        str(executable),
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            config = json.loads(config_path.read_text(encoding="utf-8"))
            self.assertEqual(
                str(executable.resolve()),
                config["mcpServers"]["mcp-agent-ops"]["command"],
            )
            self.assertEqual(
                str(project.resolve()),
                config["mcpServers"]["mcp-agent-ops"]["env"][
                    "MCP_AGENT_OPS_WORKSPACE_ROOTS"
                ],
            )
            self.assertEqual(
                '{"mcpServers": {}}\n',
                config_path.with_suffix(".json.bak").read_text(encoding="utf-8"),
            )

    def test_junie_project_root_reconciles_target_only_stale_mcp_noninteractively(
        self,
    ) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            invocation = root / "invocation"
            project = root / "selected-project"
            source = root / "source"
            config_path = project / ".junie/mcp.json"
            invocation.mkdir()
            project.mkdir()
            self.create_skill(source, "alpha")
            config_path.parent.mkdir()
            skills_destination = project / ".junie/skills"
            detection_registry = (
                skills_destination / installer.MCP_DETECTION_REGISTRY_RELATIVE_PATH
            ).resolve()
            original_configuration = {
                "mcpServers": {
                    "mcp-agent-ops": {
                        "command": "/installed/server",
                        "args": ["--stale-argument"],
                        "env": {
                            "MCP_AGENT_OPS_SKILL_ROOTS": str(skills_destination.resolve()),
                            "MCP_AGENT_OPS_DETECTION_REGISTRY": str(detection_registry),
                            "MCP_AGENT_OPS_WORKSPACE_ROOTS": str(project.resolve()),
                        },
                    }
                }
            }
            original = json.dumps(original_configuration, indent=2) + "\n"
            config_path.write_text(original, encoding="utf-8")

            with (
                patch.object(installer.Path, "cwd", return_value=invocation),
                patch.object(installer.shutil, "which", return_value=None),
                patch.object(installer.sys.stdin, "isatty", return_value=False),
                redirect_stdout(io.StringIO()),
            ):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "junie",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                    ]
                )

            active = json.loads(config_path.read_text(encoding="utf-8"))
            server = active["mcpServers"]["mcp-agent-ops"]
            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertEqual(
                original,
                config_path.with_suffix(".json.bak").read_text(encoding="utf-8"),
            )
            self.assertEqual({"mcp-agent-ops"}, set(active["mcpServers"]))
            self.assertEqual("/installed/server", server["command"])
            self.assertEqual([], server["args"])
            self.assertEqual(
                str(skills_destination.resolve()),
                server["env"]["MCP_AGENT_OPS_SKILL_ROOTS"],
            )
            self.assertEqual(
                str(detection_registry),
                server["env"]["MCP_AGENT_OPS_DETECTION_REGISTRY"],
            )
            self.assertEqual(
                str(project.resolve()),
                server["env"]["MCP_AGENT_OPS_WORKSPACE_ROOTS"],
            )
            self.assertFalse(config_path.with_name("mcp-agent-ops.json").exists())
            self.assertEqual([], list(invocation.iterdir()))

    def test_target_only_mcp_backup_conflict_fails_before_destination_mutation(self) -> None:
        installer = load_installer()

        for adapter_name in ("codex", "junie"):
            with self.subTest(adapter=adapter_name), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                invocation = root / "invocation"
                project = root / "selected-project"
                source = root / "source"
                invocation.mkdir()
                project.mkdir()
                self.create_skill(source, "alpha")
                if adapter_name == "codex":
                    config_path = project / ".codex/config.toml"
                    original = (
                        '[mcp_servers.mcp-agent-ops]\ncommand = "/installed/server"\n\n'
                        '[mcp_servers.mcp-agent-ops.env]\n'
                        'MCP_AGENT_OPS_SKILL_ROOTS = "/stale/.agents/skills"\n'
                        'MCP_AGENT_OPS_DETECTION_REGISTRY = "/stale/registry.yaml"\n'
                        'MCP_AGENT_OPS_WORKSPACE_ROOTS = "/stale"\n'
                    )
                    skills_destination = project / ".agents/skills"
                else:
                    config_path = project / ".junie/mcp.json"
                    original = json.dumps(
                        {
                            "mcpServers": {
                                "mcp-agent-ops": {
                                    "command": "/installed/server",
                                    "args": [],
                                    "env": {
                                        "MCP_AGENT_OPS_SKILL_ROOTS": "/stale/.junie/skills",
                                        "MCP_AGENT_OPS_DETECTION_REGISTRY": "/stale/registry.yaml",
                                        "MCP_AGENT_OPS_WORKSPACE_ROOTS": "/stale",
                                    },
                                }
                            }
                        },
                        indent=2,
                    ) + "\n"
                    skills_destination = project / ".junie/skills"
                config_path.parent.mkdir()
                config_path.write_text(original, encoding="utf-8")
                backup_path = config_path.with_suffix(config_path.suffix + ".bak")
                backup_path.mkdir()

                with (
                    patch.object(installer.Path, "cwd", return_value=invocation),
                    patch.object(installer.shutil, "which", return_value=None),
                    patch.object(installer.sys.stdin, "isatty", return_value=False),
                    redirect_stdout(io.StringIO()),
                    redirect_stderr(io.StringIO()),
                ):
                    exit_code = installer.main(
                        [
                            "--adapter",
                            adapter_name,
                            "--source",
                            str(source),
                            "--scope",
                            "project",
                            "--project-root",
                            str(project),
                        ]
                    )

                self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
                self.assertEqual(original, config_path.read_text(encoding="utf-8"))
                self.assertTrue(backup_path.is_dir())
                self.assertFalse(skills_destination.exists())
                self.assertFalse(
                    config_path.with_name(
                        installer.MCP_CONFIG_CANDIDATE_FILE_NAMES[adapter_name]
                    ).exists()
                )
                self.assertEqual([], list(invocation.iterdir()))

    def test_target_only_mcp_write_failure_rolls_back_destination_and_config(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            invocation = root / "invocation"
            project = root / "selected-project"
            source = root / "source"
            config_path = project / ".codex/config.toml"
            invocation.mkdir()
            project.mkdir()
            self.create_skill(source, "alpha")
            config_path.parent.mkdir()
            original = (
                '[mcp_servers.mcp-agent-ops]\ncommand = "/installed/server"\n\n'
                '[mcp_servers.mcp-agent-ops.env]\n'
                'MCP_AGENT_OPS_SKILL_ROOTS = "/stale/.agents/skills"\n'
                'MCP_AGENT_OPS_DETECTION_REGISTRY = "/stale/registry.yaml"\n'
                'MCP_AGENT_OPS_WORKSPACE_ROOTS = "/stale"\n'
            )
            config_path.write_text(original, encoding="utf-8")
            original_atomic_write = installer._atomic_write_text

            def fail_active_write(path: Path, content: str) -> None:
                if path == config_path.resolve():
                    raise OSError("injected MCP active write failure")
                original_atomic_write(path, content)

            with (
                patch.object(installer.Path, "cwd", return_value=invocation),
                patch.object(installer.shutil, "which", return_value=None),
                patch.object(installer.sys.stdin, "isatty", return_value=False),
                patch.object(
                    installer,
                    "_atomic_write_text",
                    side_effect=fail_active_write,
                ),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(original, config_path.read_text(encoding="utf-8"))
            self.assertFalse(config_path.with_suffix(".toml.bak").exists())
            self.assertFalse((project / ".agents/skills").exists())
            self.assertFalse(config_path.with_name("config.mcp-agent-ops.toml").exists())
            self.assertEqual([], list(invocation.iterdir()))

    def test_junie_project_root_reconciles_stale_mcp_identity_through_candidate(
        self,
    ) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "selected-project"
            source = root / "source"
            config_path = project / ".junie/mcp.json"
            self.create_skill(source, "alpha")
            project.mkdir()
            config_path.parent.mkdir()
            original_configuration = {
                "mcpServers": {
                    "github": {"command": "github-mcp"},
                    "mcp-agent-ops": {
                        "command": "/installed/server",
                        "args": [],
                        "env": {
                            "MCP_AGENT_OPS_SKILL_ROOTS": "/stale/.junie/skills",
                            "MCP_AGENT_OPS_DETECTION_REGISTRY": "/stale/registry.yaml",
                            "MCP_AGENT_OPS_WORKSPACE_ROOTS": "/stale",
                        },
                    },
                }
            }
            original = json.dumps(original_configuration, indent=2) + "\n"
            config_path.write_text(original, encoding="utf-8")

            with (
                patch.object(installer.shutil, "which", return_value=None),
                patch.object(installer.sys.stdin, "isatty", return_value=True),
                patch("builtins.input", return_value="y"),
                redirect_stdout(io.StringIO()),
            ):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "junie",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                    ]
                )

            skills_destination = project / ".junie/skills"
            detection_registry = (
                skills_destination / installer.MCP_DETECTION_REGISTRY_RELATIVE_PATH
            ).resolve()
            active = json.loads(config_path.read_text(encoding="utf-8"))
            server = active["mcpServers"]["mcp-agent-ops"]
            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertEqual(
                original,
                config_path.with_suffix(".json.bak").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                {"command": "github-mcp"},
                active["mcpServers"]["github"],
            )
            self.assertEqual("/installed/server", server["command"])
            self.assertEqual(
                str(skills_destination.resolve()),
                server["env"]["MCP_AGENT_OPS_SKILL_ROOTS"],
            )
            self.assertEqual(
                str(detection_registry),
                server["env"]["MCP_AGENT_OPS_DETECTION_REGISTRY"],
            )
            self.assertEqual(
                str(project.resolve()),
                server["env"]["MCP_AGENT_OPS_WORKSPACE_ROOTS"],
            )
            self.assertFalse(config_path.with_name("mcp-agent-ops.json").exists())

    def test_project_root_replace_configures_final_in_project_detection_registry(
        self,
    ) -> None:
        installer = load_installer()

        for adapter_name in ("codex", "junie"):
            with self.subTest(adapter=adapter_name), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                project = root / "selected-project"
                source = root / "source"
                outside_skill = root / "outside-detection-skill"
                executable = root / "mcp-agent-ops"
                project.mkdir()
                self.create_detection_skill(source)
                self.create_detection_skill(root / "outside-source")
                (root / "outside-source/detect-technology-skills").rename(outside_skill)
                executable.write_text("server", encoding="utf-8")
                skills_destination, _ = installer.default_destinations(
                    installer.ADAPTERS[adapter_name],
                    "project",
                    project_root=project,
                )
                skills_destination.mkdir(parents=True)
                installed_skill = skills_destination / "detect-technology-skills"
                installed_skill.symlink_to(outside_skill, target_is_directory=True)

                exit_code = installer.main(
                    [
                        "--adapter",
                        adapter_name,
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                        "--mcp-agent-ops-executable",
                        str(executable),
                        "--replace",
                    ]
                )

                registry = (
                    skills_destination / installer.MCP_DETECTION_REGISTRY_RELATIVE_PATH
                )
                config_path = project / installer.MCP_CONFIG_FILE_NAMES[adapter_name]
                self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
                self.assertFalse(installed_skill.is_symlink())
                self.assertTrue(registry.is_file())
                self.assertIn(project.resolve(), registry.resolve().parents)
                if adapter_name == "codex":
                    config = config_path.read_text(encoding="utf-8")
                    self.assertIn(
                        f'MCP_AGENT_OPS_DETECTION_REGISTRY = "{registry.resolve()}"',
                        config,
                    )
                else:
                    config = json.loads(config_path.read_text(encoding="utf-8"))
                    self.assertEqual(
                        str(registry.resolve()),
                        config["mcpServers"]["mcp-agent-ops"]["env"][
                            "MCP_AGENT_OPS_DETECTION_REGISTRY"
                        ],
                    )

    def test_project_root_external_detection_registry_requires_replace_before_mutation(
        self,
    ) -> None:
        installer = load_installer()

        for dry_run in (False, True):
            with self.subTest(dry_run=dry_run), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                project = root / "selected-project"
                source = root / "source"
                outside_skill = root / "outside-detection-skill"
                executable = root / "mcp-agent-ops"
                project.mkdir()
                self.create_detection_skill(source)
                self.create_detection_skill(root / "outside-source")
                (root / "outside-source/detect-technology-skills").rename(outside_skill)
                executable.write_text("server", encoding="utf-8")
                skills_destination = project / ".agents/skills"
                skills_destination.mkdir(parents=True)
                installed_skill = skills_destination / "detect-technology-skills"
                installed_skill.symlink_to(outside_skill, target_is_directory=True)
                arguments = [
                    "--adapter",
                    "codex",
                    "--source",
                    str(source),
                    "--scope",
                    "project",
                    "--project-root",
                    str(project),
                    "--mcp-agent-ops-executable",
                    str(executable),
                ]
                if dry_run:
                    arguments.append("--dry-run")

                error_output = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                    exit_code = installer.main(arguments)

                self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
                self.assertIn(
                    "external MCP detection registry requires --replace",
                    error_output.getvalue(),
                )
                self.assertTrue(installed_skill.is_symlink())
                self.assertFalse(
                    (skills_destination / installer.INSTALL_MANIFEST_FILE_NAME).exists()
                )
                self.assertFalse((project / ".codex/config.toml").exists())

    def test_explicit_destinations_override_scope_defaults_in_main(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            home = root / "home"
            source = root / "source"
            agents_source = root / "agents-source"
            skills_destination = root / "custom-skills"
            agents_destination = root / "custom-agents"
            self.create_skill(source, "alpha")
            agents_source.mkdir()
            (agents_source / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            self.write_agent_generation_manifest(agents_source, "codex")

            with patch.object(installer.Path, "home", return_value=home):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "user",
                        "--configure-mcp",
                        "false",
                        "--dest",
                        str(skills_destination),
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(agents_destination),
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertTrue((skills_destination / "alpha/SKILL.md").is_file())
            self.assertTrue((agents_destination / "reviewer.toml").is_file())
            self.assertFalse((home / ".agents/skills").exists())
            self.assertFalse((home / ".codex/agents").exists())

    def test_explicit_project_root_routes_adapter_defaults_without_mutating_dry_run(
        self,
    ) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            invocation = root / "invocation"
            project = root / "selected-project"
            source = root / "source"
            invocation.mkdir()
            project.mkdir()
            self.create_skill(source, "alpha")
            expected = {
                "generic": (Path(".agents/skills"), None),
                "codex": (Path(".agents/skills"), Path(".codex/agents")),
                "claude": (Path(".claude/skills"), Path(".claude/agents")),
                "gemini": (Path(".gemini/skills"), Path(".gemini/agents")),
                "junie": (Path(".junie/skills"), Path(".junie/agents")),
            }

            for adapter_name, (skills_path, agents_path) in expected.items():
                with self.subTest(adapter=adapter_name):
                    arguments = [
                        "--adapter",
                        adapter_name,
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                        "--configure-mcp",
                        "false",
                        "--dry-run",
                    ]
                    if agents_path is not None:
                        agents_source = root / f"{adapter_name}-agents-source"
                        agents_source.mkdir()
                        extension = installer.AGENT_FILE_EXTENSIONS[adapter_name]
                        (agents_source / f"reviewer{extension}").write_text(
                            AGENT_FILE_CONTENT,
                            encoding="utf-8",
                        )
                        self.write_agent_generation_manifest(
                            agents_source,
                            adapter_name,
                        )
                        arguments.extend(
                            [
                                "--install-agents",
                                "--agents-source",
                                str(agents_source),
                            ]
                        )

                    output = io.StringIO()
                    with (
                        patch.object(installer.Path, "cwd", return_value=invocation),
                        redirect_stdout(output),
                    ):
                        exit_code = installer.main(arguments)

                    self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
                    self.assertIn(
                        f"destination {(project / skills_path).resolve()}",
                        output.getvalue(),
                    )
                    if agents_path is not None:
                        self.assertIn(
                            f"agents destination {(project / agents_path).resolve()}",
                            output.getvalue(),
                        )

            self.assertEqual([], list(project.iterdir()))
            self.assertEqual([], list(invocation.iterdir()))

    def test_project_root_help_and_readme_document_public_contract(self) -> None:
        installer = load_installer()

        help_output = io.StringIO()
        with self.assertRaises(SystemExit) as raised, redirect_stdout(help_output):
            installer.parse_args(["--help"])

        self.assertEqual(0, raised.exception.code)
        self.assertIn("--project-root PROJECT_ROOT", help_output.getvalue())
        self.assertIn("Existing project directory used by --scope project", help_output.getvalue())
        self.assertIn("Overrides the scoped default", help_output.getvalue())
        self.assertNotIn("deployments without --scope", help_output.getvalue())
        self.assertIn("one or more values replace the scoped project", help_output.getvalue())
        readme = README_PATH.read_text(encoding="utf-8")
        self.assertIn("--project-root /absolute/path/to/another-project", readme)
        self.assertIn(
            "Relative project roots are resolved from the invocation directory.",
            readme,
        )
        self.assertIn(
            "explicit --mcp-workspace-root values replace that default workspace-root set",
            readme,
        )

    def test_absolute_project_root_installs_codex_bundle_and_mcp_configuration(
        self,
    ) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            invocation = root / "invocation"
            project = root / "selected-project"
            source = root / "source"
            agents_source = root / "agents-source"
            executable = root / "mcp-agent-ops"
            invocation.mkdir()
            project.mkdir()
            self.create_skill(source, "alpha")
            agents_source.mkdir()
            (agents_source / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            self.write_agent_generation_manifest(agents_source, "codex")
            executable.write_text("server", encoding="utf-8")

            with patch.object(installer.Path, "cwd", return_value=invocation):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--mcp-agent-ops-executable",
                        str(executable),
                    ]
                )

            skills_destination = project / ".agents/skills"
            agents_destination = project / ".codex/agents"
            config_path = project / ".codex/config.toml"
            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertTrue((skills_destination / "alpha/SKILL.md").is_file())
            self.assertTrue((agents_destination / "reviewer.toml").is_file())
            skill_manifest = json.loads(
                (skills_destination / installer.INSTALL_MANIFEST_FILE_NAME).read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(str(source.resolve()), skill_manifest["source"])
            config = config_path.read_text(encoding="utf-8")
            detection_registry = (
                skills_destination / installer.MCP_DETECTION_REGISTRY_RELATIVE_PATH
            ).resolve()
            self.assertIn(
                f'MCP_AGENT_OPS_SKILL_ROOTS = "{skills_destination.resolve()}"',
                config,
            )
            self.assertIn(
                "MCP_AGENT_OPS_DETECTION_REGISTRY = "
                f'"{detection_registry}"',
                config,
            )
            self.assertIn(
                f'MCP_AGENT_OPS_WORKSPACE_ROOTS = "{project.resolve()}"',
                config,
            )
            self.assertEqual([], list(invocation.iterdir()))

    def test_relative_project_root_installs_junie_bundle_and_mcp_configuration(
        self,
    ) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            invocation = root / "invocation"
            project = invocation / "selected-project"
            source = root / "source"
            agents_source = root / "agents-source"
            executable = root / "mcp-agent-ops"
            invocation.mkdir()
            project.mkdir()
            self.create_skill(source, "alpha")
            agents_source.mkdir()
            (agents_source / "reviewer.md").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            self.write_agent_generation_manifest(agents_source, "junie")
            executable.write_text("server", encoding="utf-8")

            with patch.object(installer.Path, "cwd", return_value=invocation):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "junie",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        "selected-project",
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--mcp-agent-ops-executable",
                        str(executable),
                    ]
                )

            skills_destination = project / ".junie/skills"
            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertTrue((skills_destination / "alpha/SKILL.md").is_file())
            self.assertTrue((project / ".junie/agents/reviewer.md").is_file())
            config = json.loads(
                (project / ".junie/mcp.json").read_text(encoding="utf-8")
            )["mcpServers"]["mcp-agent-ops"]["env"]
            self.assertEqual(
                str(skills_destination.resolve()),
                config["MCP_AGENT_OPS_SKILL_ROOTS"],
            )
            self.assertEqual(
                str(
                    (
                        skills_destination
                        / installer.MCP_DETECTION_REGISTRY_RELATIVE_PATH
                    ).resolve()
                ),
                config["MCP_AGENT_OPS_DETECTION_REGISTRY"],
            )
            self.assertEqual(
                str(project.resolve()),
                config["MCP_AGENT_OPS_WORKSPACE_ROOTS"],
            )

    def test_project_root_rejects_non_project_scope_before_mutation(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "selected-project"
            source = root / "source"
            user_home = root / "user-home"
            explicit_destination = root / "explicit-destination"
            project.mkdir()
            self.create_skill(source, "alpha")
            cases = (
                [
                    "--source",
                    str(source),
                    "--scope",
                    "user",
                    "--project-root",
                    str(project),
                    "--configure-mcp",
                    "false",
                ],
                [
                    "--source",
                    str(source),
                    "--dest",
                    str(explicit_destination),
                    "--project-root",
                    str(project),
                    "--configure-mcp",
                    "false",
                ],
            )

            for arguments in cases:
                with self.subTest(arguments=arguments):
                    error_output = io.StringIO()
                    with (
                        patch.object(installer.Path, "home", return_value=user_home),
                        redirect_stdout(io.StringIO()),
                        redirect_stderr(error_output),
                    ):
                        exit_code = installer.main(arguments)

                    self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
                    self.assertIn(
                        "--project-root requires --scope project",
                        error_output.getvalue(),
                    )

            self.assertEqual([], list(project.iterdir()))
            self.assertFalse(user_home.exists())
            self.assertFalse(explicit_destination.exists())

    def test_project_root_must_exist_and_be_a_directory_before_mutation(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            missing_project = root / "missing-project"
            file_project = root / "project-file"
            self.create_skill(source, "alpha")
            file_project.write_text("not a directory", encoding="utf-8")

            for project_root, expected_message in (
                (missing_project, "project root does not exist"),
                (file_project, "project root must be a directory"),
            ):
                with self.subTest(project_root=project_root):
                    error_output = io.StringIO()
                    with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                        exit_code = installer.main(
                            [
                                "--source",
                                str(source),
                                "--scope",
                                "project",
                                "--project-root",
                                str(project_root),
                                "--configure-mcp",
                                "false",
                            ]
                        )

                    self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
                    self.assertIn(expected_message, error_output.getvalue())

            self.assertFalse(missing_project.exists())
            self.assertEqual(
                "not a directory",
                file_project.read_text(encoding="utf-8"),
            )

    def test_project_default_destinations_reject_symlink_escape_before_manifest_read(
        self,
    ) -> None:
        installer = load_installer()

        cases = (
            ("skill", "generic", ".agents", False),
            ("agent", "codex", ".codex", True),
        )
        for destination_kind, adapter_name, linked_parent, install_agents in cases:
            with (
                self.subTest(destination_kind=destination_kind),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                root = Path(temp_dir)
                project = root / "selected-project"
                outside = root / "outside"
                source = root / "source"
                project.mkdir()
                outside.mkdir()
                self.create_skill(source, "alpha")
                (project / linked_parent).symlink_to(outside, target_is_directory=True)
                arguments = [
                    "--adapter",
                    adapter_name,
                    "--source",
                    str(source),
                    "--scope",
                    "project",
                    "--project-root",
                    str(project),
                    "--configure-mcp",
                    "false",
                ]
                if install_agents:
                    agents_source = root / "agents-source"
                    agents_source.mkdir()
                    (agents_source / "reviewer.toml").write_text(
                        AGENT_FILE_CONTENT,
                        encoding="utf-8",
                    )
                    arguments.extend(
                        [
                            "--install-agents",
                            "--agents-source",
                            str(agents_source),
                        ]
                    )

                error_output = io.StringIO()
                with (
                    patch.object(
                        installer,
                        "load_install_manifest",
                        side_effect=AssertionError("manifest read before containment check"),
                    ),
                    redirect_stdout(io.StringIO()),
                    redirect_stderr(error_output),
                ):
                    exit_code = installer.main(arguments)

                self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
                self.assertIn(
                    f"project-scoped default {destination_kind} destination escapes project root",
                    error_output.getvalue(),
                )
                self.assertEqual([], list(outside.iterdir()))

    def test_project_default_mcp_config_rejects_symlink_escape_before_read(self) -> None:
        installer = load_installer()

        for adapter_name, config_relative_path in installer.MCP_CONFIG_FILE_NAMES.items():
            with self.subTest(adapter=adapter_name), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                project = root / "selected-project"
                outside_config = root / f"outside-{adapter_name}-config"
                source = root / "source"
                project.mkdir()
                self.create_skill(source, "alpha")
                config_path = project / config_relative_path
                config_path.parent.mkdir()
                outside_config.write_text("invalid managed config", encoding="utf-8")
                config_path.symlink_to(outside_config)

                error_output = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                    exit_code = installer.main(
                        [
                            "--adapter",
                            adapter_name,
                            "--source",
                            str(source),
                            "--scope",
                            "project",
                            "--project-root",
                            str(project),
                        ]
                    )

                self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
                self.assertIn(
                    "project-scoped default MCP config path escapes project root",
                    error_output.getvalue(),
                )
                skills_destination, _ = installer.default_destinations(
                    installer.ADAPTERS[adapter_name],
                    "project",
                    project_root=project,
                )
                self.assertFalse(
                    (skills_destination / installer.INSTALL_MANIFEST_FILE_NAME).exists()
                )
                self.assertEqual(
                    "invalid managed config",
                    outside_config.read_text(encoding="utf-8"),
                )

    def test_project_root_preserves_explicit_destination_precedence(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "selected-project"
            source = root / "source"
            agents_source = root / "agents-source"
            skills_destination = root / "custom-skills"
            agents_destination = root / "custom-agents"
            config_path = root / "custom-config" / "config.toml"
            executable = root / "mcp-agent-ops"
            workspace_root = root / "explicit-workspace"
            user_home = Path.home()
            project.mkdir()
            workspace_root.mkdir()
            self.create_skill(source, "alpha")
            self.create_skill(source, "terminology-standard")
            agents_source.mkdir()
            (agents_source / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            self.write_agent_generation_manifest(agents_source, "codex")
            executable.write_text("server", encoding="utf-8")

            exit_code = installer.main(
                [
                    "--adapter",
                    "codex",
                    "--source",
                    str(source),
                    "--scope",
                    "project",
                    "--project-root",
                    str(project),
                    "--dest",
                    str(skills_destination),
                    "--install-agents",
                    "--agents-source",
                    str(agents_source),
                    "--agents-dest",
                    str(agents_destination),
                    "--mcp-config",
                    str(config_path),
                    "--mcp-agent-ops-executable",
                    str(executable),
                    "--mcp-workspace-root",
                    str(workspace_root),
                ]
            )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertTrue((skills_destination / "alpha/SKILL.md").is_file())
            self.assertTrue((agents_destination / "reviewer.toml").is_file())
            config = config_path.read_text(encoding="utf-8")
            self.assertIn(
                f'MCP_AGENT_OPS_SKILL_ROOTS = "{skills_destination.resolve()}"',
                config,
            )
            self.assertIn(
                f'MCP_AGENT_OPS_WORKSPACE_ROOTS = "{workspace_root.resolve()}"',
                config,
            )
            expected_reference_roots = os.pathsep.join(
                (
                    *(
                        str((user_home / relative_path).resolve())
                        for relative_path in installer.MCP_USER_REFERENCE_RELATIVE_PATHS
                    ),
                )
            )
            self.assertIn(
                f'MCP_AGENT_OPS_REFERENCE_ROOTS = "{expected_reference_roots}"',
                config,
            )
            self.assertFalse((project / ".agents").exists())
            self.assertFalse((project / ".codex").exists())

    def test_destination_or_scope_is_required(self) -> None:
        installer = load_installer()

        error_output = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
            exit_code = installer.main(["--adapter", "codex"])

        self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
        self.assertIn("provide --dest or --scope", error_output.getvalue())

    def test_cleanup_defaults_true_and_accepts_explicit_false(self) -> None:
        installer = load_installer()

        self.assertTrue(installer.parse_args(["--dest", "target"]).cleanup)
        self.assertFalse(
            installer.parse_args(["--dest", "target", "--cleanup", "false"]).cleanup
        )
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            installer.parse_args(["--dest", "target", "--cleanup", "sometimes"])

    def test_explicit_destination_is_used(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "custom-dest"
            self.create_skill(source, "alpha")

            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(
                    ["--adapter", "claude", "--source", str(source), "--dest", str(destination)]
                )

            self.assertEqual(exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertTrue((destination / "alpha" / "SKILL.md").is_file())

    def test_codex_install_merges_only_its_harness_specific_skills(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            adapter_source = root / "codex-skills"
            destination = root / "dest"
            self.create_skill(source, "alpha")
            self.create_skill(
                adapter_source,
                "codex-harness-directives",
                "---\nname: codex-harness-directives\ndescription: Codex directives.\n---\n",
            )

            exit_code = installer.main(
                [
                    "--adapter",
                    "codex",
                    "--source",
                    str(source),
                    "--adapter-skills-source",
                    str(adapter_source),
                    "--dest",
                    str(destination),
                ]
            )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertEqual(
                ["alpha", "codex-harness-directives"],
                self.read_manifest_skill_names(destination),
            )
            self.assertTrue((destination / "codex-harness-directives" / "SKILL.md").is_file())

    def test_default_codex_install_discovers_repository_adapter_skill(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "dest"
            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(
                    ["--adapter", "codex", "--dest", str(destination), "--dry-run"]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertIn("would install codex-harness-directives", output.getvalue())
            self.assertFalse(destination.exists())

    def test_non_codex_default_installs_exclude_codex_harness_skill(self) -> None:
        installer = load_installer()

        for adapter_name in ("claude", "gemini", "junie"):
            with self.subTest(adapter=adapter_name), tempfile.TemporaryDirectory() as temp_dir:
                destination = Path(temp_dir) / "dest"
                output = io.StringIO()
                with redirect_stdout(output):
                    exit_code = installer.main(
                        ["--adapter", adapter_name, "--dest", str(destination), "--dry-run"]
                    )

                self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
                self.assertNotIn("codex-harness-directives", output.getvalue())
                self.assertFalse(destination.exists())

    def test_duplicate_generic_and_adapter_skill_names_fail_closed(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            adapter_source = root / "adapter-source"
            destination = root / "dest"
            self.create_skill(source, "alpha")
            self.create_skill(adapter_source, "alpha")
            errors = io.StringIO()
            with redirect_stderr(errors):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--adapter-skills-source",
                        str(adapter_source),
                        "--dest",
                        str(destination),
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertIn("duplicate names: alpha", errors.getvalue())
            self.assertFalse(destination.exists())

    def test_replace_existing_symlink_skill(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            symlink_target = root / "symlink-target"
            self.create_skill(source, "alpha", UPDATED_SKILL_FILE_CONTENT)
            self.create_skill(symlink_target, "alpha", SYMLINK_TARGET_SKILL_FILE_CONTENT)
            destination.mkdir()
            (destination / "alpha").symlink_to(symlink_target / "alpha", target_is_directory=True)

            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(["--source", str(source), "--dest", str(destination), "--replace"])

            self.assertEqual(exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertFalse((destination / "alpha").is_symlink())
            self.assertEqual(
                UPDATED_SKILL_FILE_CONTENT,
                (destination / "alpha" / "SKILL.md").read_text(encoding="utf-8"),
            )

    def test_replace_dangling_skill_symlink_after_cleanup(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, "alpha")
            self.create_skill(destination, "obsolete", SECOND_SKILL_FILE_CONTENT)
            (destination / "alpha").symlink_to(
                root / "missing-alpha",
                target_is_directory=True,
            )
            self.create_manifest(destination, ["alpha", "obsolete"])

            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                exit_code = installer.main(
                    ["--source", str(source), "--dest", str(destination), "--replace"]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertFalse((destination / "alpha").is_symlink())
            self.assertTrue((destination / "alpha/SKILL.md").is_file())
            self.assertFalse((destination / "obsolete").exists())

    def test_install_keeps_openai_metadata_with_source_skill(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            alpha = self.create_skill(source, "alpha")
            metadata = alpha / "agents" / "openai.yaml"
            metadata.parent.mkdir()
            metadata.write_text(SOURCE_OPENAI_METADATA, encoding="utf-8")

            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(["--source", str(source), "--dest", str(destination)])

            self.assertEqual(exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertEqual(
                SOURCE_OPENAI_METADATA,
                (destination / "alpha" / "agents" / "openai.yaml").read_text(encoding="utf-8"),
            )

    def test_codex_install_keeps_openai_metadata_with_source_skill(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            alpha = self.create_skill(source, "alpha")
            source_metadata = alpha / "agents" / "openai.yaml"
            source_metadata.parent.mkdir()
            source_metadata.write_text(SOURCE_OPENAI_METADATA, encoding="utf-8")
            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(["--adapter", "codex", "--source", str(source), "--dest", str(destination)])

            self.assertEqual(exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertEqual(
                SOURCE_OPENAI_METADATA,
                (destination / "alpha" / "agents" / "openai.yaml").read_text(encoding="utf-8"),
            )

    def test_dry_run_reports_adapter_and_destination(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, "alpha")

            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(
                    ["--adapter", "junie", "--source", str(source), "--dest", str(destination), "--dry-run"]
                )

            self.assertEqual(exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertIn(f"adapter junie", output.getvalue())
            self.assertIn(f"destination {destination}", output.getvalue())
            self.assertIn("would install alpha", output.getvalue())
            self.assertFalse(destination.exists())

    def test_agent_install_blocks_when_generation_manifest_is_missing(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "selected-project"
            source = root / "source"
            agents_source = root / "agents-source"
            destination = project / ".agents/skills"
            agents_destination = project / ".codex/agents"
            project.mkdir()
            self.create_skill(source, "alpha")
            agents_source.mkdir()
            (agents_source / "reviewer.toml").write_text(AGENT_FILE_CONTENT, encoding="utf-8")

            error = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                        "--configure-mcp",
                        "false",
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(
                "agent generation metadata is missing for codex; run python3 scripts/build-skill-docs.py and reinstall from generated/adapters/codex/agents\n",
                error.getvalue(),
            )
            self.assertFalse(destination.exists())
            self.assertFalse(agents_destination.exists())

    def test_generated_by_reference_codex_plan_requires_complete_skill_sources(self) -> None:
        """Reject native agents when custom skill sources omit fixed references."""

        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            agents_source = self.write_actual_codex_agent_generation_plan(root)
            adapter_skills_source = REPOSITORY_ROOT / "adapters" / "codex" / "skills"
            incomplete_skills_destination = root / "incomplete-skills-destination"
            incomplete_agents_destination = root / "incomplete-agents-destination"

            error = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error):
                incomplete_exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(adapter_skills_source),
                        "--dest",
                        str(incomplete_skills_destination),
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(incomplete_agents_destination),
                        "--dry-run",
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, incomplete_exit_code)
            self.assertIn(
                "by-reference agent installation requires referenced fixed skills "
                "absent from planned skill sources:",
                error.getvalue(),
            )
            self.assertIn("careful-coding", error.getvalue())
            self.assertFalse(incomplete_skills_destination.exists())
            self.assertFalse(incomplete_agents_destination.exists())

            complete_output = io.StringIO()
            with redirect_stdout(complete_output), redirect_stderr(io.StringIO()):
                complete_exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(REPOSITORY_ROOT / "skills"),
                        "--adapter-skills-source",
                        str(adapter_skills_source),
                        "--dest",
                        str(root / "complete-skills-destination"),
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(root / "complete-agents-destination"),
                        "--dry-run",
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, complete_exit_code)
            self.assertIn("would install agent dev-coder", complete_output.getvalue())

    def test_inline_agent_plan_does_not_require_fixed_skill_sources(self) -> None:
        """Keep inline delivery independent from the selected skill catalog."""

        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-destination"
            agents_source = root / "agents-source"
            agents_destination = root / "agents-destination"
            self.create_skill(source, "alpha")
            agents_source.mkdir()
            (agents_source / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            self.write_agent_generation_manifest(
                agents_source,
                "codex",
                delivery="inline",
                referenced_fixed_skills=("unavailable-fixed-skill",),
            )

            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(agents_destination),
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertTrue((agents_destination / "reviewer.toml").is_file())

    def test_agent_install_does_not_relabel_skipped_destination_bytes(self) -> None:
        """Reject a destination byte mismatch before ownership metadata is written."""

        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "skills"
            destination = root / "skills-destination"
            agents_source = root / "generated" / "adapters" / "codex" / "agents"
            agents_destination = root / "agents-destination"
            self.create_skill(source, "alpha")
            agents_source.mkdir(parents=True)
            source_agent = agents_source / "reviewer.toml"
            source_agent.write_text(AGENT_FILE_CONTENT, encoding="utf-8")
            self.write_agent_generation_manifest(
                agents_source,
                "codex",
                delivery="by-reference",
            )
            agents_destination.mkdir()
            destination_agent = agents_destination / "reviewer.toml"
            inline_bytes = AGENT_FILE_CONTENT.replace("Review.", "Review with inlined core skills.")
            destination_agent.write_text(inline_bytes, encoding="utf-8")

            error = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error):
                exit_code = installer.main([
                    "--adapter",
                    "codex",
                    "--source",
                    str(source),
                    "--dest",
                    str(destination),
                    "--install-agents",
                    "--agents-source",
                    str(agents_source),
                    "--agents-dest",
                    str(agents_destination),
                ])

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(inline_bytes, destination_agent.read_text(encoding="utf-8"))
            self.assertFalse((agents_destination / installer.INSTALL_MANIFEST_FILE_NAME).exists())
            self.assertFalse(destination.exists())
            self.assertEqual(
                "destination agent reviewer.toml disagrees with selected by-reference generation inventory; "
                "rerun with --replace, or regenerate with python3 scripts/build-skill-docs.py and reinstall "
                "with --replace from generated/adapters/codex/agents\n",
                error.getvalue(),
            )

    def test_agent_generation_metadata_failures_use_exact_remediation(self) -> None:
        """Block unsupported, inconsistent, and byte-mismatched generated agents."""

        installer = load_installer()
        remediation = (
            "run python3 scripts/build-skill-docs.py and reinstall from "
            "generated/adapters/codex/agents"
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "generated" / "adapters" / "codex" / "agents"
            source.mkdir(parents=True)
            (source / "reviewer.toml").write_text(AGENT_FILE_CONTENT, encoding="utf-8")

            manifest_path = self.write_agent_generation_manifest(
                source,
                "codex",
                delivery="unsupported",
                inline=False,
            )
            cases = (
                (
                    "unsupported",
                    "agent generation metadata has unsupported core skill delivery for codex; "
                    + remediation,
                ),
                (
                    "inconsistent",
                    "agent generation metadata has inconsistent core skill delivery for codex; "
                    + remediation,
                ),
                (
                    "digest",
                    "installed agent bytes disagree with generation metadata for reviewer.toml; "
                    + remediation,
                ),
            )
            for case, expected in cases:
                with self.subTest(case=case):
                    if case == "unsupported":
                        self.write_agent_generation_manifest(
                            source,
                            "codex",
                            delivery="unsupported",
                            inline=False,
                        )
                    elif case == "inconsistent":
                        self.write_agent_generation_manifest(
                            source,
                            "codex",
                            delivery="by-reference",
                            inline=True,
                        )
                    else:
                        self.write_agent_generation_manifest(
                            source,
                            "codex",
                            digest="0" * 64,
                        )
                    with self.assertRaisesRegex(ValueError, f"^{re.escape(expected)}$"):
                        installer._agent_source_core_skill_delivery(source, installer.ADAPTERS["codex"])
            self.assertTrue(manifest_path.is_file())

    def test_installs_generated_markdown_agents_for_gemini_claude_and_junie(self) -> None:
        installer = load_installer()

        for adapter_name in ("gemini", "claude", "junie"):
            with self.subTest(adapter=adapter_name), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                source = root / "source"
                destination = root / "skills-dest"
                agents_source = root / "agents-source"
                agents_destination = root / "agents-dest"
                self.create_skill(source, "alpha")
                agents_source.mkdir()
                (agents_source / "reviewer.md").write_text(AGENT_FILE_CONTENT, encoding="utf-8")
                self.write_agent_generation_manifest(agents_source, adapter_name)

                exit_code = installer.main(
                    [
                        "--adapter",
                        adapter_name,
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(agents_destination),
                    ]
                )

                self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
                self.assertEqual(
                    AGENT_FILE_CONTENT,
                    (agents_destination / "reviewer.md").read_text(encoding="utf-8"),
                )
                self.assertEqual(["reviewer"], self.read_manifest_agent_names(agents_destination))

    def test_agent_install_requires_destination_or_scope_before_copying_skills(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            self.create_skill(source, "alpha")

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--install-agents",
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertFalse(destination.exists())
            self.assertIn("requires --agents-dest or --scope", error_output.getvalue())

    def test_remove_owned_cleans_skills_and_agents_but_preserves_unowned_content(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "selected-project"
            source = root / "source"
            agents_source = root / "agents-source"
            destination = project / ".agents/skills"
            agents_destination = project / ".codex/agents"
            project.mkdir()
            self.create_skill(source, "alpha")
            agents_source.mkdir()
            (agents_source / "reviewer.toml").write_text(AGENT_FILE_CONTENT, encoding="utf-8")
            self.write_agent_generation_manifest(agents_source, "codex")

            with redirect_stdout(io.StringIO()):
                install_exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                        "--configure-mcp",
                        "false",
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                    ]
                )
            self.create_skill(destination, "local-only", SECOND_SKILL_FILE_CONTENT)
            (agents_destination / "local-only.toml").write_text(AGENT_FILE_CONTENT, encoding="utf-8")

            output = io.StringIO()
            with redirect_stdout(output):
                remove_exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                        "--configure-mcp",
                        "false",
                        "--remove-owned",
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, install_exit_code)
            self.assertEqual(installer.SUCCESS_EXIT_CODE, remove_exit_code)
            self.assertFalse((destination / "alpha").exists())
            self.assertFalse((agents_destination / "reviewer.toml").exists())
            self.assertFalse((destination / installer.INSTALL_MANIFEST_FILE_NAME).exists())
            self.assertFalse((agents_destination / installer.INSTALL_MANIFEST_FILE_NAME).exists())
            self.assertTrue((destination / "local-only" / "SKILL.md").is_file())
            self.assertTrue((agents_destination / "local-only.toml").is_file())
            self.assertIn("removed owned skill alpha", output.getvalue())
            self.assertIn("removed owned agent reviewer", output.getvalue())

    def test_remove_owned_refuses_to_delete_customized_content(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, "alpha")
            with redirect_stdout(io.StringIO()):
                install_exit_code = installer.main(
                    ["--source", str(source), "--dest", str(destination)]
                )
            customized = "---\nname: alpha\ndescription: Customized.\n---\n"
            (destination / "alpha" / "SKILL.md").write_text(customized, encoding="utf-8")

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                remove_exit_code = installer.main(
                    ["--dest", str(destination), "--remove-owned"]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, install_exit_code)
            self.assertEqual(installer.ERROR_EXIT_CODE, remove_exit_code)
            self.assertTrue((destination / "alpha" / "SKILL.md").is_file())
            self.assertIn("customized owned skills require discrepancy analysis", error_output.getvalue())

    def test_cleanup_removes_deleted_skill_but_preserves_unowned_skill(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "selected-project"
            source = root / "source"
            destination = project / ".agents/skills"
            project.mkdir()
            self.create_skill(source, "alpha")
            self.create_skill(destination, "alpha", UPDATED_SKILL_FILE_CONTENT)
            self.create_skill(destination, "obsolete", SECOND_SKILL_FILE_CONTENT)
            self.create_skill(destination, "local-only", SECOND_SKILL_FILE_CONTENT)
            self.create_manifest(destination, ["alpha", "obsolete"])

            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--scope",
                        "project",
                        "--project-root",
                        str(project),
                        "--configure-mcp",
                        "false",
                        "--replace",
                    ]
                )

            self.assertEqual(exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertFalse((destination / "obsolete").exists())
            self.assertTrue((destination / "local-only" / "SKILL.md").is_file())
            self.assertEqual(["alpha"], self.read_manifest_skill_names(destination))
            self.assertIn("cleaned up obsolete obsolete", output.getvalue())

    def test_cleanup_bootstraps_manifest_without_deleting_unknown_destination(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, "alpha")
            self.create_skill(destination, "legacy", SECOND_SKILL_FILE_CONTENT)

            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                    ]
                )

            self.assertEqual(exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertTrue((destination / "legacy" / "SKILL.md").is_file())
            self.assertEqual(["alpha"], self.read_manifest_skill_names(destination))
            self.assertIn("cleanup skipped; no ownership manifest", output.getvalue())

    def test_cleanup_false_preserves_obsolete_owned_skill_for_later_cleanup(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, "alpha")
            self.create_skill(destination, "alpha", UPDATED_SKILL_FILE_CONTENT)
            self.create_skill(destination, "obsolete", SECOND_SKILL_FILE_CONTENT)
            self.create_manifest(destination, ["alpha", "obsolete"])

            with redirect_stdout(io.StringIO()):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--cleanup",
                        "false",
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertTrue((destination / "obsolete" / "SKILL.md").is_file())
            self.assertEqual(
                ["alpha", "obsolete"],
                self.read_manifest_skill_names(destination),
            )

    def test_dry_run_cleanup_reports_without_deleting_or_rewriting_manifest(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, "alpha")
            self.create_skill(destination, "alpha", UPDATED_SKILL_FILE_CONTENT)
            self.create_skill(destination, "obsolete", SECOND_SKILL_FILE_CONTENT)
            self.create_manifest(destination, ["alpha", "obsolete"])

            before_manifest = (destination / ".dev-methodology-install.json").read_text(
                encoding="utf-8"
            )
            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--dry-run",
                    ]
                )

            self.assertEqual(exit_code, installer.SUCCESS_EXIT_CODE)
            self.assertTrue((destination / "obsolete" / "SKILL.md").is_file())
            self.assertEqual(
                before_manifest,
                (destination / ".dev-methodology-install.json").read_text(encoding="utf-8"),
            )
            self.assertIn("would clean up obsolete obsolete", output.getvalue())

    def test_manifest_schema_and_adapter_are_validated_before_cleanup(self) -> None:
        installer = load_installer()

        invalid_values = (
            ("schema_version", 999),
            ("schema_version", True),
            ("adapter", "codex"),
        )
        for invalid_field, invalid_value in invalid_values:
            with (
                self.subTest(invalid_field=invalid_field),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                root = Path(temp_dir)
                source = root / "source"
                destination = root / "dest"
                self.create_skill(source, "alpha", UPDATED_SKILL_FILE_CONTENT)
                self.create_skill(destination, "alpha")
                self.create_skill(destination, "obsolete", SECOND_SKILL_FILE_CONTENT)
                self.create_manifest(destination, ["alpha", "obsolete"])
                manifest_path = destination / ".dev-methodology-install.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest[invalid_field] = invalid_value
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

                error_output = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                    exit_code = installer.main(
                        ["--source", str(source), "--dest", str(destination), "--replace"]
                    )

                self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
                self.assertEqual(
                    SKILL_FILE_CONTENT,
                    (destination / "alpha/SKILL.md").read_text(encoding="utf-8"),
                )
                self.assertTrue((destination / "obsolete/SKILL.md").is_file())
                self.assertIn("install manifest", error_output.getvalue())

    def test_manifest_artifacts_are_fully_validated_before_cleanup(self) -> None:
        installer = load_installer()

        for invalid_artifact in ("missing_digest", "unsupported_type", "duplicate_path"):
            with (
                self.subTest(invalid_artifact=invalid_artifact),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                root = Path(temp_dir)
                source = root / "source"
                destination = root / "dest"
                self.create_skill(source, "alpha", UPDATED_SKILL_FILE_CONTENT)
                self.create_skill(destination, "alpha")
                self.create_skill(destination, "obsolete", SECOND_SKILL_FILE_CONTENT)
                self.create_manifest(destination, ["alpha", "obsolete"])
                manifest_path = destination / ".dev-methodology-install.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if invalid_artifact == "missing_digest":
                    manifest["artifacts"][1].pop("sha256")
                elif invalid_artifact == "unsupported_type":
                    manifest["artifacts"][1]["type"] = "unknown"
                else:
                    duplicate = dict(manifest["artifacts"][1])
                    duplicate["name"] = "duplicate"
                    manifest["artifacts"].append(duplicate)
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

                error_output = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                    exit_code = installer.main(
                        ["--source", str(source), "--dest", str(destination), "--replace"]
                    )

                self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
                self.assertEqual(
                    SKILL_FILE_CONTENT,
                    (destination / "alpha/SKILL.md").read_text(encoding="utf-8"),
                )
                self.assertTrue((destination / "obsolete/SKILL.md").is_file())
                self.assertIn("artifact", error_output.getvalue())

    def test_manifest_artifact_paths_cannot_escape_destination(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            destination = root / "dest"
            outside = root / "outside"
            self.create_skill(destination, "alpha")
            self.create_skill(outside, "sentinel", SECOND_SKILL_FILE_CONTENT)
            self.create_manifest(destination, ["alpha"])
            manifest_path = destination / ".dev-methodology-install.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["artifacts"].append(
                {
                    "type": SKILL_ARTIFACT_TYPE,
                    "name": "outside",
                    "path": "../outside",
                    "sha256": self.artifact_digest(outside),
                }
            )
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    ["--dest", str(destination), "--remove-owned"]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertTrue((outside / "sentinel/SKILL.md").is_file())
            self.assertIn("path", error_output.getvalue())

    def test_skill_manifest_symlink_is_rejected_without_writing_outside(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            outside_manifest = root / "outside-manifest.json"
            self.create_skill(source, "alpha")
            destination.mkdir()
            (destination / ".dev-methodology-install.json").symlink_to(outside_manifest)

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    ["--source", str(source), "--dest", str(destination)]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertFalse(outside_manifest.exists())
            self.assertFalse((destination / "alpha").exists())
            self.assertIn("manifest", error_output.getvalue())

    def test_agent_manifest_symlink_is_rejected_before_skill_install(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            agents_source = root / "agents-source"
            agents_destination = root / "agents-dest"
            outside_manifest = root / "outside-agent-manifest.json"
            self.create_skill(source, "alpha", UPDATED_SKILL_FILE_CONTENT)
            self.create_skill(destination, "alpha")
            self.create_manifest(destination, ["alpha"], adapter="codex")
            agents_source.mkdir()
            (agents_source / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            agents_destination.mkdir()
            (agents_destination / ".dev-methodology-install.json").symlink_to(
                outside_manifest
            )

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(agents_destination),
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertFalse(outside_manifest.exists())
            self.assertEqual(
                SKILL_FILE_CONTENT,
                (destination / "alpha/SKILL.md").read_text(encoding="utf-8"),
            )
            self.assertFalse((agents_destination / "reviewer.toml").exists())
            self.assertIn("manifest", error_output.getvalue())

    def test_install_prevalidates_skill_and_agent_plans_before_mutation(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            agents_source = root / "agents-source"
            agents_destination = root / "agents-dest"
            self.create_skill(source, "alpha", UPDATED_SKILL_FILE_CONTENT)
            self.create_skill(destination, "alpha")
            self.create_manifest(destination, ["alpha"], adapter="codex")
            agents_source.mkdir()
            agents_destination.mkdir()
            (agents_source / "reviewer.toml").write_text(
                'name = "reviewer"\ndescription = "Updated."\n',
                encoding="utf-8",
            )
            (agents_destination / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            self.create_agent_manifest(agents_destination, ["reviewer"])
            agent_manifest_path = agents_destination / ".dev-methodology-install.json"
            agent_manifest = json.loads(agent_manifest_path.read_text(encoding="utf-8"))
            agent_manifest["schema_version"] = 999
            agent_manifest_path.write_text(json.dumps(agent_manifest), encoding="utf-8")

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(agents_destination),
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(
                SKILL_FILE_CONTENT,
                (destination / "alpha/SKILL.md").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                AGENT_FILE_CONTENT,
                (agents_destination / "reviewer.toml").read_text(encoding="utf-8"),
            )

    def test_remove_owned_prevalidates_all_manifests_before_mutation(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            destination = root / "skills-dest"
            agents_destination = root / "agents-dest"
            self.create_skill(destination, "alpha")
            self.create_manifest(destination, ["alpha"], adapter="codex")
            agents_destination.mkdir()
            (agents_destination / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            self.create_agent_manifest(agents_destination, ["reviewer"])
            agent_manifest_path = agents_destination / ".dev-methodology-install.json"
            agent_manifest = json.loads(agent_manifest_path.read_text(encoding="utf-8"))
            agent_manifest["schema_version"] = 999
            agent_manifest_path.write_text(json.dumps(agent_manifest), encoding="utf-8")

            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--dest",
                        str(destination),
                        "--agents-dest",
                        str(agents_destination),
                        "--remove-owned",
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertTrue((destination / "alpha/SKILL.md").is_file())
            self.assertTrue((agents_destination / "reviewer.toml").is_file())

    def test_empty_or_incomplete_skill_source_fails_closed(self) -> None:
        installer = load_installer()

        for source_state in ("empty", "incomplete", "mixed"):
            with (
                self.subTest(source_state=source_state),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                root = Path(temp_dir)
                source = root / "source"
                destination = root / "dest"
                source.mkdir()
                if source_state == "mixed":
                    self.create_skill(source, "alpha", UPDATED_SKILL_FILE_CONTENT)
                if source_state != "empty":
                    (source / "incomplete").mkdir()
                self.create_skill(destination, "alpha")
                self.create_manifest(destination, ["alpha"])

                error_output = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                    exit_code = installer.main(
                        ["--source", str(source), "--dest", str(destination), "--replace"]
                    )

                self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
                self.assertEqual(
                    SKILL_FILE_CONTENT,
                    (destination / "alpha/SKILL.md").read_text(encoding="utf-8"),
                )
                self.assertIn("skill source", error_output.getvalue())

    def test_unexpected_skill_source_file_fails_before_cleanup(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, "retained")
            source.mkdir(exist_ok=True)
            (source / "alpha").write_text(SKILL_FILE_CONTENT, encoding="utf-8")
            self.create_skill(destination, "alpha")
            self.create_manifest(destination, ["alpha"])

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    ["--source", str(source), "--dest", str(destination), "--replace"]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertTrue((destination / "alpha/SKILL.md").is_file())
            self.assertFalse((destination / "retained").exists())
            self.assertIn("alpha", error_output.getvalue())

    def test_reserved_manifest_name_is_rejected_as_a_source_skill(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, ".dev-methodology-install.json")

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    ["--source", str(source), "--dest", str(destination)]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertFalse(destination.exists())
            self.assertIn("reserved", error_output.getvalue())

    def test_unexpected_agent_source_entry_fails_before_any_install(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            agents_source = root / "agents-source"
            agents_destination = root / "agents-dest"
            self.create_skill(source, "alpha", UPDATED_SKILL_FILE_CONTENT)
            self.create_skill(destination, "alpha")
            self.create_manifest(destination, ["alpha"], adapter="codex")
            agents_source.mkdir()
            (agents_source / "retained.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            (agents_source / "reviewer.md").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            agents_destination.mkdir()
            (agents_destination / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            self.create_agent_manifest(agents_destination, ["reviewer"])

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(agents_destination),
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(
                SKILL_FILE_CONTENT,
                (destination / "alpha/SKILL.md").read_text(encoding="utf-8"),
            )
            self.assertTrue((agents_destination / "reviewer.toml").is_file())
            self.assertFalse((agents_destination / "retained.toml").exists())
            self.assertIn("reviewer.md", error_output.getvalue())

    def test_ignored_source_metadata_does_not_block_skill_or_agent_install(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            agents_source = root / "agents-source"
            agents_destination = root / "agents-dest"
            self.create_skill(source, "alpha")
            agents_source.mkdir()
            (agents_source / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            self.write_agent_generation_manifest(agents_source, "codex")
            for source_root in (source, agents_source):
                (source_root / ".DS_Store").write_text("metadata", encoding="utf-8")
                (source_root / "ignored.pyc").write_bytes(b"compiled")
                (source_root / "__pycache__").mkdir()

            with redirect_stdout(io.StringIO()):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(agents_destination),
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertTrue((destination / "alpha/SKILL.md").is_file())
            self.assertTrue((agents_destination / "reviewer.toml").is_file())

    def test_empty_agent_source_fails_before_skill_install(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            agents_source = root / "agents-source"
            agents_destination = root / "agents-dest"
            self.create_skill(source, "alpha", UPDATED_SKILL_FILE_CONTENT)
            self.create_skill(destination, "alpha")
            self.create_manifest(destination, ["alpha"], adapter="codex")
            agents_source.mkdir()
            agents_destination.mkdir()
            (agents_destination / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            self.create_agent_manifest(agents_destination, ["reviewer"])

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(agents_destination),
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(
                SKILL_FILE_CONTENT,
                (destination / "alpha/SKILL.md").read_text(encoding="utf-8"),
            )
            self.assertTrue((agents_destination / "reviewer.toml").is_file())
            self.assertIn("agent source", error_output.getvalue())

    def test_skill_source_and_destination_overlap_is_rejected_before_deletion(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            source_and_destination = Path(temp_dir) / "skills"
            self.create_skill(source_and_destination, "alpha")

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source_and_destination),
                        "--dest",
                        str(source_and_destination),
                        "--replace",
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertTrue((source_and_destination / "alpha/SKILL.md").is_file())
            self.assertFalse(
                (source_and_destination / ".dev-methodology-install.json").exists()
            )
            self.assertIn("overlap", error_output.getvalue())

    def test_skill_source_symlinks_are_rejected_before_target_deletion(self) -> None:
        installer = load_installer()

        for symlink_kind in ("skill_directory", "skill_manifest"):
            with (
                self.subTest(symlink_kind=symlink_kind),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                root = Path(temp_dir)
                source = root / "source"
                destination = root / "dest"
                source.mkdir()
                self.create_skill(destination, "alpha")
                if symlink_kind == "skill_directory":
                    (source / "alpha").symlink_to(
                        destination / "alpha",
                        target_is_directory=True,
                    )
                else:
                    (source / "alpha").mkdir()
                    (source / "alpha/SKILL.md").symlink_to(
                        destination / "alpha/SKILL.md"
                    )

                error_output = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                    exit_code = installer.main(
                        [
                            "--source",
                            str(source),
                            "--dest",
                            str(destination),
                            "--replace",
                        ]
                    )

                self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
                self.assertEqual(
                    SKILL_FILE_CONTENT,
                    (destination / "alpha/SKILL.md").read_text(encoding="utf-8"),
                )
                self.assertIn("symlink", error_output.getvalue())

    def test_agent_source_and_destination_overlap_is_rejected_before_skill_install(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            agents_source_and_destination = root / "agents"
            self.create_skill(source, "alpha", UPDATED_SKILL_FILE_CONTENT)
            self.create_skill(destination, "alpha")
            self.create_manifest(destination, ["alpha"], adapter="codex")
            agents_source_and_destination.mkdir()
            (agents_source_and_destination / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--install-agents",
                        "--agents-source",
                        str(agents_source_and_destination),
                        "--agents-dest",
                        str(agents_source_and_destination),
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertTrue((agents_source_and_destination / "reviewer.toml").is_file())
            self.assertEqual(
                SKILL_FILE_CONTENT,
                (destination / "alpha/SKILL.md").read_text(encoding="utf-8"),
            )
            self.assertIn("overlap", error_output.getvalue())

    def test_invalid_agent_destination_root_is_rejected_before_skill_install(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            agents_source = root / "agents-source"
            agents_destination = root / "agents-dest"
            self.create_skill(source, "alpha", UPDATED_SKILL_FILE_CONTENT)
            self.create_skill(destination, "alpha")
            self.create_manifest(destination, ["alpha"], adapter="codex")
            agents_source.mkdir()
            (agents_source / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            agents_destination.write_text("not a directory", encoding="utf-8")

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(agents_destination),
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(
                SKILL_FILE_CONTENT,
                (destination / "alpha/SKILL.md").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                "not a directory",
                agents_destination.read_text(encoding="utf-8"),
            )
            self.assertIn("destination", error_output.getvalue())

    def test_combined_install_rejects_every_cross_boundary_overlap(self) -> None:
        installer = load_installer()

        for overlap_kind in (
            "destinations",
            "skill_source_agent_destination",
            "agent_source_skill_destination",
        ):
            with (
                self.subTest(overlap_kind=overlap_kind),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                root = Path(temp_dir)
                source = root / "source"
                agents_source = root / "agents-source"
                self.create_skill(source, "alpha")
                agents_source.mkdir()
                (agents_source / "reviewer.toml").write_text(
                    AGENT_FILE_CONTENT,
                    encoding="utf-8",
                )
                if overlap_kind == "destinations":
                    destination = root / "shared-destination"
                    agents_destination = destination
                elif overlap_kind == "skill_source_agent_destination":
                    destination = root / "skills-destination"
                    agents_destination = source
                else:
                    destination = agents_source
                    agents_destination = root / "agents-destination"

                error_output = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                    exit_code = installer.main(
                        [
                            "--adapter",
                            "codex",
                            "--source",
                            str(source),
                            "--dest",
                            str(destination),
                            "--install-agents",
                            "--agents-source",
                            str(agents_source),
                            "--agents-dest",
                            str(agents_destination),
                        ]
                    )

                self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
                self.assertTrue((source / "alpha/SKILL.md").is_file())
                self.assertTrue((agents_source / "reviewer.toml").is_file())
                if destination != source:
                    self.assertFalse((destination / "alpha/SKILL.md").exists())
                if agents_destination != agents_source:
                    self.assertFalse(
                        (agents_destination / "reviewer.toml").exists()
                    )
                self.assertIn("overlap", error_output.getvalue())

    def test_agent_source_symlink_is_rejected_before_target_deletion(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            agents_source = root / "agents-source"
            agents_destination = root / "agents-dest"
            self.create_skill(source, "alpha", UPDATED_SKILL_FILE_CONTENT)
            self.create_skill(destination, "alpha")
            self.create_manifest(destination, ["alpha"], adapter="codex")
            agents_source.mkdir()
            agents_destination.mkdir()
            (agents_destination / "reviewer.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            (agents_source / "reviewer.toml").symlink_to(
                agents_destination / "reviewer.toml"
            )

            error_output = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--adapter",
                        "codex",
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--install-agents",
                        "--agents-source",
                        str(agents_source),
                        "--agents-dest",
                        str(agents_destination),
                    ]
                )

            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(
                SKILL_FILE_CONTENT,
                (destination / "alpha/SKILL.md").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                AGENT_FILE_CONTENT,
                (agents_destination / "reviewer.toml").read_text(encoding="utf-8"),
            )
            self.assertIn("symlink", error_output.getvalue())

    def test_agent_cleanup_can_be_enabled_or_disabled(self) -> None:
        installer = load_installer()

        for cleanup_enabled in (True, False):
            with (
                self.subTest(cleanup_enabled=cleanup_enabled),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                root = Path(temp_dir)
                source = root / "source"
                destination = root / "skills-dest"
                agents_source = root / "agents-source"
                agents_destination = root / "agents-dest"
                self.create_skill(source, "alpha")
                agents_source.mkdir()
                for agent_name in ("reviewer", "obsolete"):
                    (agents_source / f"{agent_name}.toml").write_text(
                        AGENT_FILE_CONTENT,
                        encoding="utf-8",
                    )
                self.write_agent_generation_manifest(agents_source, "codex")
                with redirect_stdout(io.StringIO()):
                    first_exit_code = installer.main(
                        [
                            "--adapter",
                            "codex",
                            "--source",
                            str(source),
                            "--dest",
                            str(destination),
                            "--install-agents",
                            "--agents-source",
                            str(agents_source),
                            "--agents-dest",
                            str(agents_destination),
                        ]
                    )
                (agents_source / "obsolete.toml").unlink()
                self.write_agent_generation_manifest(agents_source, "codex")
                second_args = [
                    "--adapter",
                    "codex",
                    "--source",
                    str(source),
                    "--dest",
                    str(destination),
                    "--replace",
                    "--install-agents",
                    "--agents-source",
                    str(agents_source),
                    "--agents-dest",
                    str(agents_destination),
                ]
                if not cleanup_enabled:
                    second_args.extend(["--cleanup", "false"])
                with redirect_stdout(io.StringIO()):
                    second_exit_code = installer.main(second_args)

                self.assertEqual(installer.SUCCESS_EXIT_CODE, first_exit_code)
                self.assertEqual(installer.SUCCESS_EXIT_CODE, second_exit_code)
                self.assertEqual(
                    not cleanup_enabled,
                    (agents_destination / "obsolete.toml").exists(),
                )
                expected_agents = (
                    ["reviewer"] if cleanup_enabled else ["obsolete", "reviewer"]
                )
                self.assertEqual(
                    expected_agents,
                    self.read_manifest_agent_names(agents_destination),
                )

    def test_prune_owned_remains_a_compatible_cleanup_alias(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "dest"
            self.create_skill(source, "alpha")
            self.create_skill(destination, "alpha")
            self.create_skill(destination, "obsolete", SECOND_SKILL_FILE_CONTENT)
            self.create_manifest(destination, ["alpha", "obsolete"])

            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                        "--prune-owned",
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, exit_code)
            self.assertFalse((destination / "obsolete").exists())

    def test_skill_copy_failure_preserves_complete_existing_installation(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            self.create_skill(source, "alpha")
            self.create_skill(source, "obsolete", SECOND_SKILL_FILE_CONTENT)
            with redirect_stdout(io.StringIO()):
                first_exit_code = installer.main(
                    ["--source", str(source), "--dest", str(destination)]
                )
            before = self._tree_snapshot(destination)
            (source / "alpha" / "SKILL.md").write_text(
                UPDATED_SKILL_FILE_CONTENT,
                encoding="utf-8",
            )
            installer.shutil.rmtree(source / "obsolete")
            real_copytree = installer.shutil.copytree

            def fail_source_skill_copy(
                source_path: Path,
                destination_path: Path,
                *args: object,
                **kwargs: object,
            ) -> Path:
                if Path(source_path).resolve() == (source / "alpha").resolve():
                    raise OSError("injected skill copy failure")
                return real_copytree(source_path, destination_path, *args, **kwargs)

            error_output = io.StringIO()
            with patch.object(
                installer.shutil,
                "copytree",
                side_effect=fail_source_skill_copy,
            ), redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, first_exit_code)
            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(before, self._tree_snapshot(destination))
            self.assertIn("injected skill copy failure", error_output.getvalue())

    def test_agent_copy_failure_rolls_back_skill_and_agent_installations(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            agents_source = root / "agents-source"
            agents_destination = root / "agents-dest"
            self.create_skill(source, "alpha")
            agents_source.mkdir()
            reviewer_source = agents_source / "reviewer.toml"
            reviewer_source.write_text(AGENT_FILE_CONTENT, encoding="utf-8")
            (agents_source / "obsolete.toml").write_text(
                AGENT_FILE_CONTENT,
                encoding="utf-8",
            )
            self.write_agent_generation_manifest(agents_source, "codex")
            install_args = [
                "--adapter",
                "codex",
                "--source",
                str(source),
                "--dest",
                str(destination),
                "--install-agents",
                "--agents-source",
                str(agents_source),
                "--agents-dest",
                str(agents_destination),
            ]
            with redirect_stdout(io.StringIO()):
                first_exit_code = installer.main(install_args)
            before_skills = self._tree_snapshot(destination)
            before_agents = self._tree_snapshot(agents_destination)
            (source / "alpha" / "SKILL.md").write_text(
                UPDATED_SKILL_FILE_CONTENT,
                encoding="utf-8",
            )
            reviewer_source.write_text(
                AGENT_FILE_CONTENT.replace("Review.", "Updated review."),
                encoding="utf-8",
            )
            (agents_source / "obsolete.toml").unlink()
            self.write_agent_generation_manifest(agents_source, "codex")
            real_copy2 = installer.shutil.copy2

            def fail_source_agent_copy(
                source_path: Path,
                destination_path: Path,
                *args: object,
                **kwargs: object,
            ) -> Path:
                if Path(source_path).resolve() == reviewer_source.resolve():
                    raise OSError("injected agent copy failure")
                return real_copy2(source_path, destination_path, *args, **kwargs)

            error_output = io.StringIO()
            with patch.object(
                installer.shutil,
                "copy2",
                side_effect=fail_source_agent_copy,
            ), redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(install_args + ["--replace"])

            self.assertEqual(installer.SUCCESS_EXIT_CODE, first_exit_code)
            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(before_skills, self._tree_snapshot(destination))
            self.assertEqual(before_agents, self._tree_snapshot(agents_destination))
            self.assertIn("injected agent copy failure", error_output.getvalue())

    def test_manifest_replacement_failure_preserves_complete_existing_installation(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            self.create_skill(source, "alpha")
            self.create_skill(source, "obsolete", SECOND_SKILL_FILE_CONTENT)
            with redirect_stdout(io.StringIO()):
                first_exit_code = installer.main(
                    ["--source", str(source), "--dest", str(destination)]
                )
            before = self._tree_snapshot(destination)
            (source / "alpha" / "SKILL.md").write_text(
                UPDATED_SKILL_FILE_CONTENT,
                encoding="utf-8",
            )
            installer.shutil.rmtree(source / "obsolete")
            real_replace = installer.os.replace

            def fail_manifest_replace(source_path: Path, destination_path: Path) -> None:
                if Path(destination_path).name == installer.INSTALL_MANIFEST_FILE_NAME:
                    raise OSError("injected manifest replacement failure")
                real_replace(source_path, destination_path)

            error_output = io.StringIO()
            with patch.object(
                installer.os,
                "replace",
                side_effect=fail_manifest_replace,
            ), redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, first_exit_code)
            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(before, self._tree_snapshot(destination))
            self.assertIn(
                "injected manifest replacement failure",
                error_output.getvalue(),
            )

    def test_second_destination_swap_failure_rolls_back_first_destination(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "selected-project"
            source = root / "source"
            agents_source = root / "agents-source"
            destination = project / ".agents/skills"
            agents_destination = project / ".codex/agents"
            project.mkdir()
            self.create_skill(source, "alpha")
            agents_source.mkdir()
            reviewer_source = agents_source / "reviewer.toml"
            reviewer_source.write_text(AGENT_FILE_CONTENT, encoding="utf-8")
            self.write_agent_generation_manifest(agents_source, "codex")
            install_args = [
                "--adapter",
                "codex",
                "--source",
                str(source),
                "--scope",
                "project",
                "--project-root",
                str(project),
                "--configure-mcp",
                "false",
                "--install-agents",
                "--agents-source",
                str(agents_source),
            ]
            with redirect_stdout(io.StringIO()):
                first_exit_code = installer.main(install_args)
            before_skills = self._tree_snapshot(destination)
            before_agents = self._tree_snapshot(agents_destination)
            (source / "alpha" / "SKILL.md").write_text(
                UPDATED_SKILL_FILE_CONTENT,
                encoding="utf-8",
            )
            reviewer_source.write_text(
                AGENT_FILE_CONTENT.replace("Review.", "Updated review."),
                encoding="utf-8",
            )
            self.write_agent_generation_manifest(agents_source, "codex")
            real_replace = installer.os.replace
            swap_failed = False

            def fail_agent_destination_swap(
                source_path: Path,
                destination_path: Path,
            ) -> None:
                nonlocal swap_failed
                if (
                    not swap_failed
                    and Path(destination_path) == agents_destination.resolve()
                    and Path(source_path).is_dir()
                ):
                    swap_failed = True
                    raise OSError("injected destination swap failure")
                real_replace(source_path, destination_path)

            error_output = io.StringIO()
            with patch.object(
                installer.os,
                "replace",
                side_effect=fail_agent_destination_swap,
            ), redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(install_args + ["--replace"])

            self.assertEqual(installer.SUCCESS_EXIT_CODE, first_exit_code)
            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(before_skills, self._tree_snapshot(destination))
            self.assertEqual(before_agents, self._tree_snapshot(agents_destination))
            self.assertIn("injected destination swap failure", error_output.getvalue())

    def test_keyboard_interrupt_after_backup_restores_the_original_destination(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            self.create_skill(source, "alpha")
            with redirect_stdout(io.StringIO()):
                first_exit_code = installer.main(
                    ["--source", str(source), "--dest", str(destination)]
                )
            before = self._tree_snapshot(destination)
            (source / "alpha" / "SKILL.md").write_text(
                UPDATED_SKILL_FILE_CONTENT,
                encoding="utf-8",
            )
            real_replace = installer.os.replace
            interruption_raised = False

            def interrupt_staged_destination_swap(
                source_path: Path,
                destination_path: Path,
            ) -> None:
                nonlocal interruption_raised
                if (
                    not interruption_raised
                    and Path(source_path).name == "staged"
                    and Path(destination_path) == destination.resolve()
                ):
                    interruption_raised = True
                    raise KeyboardInterrupt("injected transaction interruption")
                real_replace(source_path, destination_path)

            with patch.object(
                installer.os,
                "replace",
                side_effect=interrupt_staged_destination_swap,
            ), redirect_stdout(io.StringIO()), self.assertRaisesRegex(
                KeyboardInterrupt,
                "injected transaction interruption",
            ):
                installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                    ]
                )

            self.assertEqual(installer.SUCCESS_EXIT_CODE, first_exit_code)
            self.assertEqual(before, self._tree_snapshot(destination))
            self.assertEqual(
                [],
                list(
                    destination.parent.glob(
                        f"{installer.INSTALL_MANIFEST_FILE_NAME}.skills-transaction-*"
                    )
                ),
            )

    def test_rollback_failure_preserves_backup_and_reports_recovery_location(self) -> None:
        installer = load_installer()

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            destination = root / "skills-dest"
            self.create_skill(source, "alpha")
            with redirect_stdout(io.StringIO()):
                first_exit_code = installer.main(
                    ["--source", str(source), "--dest", str(destination)]
                )
            before = self._tree_snapshot(destination)
            (source / "alpha" / "SKILL.md").write_text(
                UPDATED_SKILL_FILE_CONTENT,
                encoding="utf-8",
            )
            real_replace = installer.os.replace
            commit_failure_raised = False

            def fail_commit_and_rollback(
                source_path: Path,
                destination_path: Path,
            ) -> None:
                nonlocal commit_failure_raised
                source_name = Path(source_path).name
                if (
                    not commit_failure_raised
                    and source_name == "staged"
                    and Path(destination_path) == destination.resolve()
                ):
                    commit_failure_raised = True
                    raise OSError("injected staged destination failure")
                if (
                    commit_failure_raised
                    and source_name == "backup"
                    and Path(destination_path) == destination.resolve()
                ):
                    raise OSError("injected backup restore failure")
                real_replace(source_path, destination_path)

            error_output = io.StringIO()
            with patch.object(
                installer.os,
                "replace",
                side_effect=fail_commit_and_rollback,
            ), redirect_stdout(io.StringIO()), redirect_stderr(error_output):
                exit_code = installer.main(
                    [
                        "--source",
                        str(source),
                        "--dest",
                        str(destination),
                        "--replace",
                    ]
                )

            recovery_roots = list(
                destination.parent.glob(
                    f"{installer.INSTALL_MANIFEST_FILE_NAME}.skills-transaction-*"
                )
            )
            self.assertEqual(installer.SUCCESS_EXIT_CODE, first_exit_code)
            self.assertEqual(installer.ERROR_EXIT_CODE, exit_code)
            self.assertEqual(1, len(recovery_roots))
            self.assertEqual(before, self._tree_snapshot(recovery_roots[0] / "backup"))
            self.assertFalse(destination.exists())
            self.assertIn("injected staged destination failure", error_output.getvalue())
            self.assertIn("injected backup restore failure", error_output.getvalue())
            self.assertIn("manual recovery", error_output.getvalue().lower())
            self.assertIn(str(recovery_roots[0]), error_output.getvalue())


if __name__ == "__main__":
    unittest.main()
