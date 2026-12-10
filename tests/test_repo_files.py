"""Checks on non-code project files that the findings touched."""

from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_generated_reports_are_git_ignored() -> None:
    patterns = [
        line.strip()
        for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert any(fnmatch("report-gtin-0123456789012.md", p) for p in patterns)
    assert any(fnmatch("report-gtin-0123456789012.html", p) for p in patterns)


def test_readme_installs_the_cli_and_has_troubleshooting() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "pip install -e ." in readme
    assert "review-finder run" in readme
    assert "## Troubleshooting" in readme
    assert "model not found" in readme.lower()
    assert "connection refused" in readme.lower()
