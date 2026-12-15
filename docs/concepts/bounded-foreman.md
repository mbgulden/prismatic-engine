# Bounded foreman decision gate

Status: **ADVISORY** (Chunk 7). The decision gate core ships in
`prismatic/foreman_gate.py` with versioned policy
`spec/foreman_policy_v1.yaml`, default-off and inert. Adapter one, the
night-shift foreman, consults it in advisory (report-only) mode and
logs the decision signal id. Binding mode and the Hermes plugin are
**ROADMAP**: both wait on the owner's decision, taken on adapter-one
agreement evidence. Nothing here claims the gate currently stops work.

## Boundary

Prismatic says **whether**. The harness does.

- In Prismatic: the decision gate only. Given a proposed action and a
  budget, return allow or refuse, with closed-enum reasons and a
  signed signal. Hard-limit checks, scope checks (owner-created work
  only), budget checks. Nothing that runs anything.
- In the adapter: everything that acts on the decision. Reading
  queues, selecting work, dispatching workers, scheduling, reporting.
- Tripwire: any proposed core change that reads a queue, dispatches,
  schedules, retries, or knows a harness/board format is out of scope
  by definition. It belongs in the adapter.

## Decision rules, in order

1. Hard-limit action class or flag (money movement, external
   communication, deletion, credentials, autonomy-tier change):
   refuse `hard_limit`, regardless of budget or provenance.
2. Provenance not owner-created: refuse `not_owner_created`.
3. Scope expansion (new project, priority change): refuse
   `scope_expansion`.
4. Queue empty: refuse `queue_empty`. Stop; never find work.
5. Budget exhausted or uncapped: refuse `budget_exhausted`.
6. Gate unconfigured or disabled (the shipped default): refuse
   `gate_unconfigured` / `gate_disabled`.
7. Otherwise allow, `within_bounds`.

Malformed proposals, unknown action classes, invalid attribution,
invalid policy, and signing failure all refuse. Every decision carries
an Ed25519-signed signal over canonical JSON with the derived dedupe
key from the existing signal identity; tampering with any signed field
fails `verify_decision_signal`.

## Modes

- **Disabled** (shipped): `enabled: false`, `advisory: false`. Inert;
  existing behavior is unchanged.
- **Advisory**: decides and signs, `binding: false`. Adapter one runs
  this way and records agreement or disagreement per decision.
- **Binding**: `enabled: true`, `advisory: false` in a future policy
  version. A later owner decision on the advisory evidence, not part
  of this chunk.

## Claims

| Claim | Class | Evidence |
|---|---|---|
| Pure `decide()` with closed-enum reasons, fail-closed | LIVE | `tests/test_foreman_gate.py` adversarial cases |
| Signed decision signal, tamper fails verification | LIVE | `tests/test_foreman_gate.py` tamper case |
| Default-off policy changes nothing | LIVE | inert-state proof in the Chunk 7 PR |
| Adapter one reports advisory decisions | ADVISORY | night log signal ids after the cron-body step lands |
| Gate stops out-of-bounds work (binding) | ROADMAP | needs owner decision on agreement data |
| Hermes plugin wrapping the core | ROADMAP | planned after adapter-one evidence |
