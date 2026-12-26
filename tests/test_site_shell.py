"""Tests for scripts/check_site_shell.py — site shell drift checker."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECKER = REPO_ROOT / "scripts" / "check_site_shell.py"


def test_clean_tree_passes() -> None:
    """On a clean tree, the checker exits 0."""
    result = subprocess.run(
        [sys.executable, str(CHECKER)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"Checker failed on clean tree:\n{result.stdout}\n{result.stderr}"
    )
    assert "All checks passed" in result.stdout


def test_missing_ga4_fails(tmp_path: Path) -> None:
    """If GA4 tag is removed from a page, the checker exits non-zero."""
    # Copy index.html to a temp dir, remove GA4, run checker against it
    import shutil

    temp_repo = tmp_path / "repo"
    temp_repo.mkdir()

    # Copy all shell pages
    pages = [
        "index.html",
        "how-it-works.html",
        "autonomy-tiers.html",
        "plugins-harnesses.html",
        "evidence.html",
        "use-cases.html",
        "compare.html",
    ]
    for page in pages:
        shutil.copy(REPO_ROOT / page, temp_repo / page)

    # Copy checker script
    scripts_dir = temp_repo / "scripts"
    scripts_dir.mkdir()
    shutil.copy(CHECKER, scripts_dir / "check_site_shell.py")

    # Remove GA4 from index.html
    index_path = temp_repo / "index.html"
    content = index_path.read_text(encoding="utf-8")
    content = content.replace("G-N55QJBGG0S", "G-XXXXXXXXXX")
    index_path.write_text(content, encoding="utf-8")

    # Run checker
    result = subprocess.run(
        [sys.executable, str(scripts_dir / "check_site_shell.py")],
        cwd=temp_repo,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0, "Checker should fail when GA4 is missing"
    assert "GA4" in result.stdout or "G-N55QJBGG0S" in result.stdout


def test_nav_drift_detected(tmp_path: Path) -> None:
    """If <nav> is modified in one page, the checker exits non-zero."""
    import shutil

    temp_repo = tmp_path / "repo"
    temp_repo.mkdir()

    pages = [
        "index.html",
        "how-it-works.html",
        "autonomy-tiers.html",
        "plugins-harnesses.html",
        "evidence.html",
        "use-cases.html",
        "compare.html",
    ]
    for page in pages:
        shutil.copy(REPO_ROOT / page, temp_repo / page)

    scripts_dir = temp_repo / "scripts"
    scripts_dir.mkdir()
    shutil.copy(CHECKER, scripts_dir / "check_site_shell.py")

    # Modify nav in how-it-works.html
    nav_path = temp_repo / "how-it-works.html"
    content = nav_path.read_text(encoding="utf-8")
    # Add a comment inside nav
    content = content.replace("<nav>", "<nav><!-- DRIFT -->", 1)
    nav_path.write_text(content, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(scripts_dir / "check_site_shell.py")],
        cwd=temp_repo,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0, "Checker should fail when nav drifts"
    assert "NAV DRIFT" in result.stdout or "nav" in result.stdout.lower()


def test_head_drift_detected(tmp_path: Path) -> None:
    """If <head> has unexpected drift, the checker exits non-zero."""
    import shutil

    temp_repo = tmp_path / "repo"
    temp_repo.mkdir()

    pages = [
        "index.html",
        "how-it-works.html",
        "autonomy-tiers.html",
        "plugins-harnesses.html",
        "evidence.html",
        "use-cases.html",
        "compare.html",
    ]
    for page in pages:
        shutil.copy(REPO_ROOT / page, temp_repo / page)

    scripts_dir = temp_repo / "scripts"
    scripts_dir.mkdir()
    shutil.copy(CHECKER, scripts_dir / "check_site_shell.py")

    # Add an unexpected meta tag to compare.html
    head_path = temp_repo / "compare.html"
    content = head_path.read_text(encoding="utf-8")
    # Insert an unexpected meta tag before </head>
    content = content.replace(
        "</head>",
        '<meta name="unexpected" content="drift">\n</head>',
        1,
    )
    head_path.write_text(content, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(scripts_dir / "check_site_shell.py")],
        cwd=temp_repo,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0, "Checker should fail when head drifts"
    assert "HEAD DRIFT" in result.stdout or "head" in result.stdout.lower()


def test_allowed_title_difference_passes() -> None:
    """Pages with different <title> tags pass (title is an allowed per-page field)."""
    # On a clean tree, all pages have different titles but the checker passes
    result = subprocess.run(
        [sys.executable, str(CHECKER)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"Checker should pass with allowed title differences:\n{result.stdout}"
    )


def test_checker_names_drifting_page(tmp_path: Path) -> None:
    """When drift is detected, the checker names the drifting page."""
    import shutil

    temp_repo = tmp_path / "repo"
    temp_repo.mkdir()

    pages = [
        "index.html",
        "how-it-works.html",
        "autonomy-tiers.html",
        "plugins-harnesses.html",
        "evidence.html",
        "use-cases.html",
        "compare.html",
    ]
    for page in pages:
        shutil.copy(REPO_ROOT / page, temp_repo / page)

    scripts_dir = temp_repo / "scripts"
    scripts_dir.mkdir()
    shutil.copy(CHECKER, scripts_dir / "check_site_shell.py")

    # Drift evidence.html
    evidence_path = temp_repo / "evidence.html"
    content = evidence_path.read_text(encoding="utf-8")
    content = content.replace("<nav>", "<nav><!-- DRIFT -->", 1)
    evidence_path.write_text(content, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(scripts_dir / "check_site_shell.py")],
        cwd=temp_repo,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "evidence.html" in result.stdout, "Checker should name the drifting page"
