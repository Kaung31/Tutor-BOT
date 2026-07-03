"""Per-project directory management and the path-traversal guard used by get_file.

Layout: data/projects/{id}/{repo,brief.md,outline.json,manifest.json,_uploaded_docs}
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from app.config import settings


def project_dir(project_id: int) -> Path:
    return settings.projects_dir / str(project_id)


def repo_dir(project_id: int) -> Path:
    return project_dir(project_id) / "repo"


def uploaded_docs_dir(project_id: int) -> Path:
    """Persistent, sibling of repo/ so it survives re-ingestion and doesn't
    collide with `git clone` needing an empty target."""
    return project_dir(project_id) / "_uploaded_docs"


def ensure_project_dir(project_id: int) -> Path:
    d = project_dir(project_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def delete_project_dir(project_id: int) -> None:
    """/delete — remove the whole project dir (repo copy, brief, outline, manifest,
    uploaded docs). We store copies of people's codebases; deletion must be real."""
    shutil.rmtree(project_dir(project_id), ignore_errors=True)


def reset_repo(project_id: int) -> Path:
    """Wipe repo/ for a fresh (re-)ingestion. Uploaded docs are a sibling dir,
    so they're untouched here and re-copied into repo/ by the pipeline."""
    repo = repo_dir(project_id)
    if repo.exists():
        shutil.rmtree(repo)
    project_dir(project_id).mkdir(parents=True, exist_ok=True)
    return repo  # left absent so `git clone` can create it


def prune_repo(project_id: int, kept_paths: set[str]) -> None:
    """Delete on-disk files not in the manifest (node_modules, .git, binaries),
    so repo/ == survivors and search/list are naturally scoped. Then drop empty dirs."""
    root = repo_dir(project_id)
    for f in root.rglob("*"):
        if f.is_file() and str(f.relative_to(root)) not in kept_paths:
            f.unlink(missing_ok=True)
    for d in sorted((p for p in root.rglob("*") if p.is_dir()),
                    key=lambda p: len(p.parts), reverse=True):
        try:
            d.rmdir()  # only removes if empty
        except OSError:
            pass


def resolve_in_repo(project_id: int, rel_path: str) -> Path:
    """Resolve rel_path strictly inside repo/. Raises ValueError on escape.

    Guards path traversal ('..') and symlinks pointing outside the repo.
    """
    root = repo_dir(project_id).resolve()
    target = (root / rel_path).resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"path escapes project repo: {rel_path}")
    return target


def write_brief(project_id: int, text: str) -> None:
    (project_dir(project_id) / "brief.md").write_text(text, encoding="utf-8")


def read_brief(project_id: int) -> str:
    p = project_dir(project_id) / "brief.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def write_outline(project_id: int, outline: dict) -> None:
    (project_dir(project_id) / "outline.json").write_text(
        json.dumps(outline, indent=2), encoding="utf-8"
    )


def read_outline(project_id: int) -> dict:
    p = project_dir(project_id) / "outline.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def write_manifest(project_id: int, manifest: dict) -> None:
    (project_dir(project_id) / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )


def read_manifest(project_id: int) -> dict:
    p = project_dir(project_id) / "manifest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
