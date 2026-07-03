import pytest

from app.storage import files


def test_normal_path_resolves_inside_repo():
    target = files.resolve_in_repo(1, "src/app.py")
    root = files.repo_dir(1).resolve()
    assert root in target.parents


def test_traversal_is_rejected():
    with pytest.raises(ValueError):
        files.resolve_in_repo(1, "../../etc/passwd")


def test_absolute_escape_is_rejected():
    with pytest.raises(ValueError):
        files.resolve_in_repo(1, "/etc/passwd")


def test_repo_root_itself_allowed():
    # resolving "" yields the repo root, which is permitted
    target = files.resolve_in_repo(1, "")
    assert target == files.repo_dir(1).resolve()
