"""Decide which files survive ingestion and classify them. Pure functions so the
unit test can feed a fixture tree without cloning anything."""
from __future__ import annotations

from pathlib import PurePosixPath

MAX_FILE_BYTES = 200 * 1024
CODE_TOKEN_BUDGET = 300_000  # chars/4 estimate across kept code

IGNORE_DIRS = {
    "node_modules", "dist", "build", ".next", "venv", ".venv", "__pycache__",
    ".git", "target", "out", ".turbo", "coverage", ".cache", "vendor",
}
IGNORE_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
                "Cargo.lock", "composer.lock"}
IGNORE_SUFFIXES = (".lock", ".min.js", ".map", ".pyc", ".so", ".o", ".a",
                   ".class", ".jar", ".exe", ".dll", ".bin", ".wasm")
BINARY_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp", ".pdf",
    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp3", ".mp4", ".mov", ".avi",
    ".wav", ".zip", ".tar", ".gz", ".rar", ".7z", ".db", ".sqlite",
)

LANG_BY_SUFFIX = {
    ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".tsx": "TSX",
    ".jsx": "JSX", ".java": "Java", ".go": "Go", ".rb": "Ruby", ".rs": "Rust",
    ".php": "PHP", ".c": "C", ".h": "C", ".cpp": "C++", ".cc": "C++",
    ".cs": "C#", ".kt": "Kotlin", ".swift": "Swift", ".scala": "Scala",
    ".html": "HTML", ".css": "CSS", ".scss": "SCSS", ".vue": "Vue",
    ".json": "JSON", ".yaml": "YAML", ".yml": "YAML", ".toml": "TOML",
    ".md": "Markdown", ".rst": "reStructuredText", ".txt": "Text",
    ".sql": "SQL", ".sh": "Shell", ".bash": "Shell", ".dockerfile": "Docker",
}

DOC_SUFFIXES = {".md", ".rst", ".txt"}
ENTRYPOINT_STEMS = {"main", "index", "app", "server", "__main__", "cli"}


def detect_language(path: str) -> str:
    p = PurePosixPath(path)
    if p.name.lower() == "dockerfile":
        return "Docker"
    return LANG_BY_SUFFIX.get(p.suffix.lower(), p.suffix.lstrip(".") or "Text")


def classify(path: str) -> str:
    """'doc' or 'code'. Docs = md/rst/txt at root or under a docs/ dir."""
    p = PurePosixPath(path)
    if p.suffix.lower() in DOC_SUFFIXES:
        parts = [x.lower() for x in p.parts[:-1]]
        if not parts or "docs" in parts:
            return "doc"
    return "code"


def skip_reason(path: str, size: int) -> str | None:
    """Return a reason to drop this file, or None to keep it."""
    p = PurePosixPath(path)
    parts_lower = {x.lower() for x in p.parts}
    if parts_lower & IGNORE_DIRS:
        return "ignored directory"
    if p.name in IGNORE_NAMES:
        return "lockfile"
    name_lower = p.name.lower()
    if name_lower.endswith(IGNORE_SUFFIXES):
        return "build/binary artifact"
    if p.suffix.lower() in BINARY_SUFFIXES:
        return "binary file"
    if size > MAX_FILE_BYTES:
        return f"too large ({size} bytes)"
    return None


def estimate_tokens(size_bytes: int) -> int:
    return size_bytes // 4


def _priority(path: str) -> tuple:
    """Lower sorts first: entrypoints, then shallower paths, then smaller."""
    p = PurePosixPath(path)
    is_entry = 0 if p.stem.lower() in ENTRYPOINT_STEMS else 1
    return (is_entry, len(p.parts))


def filter_files(files: list[tuple[str, int]]) -> dict:
    """files: [(rel_path, size_bytes)] (typically from `git ls-files`).

    Returns a manifest dict: kept[], skipped[], with a token budget applied to
    code files (overflow kept in the tree but marked analyzed=False).
    """
    kept, skipped = [], []
    for path, size in files:
        reason = skip_reason(path, size)
        if reason:
            skipped.append({"path": path, "reason": reason})
            continue
        kept.append({
            "path": path, "size": size, "language": detect_language(path),
            "kind": classify(path), "analyzed": True,
        })

    # ponytail: naive priority (entrypoint + depth + size), not import in-degree.
    # Upgrade to tree-sitter in-degree scan when repos regularly blow the budget.
    code = sorted((f for f in kept if f["kind"] == "code"),
                  key=lambda f: (_priority(f["path"]), f["size"]))
    running = 0
    for f in code:
        running += estimate_tokens(f["size"])
        if running > CODE_TOKEN_BUDGET:
            f["analyzed"] = False  # listed in tree, not fed to analyst

    return {"kept": kept, "skipped": skipped}
