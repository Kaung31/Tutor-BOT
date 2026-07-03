"""Docs carry the 'why' code can't. Gather them in priority order for the analyst,
and convert user-uploaded pdf/docx to plain text so they flow through the same path."""
from __future__ import annotations

from pathlib import Path, PurePosixPath

# Lower = earlier in the analyst's input. Recognizable vibe-coding doc names first.
_NAME_PRIORITY = [
    ("readme", 0), ("architecture", 1), ("workflow", 2),
    ("summary", 3), ("guide", 4), ("contributing", 5),
]


def _doc_rank(rel_path: str) -> int:
    p = PurePosixPath(rel_path)
    name = p.name.lower()
    if "_uploaded_docs" in p.parts:
        return 6
    for prefix, rank in _NAME_PRIORITY:
        if name.startswith(prefix):
            return rank
    return 7  # any other doc


def collect(repo_path: Path, doc_paths: list[str]) -> list[tuple[str, str]]:
    """doc_paths: rel paths classified as 'doc' in the manifest, plus uploaded docs.

    Returns [(rel_path, text)] ordered by pedagogical value (readme/arch first).
    """
    ranked = sorted(doc_paths, key=lambda p: (_doc_rank(p), p))
    out = []
    for rel in ranked:
        f = repo_path / rel
        if f.is_file():
            try:
                out.append((rel, f.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
    return out


def convert_to_text(path: Path) -> str:
    """Convert an uploaded doc to plain text. pdf->pypdf, docx->mammoth, else read."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        return "\n\n".join(page.extract_text() or "" for page in reader.pages)
    if suffix == ".docx":
        import mammoth
        with open(path, "rb") as fh:
            return mammoth.extract_raw_text(fh).value
    return path.read_text(encoding="utf-8", errors="replace")
