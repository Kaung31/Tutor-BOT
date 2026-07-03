from app.core.ingestion import filters


def test_skip_noise_dirs_and_lockfiles():
    assert filters.skip_reason("node_modules/react/index.js", 100)
    assert filters.skip_reason("package-lock.json", 100)
    assert filters.skip_reason("dist/bundle.min.js", 100)
    assert filters.skip_reason("logo.png", 100)
    assert filters.skip_reason("big.py", filters.MAX_FILE_BYTES + 1)
    assert filters.skip_reason("src/app.py", 100) is None


def test_classify_docs_vs_code():
    assert filters.classify("README.md") == "doc"
    assert filters.classify("docs/guide.md") == "doc"
    assert filters.classify("src/notes.md") == "code"  # md not at root/docs
    assert filters.classify("src/app.py") == "code"


def test_detect_language():
    assert filters.detect_language("a/b/main.py") == "Python"
    assert filters.detect_language("Dockerfile") == "Docker"
    assert filters.detect_language("x.tsx") == "TSX"


def test_filter_files_budget_marks_overflow():
    big = filters.MAX_FILE_BYTES  # ~50K tokens each, under per-file cap
    # enough files to blow the 300K-token code budget
    files_in = [(f"m{i}.py", big) for i in range(20)]
    manifest = filters.filter_files(files_in)
    kept = manifest["kept"]
    assert all(f["kind"] == "code" for f in kept)
    assert any(not f["analyzed"] for f in kept), "some files should overflow budget"
    assert any(f["analyzed"] for f in kept), "some files should fit"


def test_entrypoints_prioritized():
    files_in = [("z_helper.py", 100), ("main.py", 100)]
    manifest = filters.filter_files(files_in)
    # both fit, but main.py should be considered highest priority
    assert filters._priority("main.py") < filters._priority("z_helper.py")
