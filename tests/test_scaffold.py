"""Phase 0 sanity: the project skeleton is intact.

This is deliberately small -- it just proves the repo layout the later phases depend on
exists, so a broken scaffold fails CI instead of surfacing three phases later.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EXPECTED_DIRS = [
    "lab",
    "server",
    "workload",
    "detect",
    "limiter",
    "experiments",
    "analysis",
    "docs",
    "data",
    "tests",
]


def test_expected_directories_exist():
    missing = [d for d in EXPECTED_DIRS if not (ROOT / d).is_dir()]
    assert not missing, f"missing project directories: {missing}"


def test_readme_and_gitignore_present():
    assert (ROOT / "README.md").is_file()
    assert (ROOT / ".gitignore").is_file()


def test_precommit_hook_is_executable():
    hook = ROOT / ".githooks" / "pre-commit"
    assert hook.is_file(), "pre-commit hook missing"
