"""Plain dataclasses shared across core. No DB or Telegram knowledge here."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Project:
    id: int
    user_id: int
    repo_url: str
    name: str
    status: str  # pending | ingesting | ready | failed
    dir_path: str
    created_at: str
    fail_reason: str | None = None


@dataclass
class Lesson:
    id: int
    project_id: int
    ordinal: int
    title: str
    objectives: list[str]
    file_refs: list[str]


@dataclass
class Progress:
    user_id: int
    project_id: int
    lesson_id: int
    status: str  # not_started | in_progress | done
    updated_at: str


@dataclass
class ManifestEntry:
    path: str
    size: int
    language: str
    analyzed: bool = True


@dataclass
class Manifest:
    head_sha: str | None
    kept: list[ManifestEntry] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)  # {path, reason}
