---
sidebar_label: "Overview"
sidebar_position: 1
last_verified: 2026-12-16
---

# Architecture Decision Records

An Architecture Decision Record (ADR) is a short document that captures one significant architectural decision: the context, the decision, and its consequences. ADRs explain why the platform looks the way it does, so new contributors do not have to reconstruct the reasoning from code.

## ADRs and RFCs

ADRs and RFCs do different jobs.

- An **RFC** proposes a large change before any code is written. RFCs live in the [Michelangelo Enhancements repository](https://github.com/michelangelo-ai/enhancements). See [CONTRIBUTING.md](https://github.com/michelangelo-ai/michelangelo/blob/main/CONTRIBUTING.md#working-on-track-2-evolution-the-rfc-process).
- An **ADR** records a decision that has been made, including decisions made before the RFC process existed. It lives here, next to the other contributor docs.

## Index

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-0001](./0001-ray-as-primary-compute-runtime.md) | Use Ray, through KubeRay, as the primary distributed compute runtime | Proposed, needs maintainer confirmation |
| [ADR-0002](./0002-workflow-engines-cadence-and-temporal.md) | Support both Cadence and Temporal as workflow engines | Proposed, needs maintainer confirmation |
| [ADR-0003](./0003-triton-as-the-serving-backend.md) | Use Triton Inference Server as the serving backend | Proposed, needs maintainer confirmation |

## Statuses

| Status | Meaning |
|--------|---------|
| Proposed | Written up, not yet confirmed by maintainers. |
| Accepted | Maintainers confirmed the decision. It describes how the platform works. |
| Deprecated | Still true of the code, but no longer recommended for new work. |
| Superseded by ADR-NNNN | Replaced by a later decision. Keep the old record and link to the new one. |

An ADR whose rationale is not documented in the repository uses the status **Proposed, needs maintainer confirmation**. It marks each unconfirmed point with a `TODO(maintainers)` comment in the source.

## Writing a new ADR

1. Copy [the template](./template.md) to `NNNN-short-title.md`, using the next unused number and lowercase kebab-case.
2. Fill in every section. Cite evidence for each claim: commit SHAs, PR numbers, or file paths. Do not state a reason you cannot source.
3. If the reason is not documented, say so and add a `<!-- TODO(maintainers): ... -->` comment.
4. Add the ADR to the index above and open a PR.
5. To change a decision later, write a new ADR and mark the old one **Superseded by ADR-NNNN**. Do not rewrite history in the old record.
