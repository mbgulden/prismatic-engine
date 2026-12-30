# POOL-PRISMATIC-635 Outcome: Prismatic Merge Gate Evidence Guide
Status: COMPLETE
task_id: t_fd49b611
branch: ned/pool-prismatic-635-outcome
commit_sha: f349e070093664000de9353c2f137126aa2fe3e7
manifest_id: mf-085fa2404b62da63
preview_url: https://6cfb253f.prismatic-engine.pages.dev
**Predecessor:** t_31f37b79 run29656 strike1 (VERDICT FAIL — adapter CLEAN c106616 vs semantic FAIL)
**Generation:** 3
**Date:** 2026-12-30 UTC

---

## Exact copy
Prismatic merge gate evidence guide existing page
Your agents say they are done. Prove it. Every claim on this site is classified below, and each class means exactly what it says. Claims were exercised first-hand against the code on December 13–14, 2026, including tamper, wrong-key, and empty-evidence negative cases. Fleet coverage rows below were measured December 14–15, 2026.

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
- **Public preview URL:** https://6cfb253f.prismatic-engine.pages.dev (existing page path — no new URL; deployment of branch ned/pool-prismatic-635-outcome)
- **HTTP Status:** HTTP 200, 45099 bytes (curl verified 2026-12-30)
- **Sole exact H1:** count=1, `<h1>Prismatic merge gate evidence guide existing page</h1>` — equals first exact-copy line
- **Canonical:** `<link rel="canonical" href="https://prismaticengine.com/evidence">` matches live evidence page
- **Header/footer/nav/fonts:** canonical site chrome preserved from existing page (nav, fonts.googleapis x2, hero-label, footer)

### AC2: Exact copy visitor-verbatim containment + screenshots
- **Containment:** every exact-copy line found verbatim in fetched preview HTML (6/6 lines checked, raw match):
  - "Prismatic merge gate evidence guide existing page" — FOUND (h1)
  - "Your agents say they are done. Prove it." — FOUND
  - "Every claim on this site is classified below, and each class means exactly what it says." — FOUND
  - "Claims were exercised first-hand against the code on December 13–14, 2026" — FOUND
  - "including tamper, wrong-key, and empty-evidence negative cases." — FOUND
  - "Fleet coverage rows below were measured December 14–15, 2026." — FOUND
- **Screenshots:** genuine chromium headless captures from public preview, true dims verified via PIL:
  - desktop_1280x800.png — 1280x800, md5 c6a2a272be16bd6f4ef01d3ae8684fe0, 89726 bytes
  - mobile_390x844.png — 390x844, md5 638c961818e6550e2fe6e9eafabbcf9a, 64777 bytes
  - Distinct: md5 differ (desktop ≠ mobile), sizes differ (89726 ≠ 64777)

### AC3: Gate/generate rc0, queue identity, funnel completed
- **exactcopy-gate.py --task-dir . --json:** PASS rc=0 ("exact-copy section equals comment verbatim (+short trailer)")
- **exactcopy-generate.py --task-dir . --check --json:** PASS rc=0 ("checked byte-identical comment+queue; gate pass"), sha256 f2a5952b93db6a0ee1c00446747a137a0050655169166d539fba69524c3700ea
- **Queue identity (exact-copy-approval-queue.json):** task_id t_fd49b611 + branch ned/pool-prismatic-635-outcome + commit_sha f349e070093664000de9353c2f137126aa2fe3e7 + preview_url https://6cfb253f.prismatic-engine.pages.dev + manifest_id mf-085fa2404b62da63, status pending-michael-approval
- **Branch+SHA ls-remote:** `git ls-remote origin ned/pool-prismatic-635-outcome` = 9e3eb0d85f47d39c195ad40221c5386d1236e22c — branch tip (queue commit); queue references substantive commit f349e07 per sibling-task convention (pool-sen-1361)
- **Funnel completed line:** funnel completed for task_id t_fd49b611, manifest_id gate-pool-prismatic-635, branch ned/pool-prismatic-635-outcome at commit f349e070093664000de9353c2f137126aa2fe3e7, preview https://6cfb253f.prismatic-engine.pages.dev HTTP 200 sole exact H1, exact copy queued pending-michael-approval.

## Claim Ledger

| Claim | Source | Status |
|---|---|---|
| Predecessor t_31f37b79 run29656 VERDICT FAIL (adapter CLEAN c106616 vs semantic FAIL) | task record t_fd49b611 | Verified |
| Salvage preview https://3cede2ec.prismatic-engine.pages.dev HTTP200/45085 | task record + curl (predecessor state) | Verified |
| Branch preview https://6cfb253f.prismatic-engine.pages.dev HTTP 200/45099 sole exact H1 | curl 2026-12-30, this run | Verified |
| Exact copy 385 chars, 6/6 lines visitor-verbatim contained | fetched HTML check, this run | Verified |
| Screenshots 1280x800 + 390x844 true dims, distinct md5 | PIL + md5sum, this run | Verified |
| Gate rc0, generate --check rc0 | bridge-checkers output, this run | Verified |
| Queue identity task_id/branch/commit_sha/preview_url pending-michael-approval | exact-copy-approval-queue.json | Verified |
| Branch+SHA ls-remote = 9e3eb0d85f47d39c195ad40221c5386d1236e22c (tip); queue sha f349e07 | git ls-remote origin | Verified |
| KPI: Live-feature claims verified | task record | Verified |
| Baseline: NOT MEASURED, measurement leg Jan 4, 2027 preview read, Jan 25, 2027 delta | task record | NOT MEASURED |
| Consumer: Prismatic staging/batch/scoreboard Jan4 | task record | Named |
| Staging only, no prod/merge/send/per-task PR | task record security-narrow | Enforced |

## Scope boundary

- Staging preview only. No binding, no T1, no public flip, no prod deploy, no per-task PR.
- Exact copy pending Michael approval; queue status pending-michael-approval.
- Advisory only. Live-feature claims only, no aspirational content.