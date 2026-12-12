"""Small JSON-compatible contracts shared by orchestration and CLI workers."""
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class ItemRequest:
    item_id: str
    prompt: str
    allowed_paths: tuple[str, ...]
    test_argv: tuple[str, ...]
    max_attempts: int = 3
    provider_path: str = ""
    provider_revision: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class HarnessConfig:
    source_repo: Path
    state_dir: Path
    codex_binary: Path
    codex_sha256: str
    python_executable: Path
    concurrency: int = 2
    coding_model: str = "gpt-6.2-sol"
    coding_effort: str = "medium"
    review_model: str = "gpt-6.2-sol"
    review_effort: str = "low"
    timeout_seconds: int = 300
    require_approval: bool = False
    mode: str = "fixture"


@dataclass(frozen=True)
class RoleRequest:
    op_id: str
    role: str
    workspace: Path
    prompt: str
    model: str
    effort: str
    output_schema: dict
    resume_session: str = ""
