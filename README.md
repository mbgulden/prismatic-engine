# Prismatic Engine

[![nightly full suite](https://github.com/mbgulden/prismatic-engine/actions/workflows/nightly-full-suite.yml/badge.svg?branch=main)](https://github.com/mbgulden/prismatic-engine/actions/workflows/nightly-full-suite.yml) [![ci-queue-janitor](https://github.com/mbgulden/prismatic-engine/actions/workflows/ci-queue-janitor.yml/badge.svg?branch=main)](https://github.com/mbgulden/prismatic-engine/actions/workflows/ci-queue-janitor.yml) [![post-merge deploy](https://github.com/mbgulden/prismatic-engine/actions/workflows/post-merge-deploy.yml/badge.svg?branch=main)](https://github.com/mbgulden/prismatic-engine/actions/workflows/post-merge-deploy.yml)

**Local-first agent orchestration and artifact provenance for teams building with AI agents. Alpha, advisory-first: see "What this is / is not" below for exactly what runs daily today and what is still gated.**

Prismatic Engine gives you a small, inspectable control plane for agent work:

- a FastAPI Gateway and dashboard
- plugin discovery and load gates
- durable plugin jobs and audit events
- universal artifact/provenance records
- policy/approval enforcement before risky work runs
- quality gates and one-command smoke checks

Prismatic is still alpha, but the public path below is designed to work from a clean checkout without Michael-specific infrastructure.

## What this is / is not (pitch honesty, measured Dec 12, 2026)

Safe to say today: **independent verdicts on ~90% of fleet completions, a
hash-chained tool-call audit ledger, a local-first core, and signed merge
receipts that exist and verify.**

Not safe to say yet, and not claimed here: signed proof-of-done for everyday
work, provider-neutral `BLOCKED`, harness-agnostic in production, plugin
governance in daily use, dashboard receipt counts, or earned autonomy beyond
advisory. Each of those has a named gate in the strengthening program plan
(§3 item specs, §5 scoreboard); public copy is updated only when a gate
passes, not before.

Measured Dec 12, 2026 (the baselines this section is held to): 94% of signals
carried `task_id=SYSTEM` attribution, run receipts 0 ever in the daily
workflow, 14 real-repo merge receipts ever (newest Oct 22), ~988/day
`WEBHOOK_AUTH_FAILED` noise, and a dashboard that claimed 887 receipts while
its receipts endpoint was empty. **Dashboard numbers are not citable until
the item 3 gate passes** (dashboard reconciles exactly to store queries, zero
fabricated values). **Providers: GitHub + local git only until the T5 gate**
(conformance suite green on local/GitLab/Forgejo/GitHub adapters, with an
outage drill yielding `BLOCKED`, never PASS, on each). `BLOCKED` is not a
verdict today; the verdict set is CLEAN / REPAIR / REJECT / ESCALATE.

### Claims table

Every claim below maps to a mechanism and a named test file, or is downgraded
to its gate. A claim without a test file does not belong in this README.

| Claim | Status (Dec 12, 2026) | Mechanism | Named test |
|---|---|---|---|
| Hash-chained signal / tool-call audit ledger | Live daily (16,664 events/24h); attribution weak (94% `SYSTEM`) until item 1 gate (≥99% attributed over 7d) | signal ledger + attribution triple | `tests/test_signals_dedupe.py`, `tests/test_attribution.py` |
| Independent verdicts on completions | Live, advisory/report-only; ~82–92% coverage, unsigned NullJudge floor, ~2.2× duplicate emission until item 1 dedupe gate | review factory verdicts | `tests/test_telemetry_attribution.py` |
| Signed merge receipts exist and verify | Built and wired; 14 real-repo receipts ever, recent flow synthetic; 100%-of-driver-merges claim waits for item 3 gate | Ed25519 merge receipts over canonical JSON | `tests/test_merge_receipt.py`, `tests/test_canonical.py` |
| Signed run receipts / proof-of-done | Explicit-issue only; 0 ever in daily workflow; everyday proof-of-done waits for item 2 gate (≥95% of completions signed+verifiable over 7d) | `prismatic receipt issue/verify`, explicit unsigned state | `tests/test_run_receipt.py` |
| Provider-neutral, outage = `BLOCKED` never PASS | Not true yet: GitHub provider only, no provider-neutral adapters and no `BLOCKED` verdict in the validator; copy says GitHub + local git only until T5 gate | provider interface + conformance suite (planned, item 8) | `tests/test_github_provider.py`, `tests/test_receipt_validator.py` |
| Harness-agnostic JSON envelope | Spike: 12 tests, no production caller; waits for item 9 gate (one real external harness, signed receipt) | `cli_json` envelope | `tests/test_cli_json.py` |
| Plugin governance | Built and wired (catalog, load gates, policy), unused in daily work (2 jobs ever, 2026-07-14); waits for item 10 gate (one job class weekly through the gates) | plugin catalog + load gate + policy | `tests/test_plugin_policy.py`, `tests/test_plugin_load_gate.py`, `tests/test_plugin_jobs.py` |
| Earned autonomy / trust ledger | Ledger writes daily; tier promotion is proposal-only, T1 unarmed, no tier promotion without a named human; gating is phased (report-only first) | append-only trust ledger | `tests/test_trust_ledger.py` |
| Dashboard numbers | Not citable: fabricated figures found Dec 12 (887 claimed vs empty endpoint); citable only after item 3 gate | dashboard truth pass (item 3) | `tests/test_agent_signal_stream_dashboard.py` |
| Local-first core | Mostly true: core stores are local SQLite/JSONL; GitHub and other cloud edges are optional integrations | local stores, optional provider edges | `tests/test_plugin_artifacts.py` |


## Review Factory

Prismatic's verification core. Agent work is checked against evidence before it is accepted — never taken on the agent's word.

- **Frozen-archive verification:** checks run against an immutable copy of the deliverable, with hashes recomputed and compared to the handoff's claims. A mismatch is a hard reject.
- **Replayable verdicts:** re-running the deterministic layer from the stored artifact must reproduce the verdict byte-identically. Judgments are recorded once, never re-run, and can never downgrade a deterministic verdict.
- **Hollow-proof detection:** screens for stub code (missing integration imports), circular proof (tests that validate a stub against itself), and dead imports (imported, never called).
- **Risk-tiered proof requirements:** focused tests at the low tier; failure, recovery, and rollback evidence at the highest.
- **Harness adapters (spike, not production harness-agnostic):** adapter code exists for Claude Code, Codex, Gemini CLI, GitHub pull requests, Hermes, and kanban task handoffs, and a JSON envelope spike has tests (`tests/test_cli_json.py`), but no real external harness runs through the envelope in daily work yet. That claim waits for the item 9 gate (plan §3): one real harness completing real work through the envelope with a signed receipt.
- **Trust ledger:** append-only outcome record; autonomy promotions are proposals until a named human approves.

Status: in production on the author's fleet in an advisory role, with agreement tallied against human verdicts before any gating promotion.


---

## Quick start

### Requirements

| Component | Supported |
|---|---|
| Python | 3.10, 3.11, 3.12, 3.13 |
| Node | Optional; only needed for plugin/dashboard assets that declare Node tooling |
| OS | Linux/macOS for local development; Linux recommended for service deployment |
| Package manager | `pip` with a Python virtual environment |

### Install locally

```bash
git clone https://github.com/mbgulden/prismatic-engine.git
cd prismatic-engine
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[gateway]"
cp .env.example .env
python scripts/public_launch_smoke.py
```

Expected result:

```text
PUBLIC_LAUNCH_SMOKE_OK
```

### Run the Gateway/dashboard

```bash
. .venv/bin/activate
prismatic-gateway --host 127.0.0.1 --port 9000
```

Then open:

```text
http://127.0.0.1:9000/dashboard
```

Useful API checks:

```bash
curl -s http://127.0.0.1:9000/api/plugins/catalog | python -m json.tool
curl -s http://127.0.0.1:9000/api/plugins/governance | python -m json.tool
curl -s http://127.0.0.1:9000/api/plugins/audit-events | python -m json.tool
```

Inspect the canonical unattended AGY contract before integrating or launching AGY:

```bash
prismatic agy contract
```

See [Canonical AGY CLI workflow](docs/contracts/canonical-agy-cli-workflow.md). Rendering is side-effect free; real launch additionally requires upstream admission and `--execute`.

Prismatic repositories include a safe `.agents/` workspace bundle for Antigravity. Installed-wheel users can audit or install the same managed bundle into any workspace:

```bash
prismatic agy customizations validate
prismatic agy customizations audit --config-root "$HOME/.gemini"
prismatic agy customizations install --workspace /path/to/project --dry-run
prismatic agy customizations install --workspace /path/to/project
```

Installation is explicit, idempotent, conflict-preserving, and secret-free; it does not modify global AGY state. See [Portable Antigravity customizations](docs/contracts/antigravity-customizations.md).

### Scheduled jobs (cron setup)

Prismatic schedules background work through two complementary layers:

- **Core crons** (`prismatic crons`) — scheduler-neutral manifests emitted by the
  CLI: the worktree janitor (hourly) and the report-only branch GC (weekly).
- **Native crons** — a JSON registry (`prismatic/native_crons.py`) with a managed
  crontab block, dashboard tab, and hub API. Fresh installs seed the 12 SEO crons
  plus 4 engine-health crons: the dispatcher lane-visibility probe (hourly), the
  merge-receipt coverage watch (daily), `prismatic doctor` (weekly), and the
  silent-cron detector (daily, report-only).

```bash
# 1. Install the engine's core cron manifests into your user crontab
prismatic crons install --yes

# 2. Seed the native cron registry and install its managed crontab block
python -m prismatic.native_crons list
python scripts/install_native_crons.py
```

Native cron quickstart:

```bash
python -m prismatic.native_crons list            # show seeded crons and their state
python -m prismatic.native_crons export-crontab  # preview the managed crontab block
python -m prismatic.native_crons run <cron-id>   # run one now (records the outcome)
python -m prismatic.native_crons mutate <cron-id> pause|resume|deactivate|activate|delete
python -m prismatic.native_crons add --id my.job --name "My job" \
    --schedule "0 6 * * *" --command python3 scripts/my_job.py --group custom
```

Both layers are idempotent: re-running `install --yes` or the native installer
replaces only Prismatic's own managed blocks and leaves your other crontab
lines alone.

---

## Minimal demo

Run the included smoke/demo command:

```bash
python scripts/public_launch_smoke.py
```

The smoke test verifies:

- package imports
- CLI availability
- plugin catalog generation
- shipped plugin load gate
- Gateway TestClient health
- plugin governance API
- job/artifact/policy API basics
- dashboard policy markers

For a plugin-specific demo, see the hello plugin tutorial:

```text
docs/hello-plugin-tutorial.md
```

---

## Architecture overview

Prismatic has five public-facing layers:

```text
CLI / Gateway / Dashboard
        │
        ▼
Plugin catalog + loader
        │
        ▼
Policy + governance gate
        │
        ▼
Durable jobs + audit events
        │
        ▼
Artifact/provenance registry
```

Core files:

| Area | Files |
|---|---|
| CLI | `prismatic/cli/__init__.py` |
| Gateway/dashboard | `prismatic/gateway/server.py`, `prismatic/gateway/templates/dashboard.html` |
| Plugin loader | `prismatic/core/registry.py` |
| Plugin architecture/catalog | `prismatic/plugin_architecture.py` |
| Jobs/audit | `prismatic/plugin_jobs.py` |
| Artifacts/provenance | `prismatic/plugin_artifacts.py` |
| Policy enforcement | `prismatic/plugin_policy.py` |
| Public smoke | `scripts/public_launch_smoke.py` |
| Release smoke | `scripts/release_smoke.py`, `scripts/release_check.py` |

Deep dive:

- [Canonical documentation index and precedence](docs/index.md)
- [Verification Engine architecture](docs/architecture/verification-engine.md)
- [Verification contract](docs/contracts/verification-contract.md)
- [North Star](docs/north-star.md)
- [Dashboard-primary touchpoint](docs/dashboard-primary-touchpoint.md)
- [OKF evidence map](docs/okf-evidence-map.md)
- [Public launch guide](docs/public-launch.md)
- [Public onboarding guide](docs/public-onboarding.md)
- [Architecture overview](docs/public-architecture.md)
- [Plugin developer quickstart](docs/plugin-developer-quickstart.md)
- [Plugin developer guide](docs/plugin-developer-guide.md)
- [PWP reference lifecycle](docs/pwp-reference-lifecycle.md)
- [Hello plugin tutorial](docs/hello-plugin-tutorial.md)
- [Troubleshooting guide](docs/troubleshooting.md)
- [Security guide](docs/security.md)
- [Public security readiness audit](docs/public-security-readiness.md)
- [Contributing guide](docs/contributing.md)
- [Release process](docs/release-process.md)
- [Release checklist](docs/release-checklist.md)
- [Migration notes](docs/migrations.md)
- [Upgrade guide](docs/upgrade-guide.md)
- [Stable CLI entrypoints](docs/stable-cli-entrypoints.md)
- [Dashboard screenshots](docs/dashboard-screenshots.md)
- [Release notes](CHANGELOG.md)
- [Security policy](SECURITY.md)
- [Contribution guide](CONTRIBUTING.md)

---

## Environment configuration

Start with:

```bash
cp .env.example .env
cp config/prismatic.sample.yaml config.local.yaml
```

Or bootstrap a fresh local release/dev environment:

```bash
bash scripts/bootstrap_env.sh
```

The default `.env.example` is safe: it contains no secrets and points local state into `./prismatic_state`.

Credentials such as `GITHUB_TOKEN`, `LINEAR_API_KEY`, or provider keys are optional unless you enable integrations that require them. Never commit `.env`.

---

## Plugin development in 60 seconds

Inspect shipped plugins:

```bash
python scripts/plugin_architecture catalog
plugin-load-gate
```

Copy the hello plugin as a starting point:

```bash
cp -R plugins/prismatic_hello_world plugins/my_plugin
```

Then edit:

```text
plugins/my_plugin/plugin-manifest.yaml
plugins/my_plugin/plugin.py
```

Read the full guide:

```text
docs/plugin-developer-guide.md
```

---

## Verification commands

```bash
python scripts/public_launch_smoke.py
python scripts/public_security_readiness_audit.py
python scripts/dashboard_visual_qa.py
python scripts/release_check.py
python scripts/release_smoke.py
python scripts/plugin_architecture catalog
plugin-load-gate
python -m pytest tests/test_plugin_policy.py tests/test_plugin_artifacts.py tests/test_plugin_jobs.py -q
```

For formatting/linting if `ruff` is installed:

```bash
python -m ruff check prismatic tests scripts
python -m ruff format --check prismatic tests scripts
```

---

## Deployment notes

The quickstart does not require systemd. Long-running operator deployments may use the service scripts and runbooks in `docs/` and `scripts/ops/`, but those are intentionally separate from the public first-user path.

---

## License

Prismatic Engine is licensed under **AGPL-3.0-only**. See [`LICENSE`](LICENSE).

## Security

Please read [`SECURITY.md`](SECURITY.md) before reporting vulnerabilities or wiring credentials.
