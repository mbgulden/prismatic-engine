# Prismatic Advisory Receipt Operators

**Status:** Advisory (early access)  
**Last updated:** December 2026

## What Prismatic Does Today

Prismatic is an open-source multi-agent orchestration engine in early access. The engine coordinates multiple agents to work on tasks together, with advisory verdicts and receipts available to operators.

This guide explains how the advisory receipt system works now, and how to think about adoption — without promising features that are not yet shipped.

## Advisory Verdicts and Receipts: Current State

Prismatic currently provides **advisory verdicts**. These are recommendations, not binding decisions. When agents complete work, receipts document what happened.

### The Merge Gate Structure

The merge gate is currently structured as:

1. **CI checks** (automated tests)
2. **Advisory verdicts** (recommendations from agents)
3. **Human review** (final decision authority)

This means automated CI tests run first, advisory verdicts inform the merge decision, and human review remains part of the gate.

**Important:** Advisory verdicts are not binding. They inform decisions but do not replace review.

## T1 System: Inert Until Arming

The T1 system is currently **inert**. It does not activate until Michael invokes arming. 

- T1 capabilities are not available by default
- No automatic actions occur without explicit arming
- Operators should not assume T1 features are live

## What This Means for Your Team

Given the current state of Prismatic, here are suggestions to consider when evaluating early access:

### Proposal 1: Treat advisory verdicts as recommendations only

Your team should not rely on advisory verdicts as final decisions. Use them as inputs to human review.

### Proposal 2: Do not assume binding outcomes

Since verdicts are advisory, plan workflows that expect human decision-making.

### Proposal 3: Wait for arming before T1-dependent work

If your use case depends on T1 capabilities, discuss timing with the team before building on early access features.

### Proposal 4: Plan for CI plus review gates

Current merge gates include CI checks and review. Plan workflows that accommodate both.

These are suggestions for discussion. Your team's needs may differ.

## What Is Not Shipped (Non-Claims)

Prismatic is in early access. The following are **not currently shipped**:

- Binding verdicts (verdicts are advisory only)
- Public release (early access only)
- Features not yet deployed

Verify what is currently live rather than relying on planned features.

## Next Steps for Operators

If you are working with Prismatic early access:

1. **Confirm the current system state** with your team
2. **Verify which features are live** before building on them
3. **Use advisory verdicts as recommendations** not decisions
4. **Discuss T1 arming timing** before building T1-dependent work

This guide reflects the system state as of December 2026. System capabilities evolve. Verify current state before making decisions.

---

**Related documentation:**
- [ADR-0002: Provider-neutral verification receipts](decisions/ADR-0002-provider-neutral-verification-receipts.md)
- [Operational runbook](runbook.md)
- [Documentation control plane](index.md)
