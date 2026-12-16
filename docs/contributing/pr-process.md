---
last_verified: 2026-12-16
---

# PR Process

Contributing to Michelangelo AI follows a standard fork-and-PR workflow. This guide covers everything from branch creation to merge.

## Before You Open a PR

**For small changes** (typos, obvious single-line bug fixes): open a PR directly.

**For larger changes** (new features, API changes, significant refactors): open a GitHub issue first to discuss the approach. This prevents wasted work if the direction needs to change.

Sign the [CLA](#contributor-license-agreement-cla) if you have not already; the `license/cla` check must pass.

Ensure your branch is current before pushing:

```bash
git fetch origin
git rebase origin/main
```

## Contributor License Agreement (CLA)

Before your first contribution can be merged, you must sign the project's Contributor License Agreement (CLA). By signing, you confirm that you authored the content, have the rights to contribute it, and that it may be provided under the project license (see [Legal Notice](https://github.com/michelangelo-ai/michelangelo/blob/main/CONTRIBUTING.md#legal-notice)).

- **When you are asked:** you are prompted when you submit your first contribution. The prompt is tied to the pull request, not to forking or cloning.
- **How to sign:** the CLA is managed by [CLA Assistant](https://cla-assistant.io/michelangelo-ai). Follow the sign-in and signing prompt for your pull request.
- **The check:** every PR shows a `license/cla` status check. It reports "Contributor License Agreement is signed." once you have signed.
- **If the check is pending or failing:** the check is not satisfied until the CLA is signed, so sign it through the link above. Then confirm the status on the PR turns green.

## Branch Naming

Use descriptive, kebab-case branch names with a short prefix indicating the type of change:

| Prefix | Use for |
|--------|---------|
| `feat/` | New features |
| `fix/` | Bug fixes |
| `docs/` | Documentation |
| `refactor/` | Refactors with no behavior change |
| `test/` | Test additions or fixes |

**Examples**: `feat/spark-dynamic-allocation`, `fix/ray-job-timeout`, `docs/mlflow-integration`

## PR Description

A good PR description lets reviewers understand the change without asking questions. GitHub pre-fills the description from the [pull request template](https://github.com/michelangelo-ai/michelangelo/blob/main/.github/pull_request_template.md); fill in every section:

1. **Type** — check the applicable PR types (refactor, feature, bug fix, optimization, documentation)
2. **What changed?** — what does this change do?
3. **Why?** — motivation, or link to the GitHub issue (e.g., `Closes #123`)
4. **How did you test it?** — steps you took to verify the change works
5. **Potential risks** — what could break when this is deployed
6. **Breaking changes** — check every category that applies (API, proto, Helm, config/deployment), or "No breaking changes"
7. **Migration guide** — required if any breaking-change box is checked: step-by-step upgrade instructions with before/after examples
8. **Release notes** and **Documentation changes** — anything notable for the release, and any docs you updated

If you check a breaking-change box, the commit message must also carry a `BREAKING CHANGE:` footer or a `!` suffix (e.g., `feat!:`). See [Commit Messages](https://github.com/michelangelo-ai/michelangelo/blob/main/CONTRIBUTING.md#commit-messages).

## Checks That Must Pass

All of the following must pass before a PR is ready for merge:

```bash
# Go: build, vet, and test
bazel build //go/...
bazel test //go/...

# Python: lint and pre-commit hooks
cd python
poetry run pre-commit run --all-files
poetry run ruff check .
poetry run ruff format --check .
poetry run pytest
```

All CI checks (GitHub Actions) must also be green.

## Review Process

- **At least one approving review** is required before merge
- **Address all comments** — either implement the suggestion or explain why you disagree. Don't leave comments unresolved
- **Re-request review** after addressing feedback — don't assume the reviewer will re-check on their own
- **Resolve conversations** once addressed — use the "Resolve" button rather than just replying

Reviewers will check for:
- Correctness and test coverage
- Adherence to the [error handling patterns](dev/go/error-handling.md) for Go code
- Adherence to [Python coding guidelines](dev/python/mactl/coding_guidelines.md) for Python code
- Documentation for any new user-facing behavior

## Review Timing

:::note Proposal
This section is a proposal. The targets below are placeholders until maintainers confirm them. They are goals, not guarantees.
:::

The project has no documented review-time commitment today. This section sets expectations for contributors and for maintainers.

### What to expect

- **First response:** **Proposed:** a maintainer gives a first response (a review, a question, or a note that the PR is queued) within N business days. <!-- TODO(maintainers): confirm N -->
- **Follow-up reviews:** **Proposed:** after you re-request review, expect a reply within N business days. <!-- TODO(maintainers): confirm N -->
- **Larger changes:** large PRs and PRs that touch APIs, protos, or Helm values can take longer. Splitting them into [stacked PRs](#stacked-prs) speeds up review.
- **Draft PRs:** drafts are not reviewed unless you ask. Mark the PR ready when you want a review.
- **Reviews are not continuous:** maintainers are not on call for reviews. Weekends and public holidays do not count toward the targets. <!-- TODO(maintainers): confirm timezone/coverage wording -->

### Before you ping

1. Check that CI is green and that the `license/cla` check passes. Reviewers usually wait for both.
2. Check that the PR description is complete (see [PR Description](#pr-description)).
3. Check that you re-requested review after your last change.

### When and how to ping

- **When:** **Proposed:** if there is no response after N business days, ping once. <!-- TODO(maintainers): confirm N -->
- **How:** leave one polite comment on the PR. Say what the PR does in one line and whether anything blocks it. Do not open a new PR or issue to get attention.
- **Who:** **Proposed:** mention one maintainer for the area you changed. The repository has a [CODEOWNERS](https://github.com/michelangelo-ai/michelangelo/blob/main/.github/CODEOWNERS) file, but it currently covers only `python/michelangelo/lib/trainer/`, so for other areas ask in the PR or in GitHub Discussions who the right reviewer is. <!-- TODO(maintainers): decide the escalation path (named triage rotation, Discussions, Slack) -->
- **If there is still no response:** **Proposed:** ping again after N more business days, then ask in GitHub Discussions. <!-- TODO(maintainers): confirm N and escalation channel -->

### What maintainers commit to (proposed)

- Review PRs in the order they become ready, with a bias to small PRs from first-time contributors. <!-- TODO(maintainers): confirm -->
- If a PR will not be accepted, say so and explain why, instead of leaving it open.
- Close PRs that have had no author activity for N days after a maintainer comment, with a note that they can be reopened. <!-- TODO(maintainers): confirm N or drop; the Stale Issue Policy covers issues only -->

## Merging

Maintainers merge approved PRs. The repository only allows **squash merges**, which keep `main` history clean with one commit per logical change. The PR title and description become the commit message, so write them accordingly.

Merged branches are deleted automatically.

## Stacked PRs

If your change is large, consider splitting it into sequential PRs where each builds on the previous. Open them in order, set the base branch of PR 2 to PR 1's branch, and update the base to `main` after each merge. This makes review faster and reduces merge conflicts.

## Code Review Guarantee for Approved RFCs

If you are submitting code Pull Requests that implement a formally approved Track 2 RFC, your PR is protected by our **Code Review Guarantee**:

* **Focused Evaluations:** Core maintainers will evaluate your code PR strictly for code quality, architectural adherence, style guides, and test coverage.
* **No Reopened Debates:** Core design, framework choices, and structural layout debates will not be reopened during the code review stage because they were already settled during the RFC design phase.

### Exception: Unavoidable Post-Acceptance Design Blocks

In rare instances where an insurmountable architectural blocker is discovered *during* code implementation (like an unforeseen security risk or an unexpected engine performance degradation), the assigned Shepherd is empowered to pause implementation. The Shepherd will coordinate with the Core Architecture Panel to execute one of three explicit paths:

1. **Minor Amendment:** A quick, documented tweak to the existing RFC text so implementation can safely resume.
2. **Major Withdrawal:** The flaw is critical; the RFC is marked "Withdrawn," code PRs are paused, and a new design cycle must start.
3. **Deferment:** The RFC remains accepted, but implementation is blocked until an underlying platform dependency is resolved elsewhere.
