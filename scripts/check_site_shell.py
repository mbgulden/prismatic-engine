#!/usr/bin/env python3
"""Check shared shell consistency across the 7 Prismatic Engine site pages.

Validates that <head> and <nav> blocks are identical across all shell pages,
except for allowed per-page variations:
- <title>
- meta description
- og:/twitter: meta tags
- canonical link
- JSON-LD structured data blocks

Exits non-zero with a readable diff report if drift is detected.
"""

import re
import sys
from difflib import unified_diff
from pathlib import Path

SHELL_PAGES = [
    "index.html",
    "how-it-works.html",
    "autonomy-tiers.html",
    "plugins-harnesses.html",
    "evidence.html",
    "use-cases.html",
    "compare.html",
]


def extract_head(html: str) -> str:
    """Extract the <head>...</head> block."""
    start = html.index("<head>")
    end = html.index("</head>") + 7
    return html[start:end]


def extract_nav(html: str) -> str:
    """Extract the <nav>...</nav> block."""
    match = re.search(r"<nav[\s>].*?</nav>", html, re.S)
    return match.group(0) if match else ""


def normalize_whitespace(text: str) -> str:
    """Normalize whitespace: collapse multiple spaces, strip trailing spaces."""
    lines = text.splitlines()
    return "\n".join(" ".join(line.split()) for line in lines if line.strip())


def strip_allowed_head_fields(head_text: str) -> list[str]:
    """Strip allowed per-page variations from head, returning normalized lines.

    Removes:
    - <title> content
    - <meta name="description" ...>
    - <link rel="canonical" ...>
    - <meta property="og:*" ...>
    - <meta name="twitter:*" ...>
    - <script type="application/ld+json">...</script> blocks
    """
    lines = head_text.splitlines()
    result = []
    in_ld = False

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue

        # JSON-LD blocks — remove entirely (per-page structured data)
        if 'type="application/ld+json"' in stripped:
            in_ld = True
            continue
        if in_ld:
            if "</script>" in stripped:
                in_ld = False
            continue

        # Allowed per-page variations — replace with placeholders
        if stripped.startswith("<title>"):
            result.append("<TITLE>")
            continue
        if 'name="description"' in stripped:
            result.append("<META-DESC>")
            continue
        if 'rel="canonical"' in stripped:
            result.append("<CANONICAL>")
            continue
        if stripped.startswith('<meta property="og:'):
            result.append("<OG-META>")
            continue
        if stripped.startswith('<meta name="twitter:'):
            result.append("<TWITTER-META>")
            continue

        result.append(stripped)

    return result


def check_nav_consistency(pages: list[str], repo_root: Path) -> tuple[bool, str]:
    """Check that <nav> is identical across all pages.

    Returns (passed, report_text).
    """
    navs = {}
    for page in pages:
        html = (repo_root / page).read_text(encoding="utf-8")
        nav = extract_nav(html)
        navs[page] = normalize_whitespace(nav)

    # Compare all against index.html
    base_page = pages[0]
    base_nav = navs[base_page]
    failures = []

    for page in pages[1:]:
        if navs[page] != base_nav:
            diff = list(
                unified_diff(
                    base_nav.splitlines(),
                    navs[page].splitlines(),
                    fromfile=f"{base_page}/nav",
                    tofile=f"{page}/nav",
                    lineterm="",
                    n=2,
                )
            )
            failures.append(
                f"<nav> differs in {page}:\n"
                + "\n".join(diff[:30])  # limit to 30 lines
            )

    if failures:
        return False, "NAV DRIFT DETECTED:\n\n" + "\n\n".join(failures)

    return True, "✓ Nav blocks are identical across all 7 pages"


def check_head_consistency(pages: list[str], repo_root: Path) -> tuple[bool, str]:
    """Check that <head> is identical across all pages (except allowed fields).

    Returns (passed, report_text).
    """
    heads = {}
    for page in pages:
        html = (repo_root / page).read_text(encoding="utf-8")
        head = extract_head(html)
        heads[page] = strip_allowed_head_fields(head)

    # Compare all against index.html
    base_page = pages[0]
    base_head = heads[base_page]
    failures = []

    for page in pages[1:]:
        if heads[page] != base_head:
            diff = list(
                unified_diff(
                    base_head,
                    heads[page],
                    fromfile=f"{base_page}/head",
                    tofile=f"{page}/head",
                    lineterm="",
                    n=2,
                )
            )
            failures.append(
                f"<head> differs in {page} (after stripping allowed fields):\n"
                + "\n".join(diff[:30])  # limit to 30 lines
            )

    if failures:
        return False, "HEAD DRIFT DETECTED:\n\n" + "\n\n".join(failures)

    return True, "✓ Head blocks are identical (after stripping allowed per-page fields)"


def check_ga4_presence(pages: list[str], repo_root: Path) -> tuple[bool, str]:
    """Check that GA4 tag is present on all pages.

    Returns (passed, report_text).
    """
    missing = []
    for page in pages:
        html = (repo_root / page).read_text(encoding="utf-8")
        if "G-N55QJBGG0S" not in html:
            missing.append(page)

    if missing:
        return False, f"GA4 tag G-N55QJBGG0S missing from: {', '.join(missing)}"

    return True, "✓ GA4 tag present on all 7 pages"


def main():
    repo_root = Path.cwd()  # Use current working directory, not script location
    pages = SHELL_PAGES

    print("Checking site shell consistency across 7 pages...")
    print()

    all_passed = True
    reports = []

    # Check nav consistency
    nav_passed, nav_report = check_nav_consistency(pages, repo_root)
    reports.append(nav_report)
    if not nav_passed:
        all_passed = False

    # Check head consistency
    head_passed, head_report = check_head_consistency(pages, repo_root)
    reports.append(head_report)
    if not head_passed:
        all_passed = False

    # Check GA4 presence
    ga4_passed, ga4_report = check_ga4_presence(pages, repo_root)
    reports.append(ga4_report)
    if not ga4_passed:
        all_passed = False

    # Print all reports
    for report in reports:
        print(report)
        print()

    if all_passed:
        print("✓ All checks passed")
        sys.exit(0)
    else:
        print("✗ Drift detected — see diff report above")
        sys.exit(1)


if __name__ == "__main__":
    main()
