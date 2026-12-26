# Secret-pattern history classification — Dec 23, 2026 (JM2-3-010)

Pattern-only scan (values never printed) of all refs in this repo and
hd-platform. Method: `git log --all -G <pattern>`, each added hit line
classified by path/context: test/scanner fixture, placeholder/example,
vendored `.venv_dev`, docs, or OTHER-review. OTHER hits shape-checked
(length/charset/entropy only).

## prismatic-engine (public repo)

| pattern | commits | hit lines | classification |
|---|---|---|---|
| `sk_live_…` | 6 | 2 | test/scanner fixtures |
| `ghp_…` / `github_pat_…` | 69 | 22 | test/scanner fixtures |
| `AKIA…` | 30 | 10 | 9 test/scanner, 1 placeholder |
| `BEGIN … PRIVATE KEY` | 34 | 10 | 5 test/scanner, **5 real (below)** |
| generic `key/secret/password/token = "…"` | 678 | 231 | 181 test/scanner, 17 placeholder, 8 vendored, 25 OTHER shape-checked: confirmation-token guard phrase, docs examples, word-like defaults — no credential-shaped values |

### REAL: GitHub App private key in history — ROTATE

`config/prismatic-engine-review-bot.2026-06-28.private-key.pem` (RSA,
1679 bytes) was committed 2026-06-28 (84963f44), carried on several
branches, and removed from the tree 2026-07-21 (#349). It remains in
git history of this **public** repo, so it must be treated as
compromised regardless of the tree removal.

Required action (repo/App owner): in the GitHub App settings for
prismatic-engine-review-bot, generate a new private key, update every
consumer, then delete the old key. History rewrite alone does not
un-expose it. Until rotation is confirmed, this item stays open.

## hd-platform (private repo)

| pattern | result |
|---|---|
| stripe/github/aws patterns | 0 credential-shaped hits |
| `BEGIN … PRIVATE KEY` | 1 commit, 2 lines in docs/swarm quickstart/checklist (example text) |
| generic assignment | 69 hit lines: 51 test/scanner, 10 placeholder, 8 OTHER shape-checked (docs/config word-like) — no credential-shaped values |

## Also in this change

- `.venv_dev/` untracked (was already in `.gitignore`; 971+ vendored
  files including certifi `cacert.pem` were still tracked).
- `pytest` removed from runtime `dependencies` (already in `dev`
  extra; no runtime `import pytest` in the package).
- Git dependencies were already SHA-pinned with
  `tests/test_dependency_pins.py` enforcing it (B5); `uv.lock` added
  so Python resolution is reproducible.
