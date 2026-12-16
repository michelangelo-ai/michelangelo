---
sidebar_label: "Template"
sidebar_position: 2
last_verified: 2026-12-16
---

# ADR Template

Copy the block below to `NNNN-short-title.md`, replace the placeholders, and delete the guidance in italics. See the [ADR overview](./index.md) for the full process.

````markdown
---
sidebar_label: "ADR-NNNN Short title"
last_verified: YYYY-MM-DD
---

# ADR-NNNN: Title in the form of a decision

- **Status:** Proposed | Proposed, needs maintainer confirmation | Accepted | Deprecated | Superseded by ADR-NNNN
- **Date:** YYYY-MM-DD (the date this record was written)
- **Deciders:** Who made or confirmed the decision, or "Not recorded"

## Context

*What problem or force led to this decision? State the constraints and the
alternatives that were on the table. Cite evidence: commit SHAs, PR numbers,
file paths.*

## Decision

*State the decision in one or two sentences, in the active voice: "We use X for Y."*

## Consequences

*What gets easier? What gets harder? What does this commit the project to?
List positive and negative consequences.*

## Evidence

*Sources for the claims above: commits, PRs, files, docs.*

## Open questions

*Anything the evidence does not answer, each marked
`<!-- TODO(maintainers): ... -->`. Remove this section when there are none.*
````
