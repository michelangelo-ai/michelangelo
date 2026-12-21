# Michelangelo AI Governance

> **Status: proposal.** This document is a draft for the maintainers to review. Sections marked **Existing practice** describe what the repository documents today, with links to the source. Sections marked **Proposed** are new. They are not in effect until the maintainers accept them. Open decisions are marked `TODO(maintainers)` in the source of this file and listed in the pull request description.

<!-- TODO(maintainers): Review every "Proposed" section. Remove this status banner and the markers once the maintainers adopt the document. -->

This document describes how the Michelangelo AI project is run: who can make which decisions, how people take on more responsibility, and how large changes are agreed.

Michelangelo AI is an open source project under the [Apache License 2.0](./LICENSE). This repository does not state that the project belongs to a software foundation, and this document does not claim that it does. The structure below borrows common patterns from other open source projects, such as a contributor-to-maintainer ladder and a written voting rule. It is not tied to any foundation's rules.

## Existing practice

These rules are already documented elsewhere. This document does not change them.

| Topic | Where it is documented |
|---|---|
| Code of Conduct and how to report a violation | [CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md) |
| Contributor License Agreement (CLA) | [CONTRIBUTING.md](./CONTRIBUTING.md#legal-notice) and [PR Process](./docs/contributing/pr-process.md#contributor-license-agreement-cla) |
| Pull request workflow: at least one approving review, squash merge, maintainers merge approved PRs | [PR Process](./docs/contributing/pr-process.md#review-process) |
| Two contribution tracks: Track 1 (Maintenance) and Track 2 (Evolution) | [CONTRIBUTING.md](./CONTRIBUTING.md#our-contribution-tracks) |
| RFC process for Track 2 changes | [CONTRIBUTING.md](./CONTRIBUTING.md#working-on-track-2-evolution-the-rfc-process) and the [enhancements repository](https://github.com/michelangelo-ai/enhancements) |
| Code review guarantee for approved RFCs | [PR Process](./docs/contributing/pr-process.md#code-review-guarantee-for-approved-rfcs) |
| Deprecation policy | [CONTRIBUTING.md](./CONTRIBUTING.md#deprecation-policy) |
| Stale issue policy | [Stale Issue Policy](./docs/contributing/stale-issue-policy.md) |
| Security reports | [SECURITY.md](./SECURITY.md) |

### Roles that exist today

- **Contributors.** Anyone who opens an issue, a pull request, or a discussion. Contributors sign the CLA.
- **Maintainers.** The documents above refer to "project maintainers" and "core maintainers". They triage issues, merge approved pull requests, run releases, and act as Shepherds for RFCs. This repository has no `MAINTAINERS` file, so there is no written list of who they are.
- **Code owners.** [`.github/CODEOWNERS`](./.github/CODEOWNERS) currently has one rule, for `python/michelangelo/lib/trainer/`. It is the only path with a named owner group.
- **Shepherd.** A core maintainer assigned to an RFC. The enhancements repository says one is assigned within 3 business days of a proposal.
- **Core Architecture Panel.** [CONTRIBUTING.md](./CONTRIBUTING.md#handling-unexpected-design-blocks) names this group as the body a Shepherd consults when implementation hits a design block. This repository does not say who is on it.

<!-- TODO(maintainers): Confirm whether "core maintainers", "project maintainers", and the "Core Architecture Panel" are the same group or different groups, and where the list of members will live. -->

### How decisions are made today

- **Track 1 changes** (bug fixes, optimizations, tests, docs) are decided in pull requests. One approving review and green CI are required before a maintainer merges.
- **Track 2 changes** (major architectural changes, public API changes, new core modules, substantial new framework dependencies) go through an RFC pull request in the [enhancements repository](https://github.com/michelangelo-ai/enhancements). Its README describes this lifecycle: a Shepherd is assigned, community review happens in the PR, the Shepherd starts a 7-calendar-day Final Comment Period, and the RFC is then merged as Accepted. RFCs do not need unanimous approval. Significant objections from maintainers or affected parties should be resolved before merge.
- **Disputes, code of conduct enforcement, and changes to the project's own rules** have no written process in this repository, other than the enforcement steps in the Code of Conduct.

## Proposed: maintainer ladder

The repository has no written path for becoming a maintainer. This section proposes one.

| Role | Proposed responsibilities | Proposed privileges |
|---|---|---|
| Contributor | Follow the Code of Conduct and the [contributing guide](./docs/contributing/index.md). Sign the CLA. | Open issues, pull requests, and discussions. |
| Reviewer | Review pull requests in one or more areas. Help triage issues. | Listed in `CODEOWNERS` for their areas. Their approving review counts toward the required review for those areas. |
| Maintainer | Everything a reviewer does, plus merge approved pull requests, act as RFC Shepherd, take part in releases, and vote on project decisions. | Merge rights. Vote on project decisions. Listed in `MAINTAINERS.md`. |

<!-- TODO(maintainers): Decide whether to have a separate Reviewer tier or go straight from contributor to maintainer. The repository today only distinguishes contributors, maintainers, and CODEOWNERS entries. -->

<!-- TODO(maintainers): Decide whether "listed in CODEOWNERS" should count as an approving review for branch protection, or whether only maintainers' reviews count. -->

### Becoming a reviewer

A contributor can be nominated by any maintainer, or can ask a maintainer to nominate them. Proposed expectations:

- A sustained record of merged contributions in the area.
- Reviews that are constructive and follow the project's standards.
- Agreement to follow the Code of Conduct.

<!-- TODO(maintainers): Set the minimum track record, for example a number of merged PRs or months of activity. -->

A maintainer proposes the nomination in a pull request that adds the person to `CODEOWNERS`. The nomination is accepted by the rule in [Decision making and voting](#proposed-decision-making-and-voting).

### Becoming a maintainer

A reviewer, or an active contributor, can be nominated by any current maintainer. Proposed expectations:

- A sustained record of high-quality contributions and reviews across more than one area, or deep ownership of one major area.
- Good judgment on design questions and on when to ask for an RFC.
- Constructive, respectful behavior toward other contributors.
- Willingness to take on triage, review, and release duties.

<!-- TODO(maintainers): Decide whether maintainers must come from more than one organization, or whether the project should aim for that. Today the project has no stated policy on organizational diversity among maintainers. -->

The nomination is made by opening a pull request that adds the person to `MAINTAINERS.md`. Existing maintainers vote on the pull request. If it is accepted, a maintainer with admin rights updates repository permissions.

<!-- TODO(maintainers): Name who has admin rights over repository permissions, and whether nomination discussion is public or private. -->

### Maintainers

The current list of maintainers should live in a `MAINTAINERS.md` file at the repository root, with each person's name and GitHub handle.

<!-- TODO(maintainers): Create MAINTAINERS.md with the current maintainers. This document intentionally does not list anyone. -->

## Proposed: emeritus policy

Maintainers who can no longer take part may step down at any time. They move to an **Emeritus** section in `MAINTAINERS.md`. Emeritus maintainers:

- Keep their recognition and are credited for past work.
- Lose merge rights, `CODEOWNERS` entries, and voting rights.
- Can return to active status through a short nomination, without repeating the full track record, if a majority of maintainers agree.

A maintainer who has been inactive for an extended period may be moved to emeritus by the other maintainers. The maintainers should first try to contact the person.

<!-- TODO(maintainers): Set the inactivity period that triggers an emeritus review (for example 6 or 12 months) and define "inactive" (no reviews, no merged PRs, no votes). -->

<!-- TODO(maintainers): Define how the maintainers contact an inactive maintainer and how long they wait for a reply before acting. -->

<!-- TODO(maintainers): Decide the threshold to return an emeritus maintainer to active status. -->

## Proposed: decision making and voting

### Default: lazy consensus

Most decisions are made in the open, in pull requests, issues, or GitHub Discussions. A proposal is accepted if, after a reasonable review period, no maintainer objects. Silence is treated as agreement.

<!-- TODO(maintainers): Set the minimum review period for lazy consensus (for example 3 business days). -->

### When a vote is needed

A vote is held when a maintainer asks for one, or when lazy consensus fails. A vote is required for:

- Adding or removing a maintainer.
- Changing this document, the Code of Conduct, or the contribution tracks.
- Releasing the project under a different license.
- Moving the project to a foundation, or changing its ownership or trademark arrangements.
- Any other decision the maintainers agree to put to a vote.

<!-- TODO(maintainers): Confirm the list of decisions that always require a vote. License and trademark changes may also involve legal review that this document cannot decide. -->

### How votes work

- Only active maintainers vote. Each maintainer has one vote.
- Votes are cast in the open on the pull request or issue, as `+1`, `-1`, or `abstain`. Votes about people (adding or removing a maintainer) may be cast in private.
- The vote stays open for a minimum period so that all maintainers can respond.
- A proposal passes when it reaches the threshold below.

| Decision | Proposed threshold | Proposed minimum voting period |
|---|---|---|
| Add a reviewer or maintainer | TODO(maintainers) (for example, two thirds of active maintainers, with no unresolved `-1` that is based on the Code of Conduct) | TODO(maintainers) |
| Remove a maintainer, or move one to emeritus against their wishes | TODO(maintainers) | TODO(maintainers) |
| Change this document or the contribution tracks | TODO(maintainers) | TODO(maintainers) |
| Other project decisions | Simple majority of votes cast | TODO(maintainers) |

<!-- TODO(maintainers): Fill in the thresholds and voting periods in the table above. Also define quorum (how many maintainers must vote for the result to count). -->

<!-- TODO(maintainers): Decide how to handle conflicts of interest, for example when several maintainers are employed by the same organization. Options include a cap on votes per organization. -->

<!-- TODO(maintainers): Decide how to break ties. -->

## Proposed: how governance connects to the RFC process

The RFC process in [CONTRIBUTING.md](./CONTRIBUTING.md#working-on-track-2-evolution-the-rfc-process) and the [enhancements repository](https://github.com/michelangelo-ai/enhancements) stays as it is. This section proposes how it relates to voting.

- An RFC is a Track 2 decision. It is accepted through the RFC lifecycle (Shepherd, review, Final Comment Period, merge), not through a separate governance vote.
- Only maintainers can be Shepherds.
- If maintainers disagree about whether an RFC should be accepted, the Shepherd can call a vote using the rules above. The proposed threshold for this case is listed below.
- Disputes during implementation of an accepted RFC follow the existing steps in [CONTRIBUTING.md](./CONTRIBUTING.md#handling-unexpected-design-blocks): minor amendment, withdrawal, or deferment.
- Changes to the RFC process itself are a vote under the rules in this document.

<!-- TODO(maintainers): Set the threshold for accepting a contested RFC. Today the enhancements README says only that significant objections should be resolved before merge. -->

<!-- TODO(maintainers): Clarify the relationship between the Core Architecture Panel and the maintainers' vote. Does the panel have a veto, an advisory role, or no formal role in votes? -->

<!-- TODO(maintainers): Decide whether the enhancements repository needs its own copy of, or a link to, this document. -->

## Proposed: code of conduct enforcement and disputes

Reports of Code of Conduct violations go to the contact in [CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md#reporting-an-issue). This document does not change that process.

For other disputes, such as a disagreement between maintainers or a contributor who disagrees with a maintainer's decision, the proposal is:

1. Discuss it in the relevant issue or pull request.
2. If it is not resolved, any maintainer can call a vote under the rules above.

<!-- TODO(maintainers): Decide whether there needs to be an escalation path beyond a maintainer vote, and who handles conflicts that involve a maintainer. -->

## Changing this document

Changes to this document are proposed as pull requests and decided by a vote of the maintainers, using the threshold above for "Change this document".
