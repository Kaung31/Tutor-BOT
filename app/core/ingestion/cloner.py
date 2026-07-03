"""Acquire the source: shallow git clone or a user-uploaded zip. Both end with a
populated repo/ dir and a list of (rel_path, size) for the filter to chew on."""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

from git import GitCommandError, Repo

from app.config import settings

_URL_RE = re.compile(r"^https://(github\.com|gitlab\.com)/[\w.\-]+/[\w.\-]+?(?:\.git)?/?$")

MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024  # 200 MB
MAX_ZIP_FILES = 20_000


class IngestError(Exception):
    """User-facing ingestion failure; message is shown to the user."""


def validate_repo_url(url: str) -> str:
    url = url.strip()
    if not _URL_RE.match(url):
        raise IngestError(
            "That doesn't look like a public GitHub/GitLab repo URL. "
            "v1 supports public repos only — make it public or upload a zip."
        )
    return url


def repo_name_from_url(url: str) -> str:
    return url.rstrip("/").removesuffix(".git").split("/")[-1]


def clone_repo(url: str, dest: Path) -> str:
    """Shallow-clone into dest. Returns HEAD sha. Raises IngestError on failure."""
    try:
        repo = Repo.clone_from(
            url, dest, multi_options=["--depth=1"],
            kill_after_timeout=settings.clone_timeout_s,
        )
    except GitCommandError as e:
        msg = str(e).lower()
        if "authentication" in msg or "could not read" in msg or "not found" in msg:
            raise IngestError(
                "Couldn't access that repo. If it's private, make it public "
                "or upload a zip (without node_modules)."
            )
        raise IngestError("Clone failed — check the URL and try again.")

    _enforce_size_cap(dest)
    return repo.head.commit.hexsha


def _enforce_size_cap(root: Path) -> None:
    total = sum(f.stat().st_size for f in root.rglob("*") if f.is_file())
    if total > settings.max_repo_mb * 1024 * 1024:
        raise IngestError(
            f"Repo is over {settings.max_repo_mb} MB after cloning — too big for v1."
        )


def tracked_files(repo_path: Path) -> list[tuple[str, int]]:
    """(rel_path, size) for git-tracked files — respects the repo's .gitignore."""
    repo = Repo(repo_path)
    out = []
    for rel in repo.git.ls_files().splitlines():
        f = repo_path / rel
        if f.is_file():
            out.append((rel, f.stat().st_size))
    return out


def walk_files(root: Path) -> list[tuple[str, int]]:
    """(rel_path, size) for every file under root — for the zip path (no git)."""
    return [
        (str(f.relative_to(root)), f.stat().st_size)
        for f in root.rglob("*") if f.is_file()
    ]


def extract_zip(zip_path: Path, dest: Path) -> None:
    """Safe extract: guards zip-slip, total-size and file-count bombs."""
    dest = dest.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_FILES:
            raise IngestError("Zip has too many files.")
        if sum(i.file_size for i in infos) > MAX_ZIP_UNCOMPRESSED:
            raise IngestError(f"Zip expands to over {settings.max_repo_mb} MB.")
        for info in infos:
            if info.is_dir():
                continue
            target = (dest / info.filename).resolve()
            if target != dest and dest not in target.parents:
                raise IngestError("Zip contains an unsafe path (zip-slip).")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                dst.write(src.read())
