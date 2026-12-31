#!/usr/bin/env python3
"""Staging-path gate (Michael Dec 30 2026: staging mirrors live).

Rejects web-served staging-path directories in a diff vs the production
branch: site/staging/*, staging/*, public/staging/*, src/pages/staging/*,
<any-root>/staging/* under a served root. Staging is a subdomain/branch
preview at the FINAL slug; a /staging/ path on canonical is never built.
Deletions pass (cleanup). Exception only via explicit named label:
--allow-exception "<name>" (PR label staging-path-exception:<name>).

Modes:
  --paths-file FILE   newline paths (added/modified) to check
  --git-diff BASE..HEAD [--repo-dir DIR]  added/modified paths in range
  --fixtures          known-bad FAIL + known-good PASS self-test
Exit 0 pass, 1 violation, 2 usage error.
"""
import argparse, re, subprocess, sys

# Served roots: a `staging` dir segment directly under any of these,
# or at repo root, or under a single top-level site dir (active-oahu/staging).
SERVED = {"site", "public", "static", "dist", "out", "content", "pages",
          "app", "src", "www", "html", "_site", "build"}
# Never-served trees where a staging segment is code/test, not a page.
EXEMPT_PREFIX = (".github/", "tests/", "test/", "fixtures/", "docs/",
                 "scripts/", "tools/", "node_modules/")

def violation(path):
    p = path.strip().strip("/")
    if not p or p.startswith(EXEMPT_PREFIX):
        return False
    parts = p.split("/")
    if "staging" not in parts[:-0] and parts[-1] != "staging":
        pass
    for i, seg in enumerate(parts):
        if seg != "staging":
            continue
        if i == 0:
            return True                      # staging/pool-*/...
        if parts[i-1] in SERVED:
            return True                      # site/staging, src/pages/staging
        if i == 1:
            return True                      # active-oahu/staging/...
        if parts[i-2] in SERVED:
            return True                      # src/pages/staging (pages served)
    return False

def check(paths, exception=None):
    bad = [p for p in paths if violation(p)]
    if bad and exception:
        print(f"staging-path exception (named): {exception} "
              f"covering {len(bad)} path(s)")
        return []
    return bad

def fixtures():
    bad = ["site/staging/pool-ao-999/index.html",
           "staging/pool-prismatic-439/index.html",
           "src/pages/staging/pool-bs-1004/index.astro",
           "public/staging/x/index.html",
           "active-oahu/staging/pool-ao-667/index.md"]
    good = ["site/kayak-dry-bag-packing-guide/index.html",
            "src/pages/pricing/index.astro",
            "tests/staging/fixture.html",
            ".github/workflows/staging-path-gate.yml",
            "docs/staging-runbook.md",
            "src/lib/staging-client.ts"]
    ok = True
    for p in bad:
        r = violation(p); ok &= r
        print(f"fixture known-bad {p}: {'correctly FAIL' if r else 'WRONGLY PASS'}")
    for p in good:
        r = violation(p); ok &= not r
        print(f"fixture known-good {p}: {'PASS' if not r else 'WRONGLY FAIL'}")
    exc = check(bad, exception="michael-approved-20261230")
    print(f"fixture named-exception: {'PASS' if exc == [] else 'FAIL'}")
    ok &= exc == []
    print("FIXTURES " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--paths-file")
    ap.add_argument("--git-diff", metavar="BASE..HEAD")
    ap.add_argument("--repo-dir", default=".")
    ap.add_argument("--allow-exception", metavar="NAME")
    ap.add_argument("--fixtures", action="store_true")
    a = ap.parse_args()
    if a.fixtures:
        return fixtures()
    if a.paths_file:
        paths = [l.strip() for l in open(a.paths_file) if l.strip()]
    elif a.git_diff:
        # Added/Copied/Modified/Renamed-to only; deletions are cleanup.
        r = subprocess.run(
            ["git", "-C", a.repo_dir, "diff", "--name-only",
             "--diff-filter=ACMR", a.git_diff],
            capture_output=True, text=True)
        if r.returncode != 0:
            print(f"git diff failed: {r.stderr.strip()[:200]}"); return 2
        paths = [l.strip() for l in r.stdout.splitlines() if l.strip()]
    else:
        ap.print_help(); return 2
    bad = check(paths, a.allow_exception)
    if bad:
        print("STAGING-PATH GATE FAIL: staging-path dirs must not reach "
              "the production branch (staging mirrors live at final slug "
              "on staging.<domain>/branch preview; promotion = merge of "
              "final-slug paths). Violations:")
        for p in bad[:20]:
            print(f"  {p}")
        if len(bad) > 20:
            print(f"  ... and {len(bad)-20} more")
        return 1
    print(f"STAGING-PATH GATE PASS ({len(paths)} paths, 0 staging-path dirs)")
    return 0

if __name__ == "__main__":
    sys.exit(main())
