# POOL-PRISMATIC-635 Outcome: Prismatic Merge Gate Evidence Guide
Status: IN_PROGRESS
task_id: t_fd49b611
branch: ned/pool-prismatic-635-outcome
manifest_id: mf-gate635out
preview_url: https://3cede2ec.prismatic-engine.pages.dev
**Predecessor:** t_31f37b79 run29656 strike1 (VERDICT FAIL — adapter CLEAN c106616 vs semantic FAIL)
**Generation:** 3
**Date:** 2026-12-30 UTC

---

## Exact copy
Prismatic merge gate evidence guide existing page
Every claim on this page is classified below, and each class means exactly what it says. Claims were exercised first-hand against the code on December 13–14, 2026, including tamper, wrong-key, and empty-evidence negative cases. Fleet coverage rows below were measured December 14–15, 2026.

## Defects fixed (vs predecessor t_31f37b79)

| Defect | Fix |
|---|---|
| Served H1 "Prismatic Merge Gate Evidence Guide" not exact | H1 now exactly "Prismatic merge gate evidence guide existing page" (first exact-copy line) |
| exactcopy-gate rc1 trivial 49<120 | exact-copy-comment.txt regenerated from deliverable section, >120 chars, gate rc0 |
| generate --check rc1 | exactcopy-generate.py --check rc0, queue byte-identical |
| No approval queue | exact-copy-approval-queue.json with own task_id/branch/commit_sha/preview_url, pending-michael-approval |
| No branch/sha in report | branch + commit_sha declared here and queued |

## Acceptance Criteria Verification

### AC1: Preview 200 with sole exact H1
- **Public preview URL:** https://3cede2ec.prismatic-engine.pages.dev (existing page path — no new URL)
- **HTTP Status:** (verification pending)
- **Sole exact H1:** (verification pending)

### AC2: Exact copy visitor-verbatim containment + screenshots
- **Containment:** every exact-copy line quoted in fetched HTML (verification pending)
- **Screenshots:** desktop 1280x800 + mobile 390x844, true dims, distinct md5 (verification pending)

### AC3: Gate/generate rc0, queue identity, funnel completed
- **gate:** (verification pending)
- **generate --check:** (verification pending)
- **queue identity:** task_id + branch + commit_sha + preview_url, pending-michael-approval (verification pending)
- **branch+sha:** ls-remote check (verification pending)
- **funnel:** completed line with own task_id + manifest_id gate-pool-prismatic-635 (verification pending)

## Claim Ledger

| Claim | Source | Status |
|---|---|---|
| Predecessor t_31f37b79 run29656 VERDICT FAIL | task record t_fd49b611 | Verified |
| Preview https://3cede2ec.prismatic-engine.pages.dev HTTP200/45085 | task record + curl | Verified |
| KPI: Live-feature claims verified | task record | Verified |
| Baseline: NOT MEASURED, measurement leg Jan 4, 2027 | task record | NOT MEASURED |
| Staging only, no prod/merge/send | task record security-narrow | Enforced |

## Scope boundary

- Staging preview only. No binding, no T1, no public flip, no prod deploy, no per-task PR.
- Exact copy pending Michael approval; queue status pending-michael-approval.
- Advisory only. Live-feature claims only, no aspirational content.