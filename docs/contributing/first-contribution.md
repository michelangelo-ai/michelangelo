---
last_verified: 2026-12-16
sidebar_position: 1
---

# Your First Contribution

This page walks you through your first pull request to Michelangelo AI, from fork to merge. It links to the detailed guides instead of repeating them. If you already know the workflow, the [PR Process](pr-process.md) page is the shorter reference.

Not sure whether your change needs a design proposal first? Read the contribution tracks in [CONTRIBUTING.md](https://github.com/michelangelo-ai/michelangelo/blob/main/CONTRIBUTING.md#our-contribution-tracks). Bug fixes, tests, and docs changes go through the standard pull request flow described here.

## 1. Fork and clone

1. Fork [michelangelo-ai/michelangelo](https://github.com/michelangelo-ai/michelangelo) on GitHub.
2. Clone your fork and add the main repository as `upstream`:

```bash
git clone https://github.com/<your-username>/michelangelo.git
cd michelangelo
git remote add upstream https://github.com/michelangelo-ai/michelangelo.git
```

Later steps use `upstream` for the main repository and `origin` for your fork.

## 2. Set up your environment

You only need the setup for the area you change. Start with the [component map](index.md#component-map) to find the right area.

| You are changing | Directory | Set up with |
|------------------|-----------|-------------|
| Go services (API server, controller manager, worker) | `go/` | [Building from Source](building-michelangelo-ai-from-source.md) and [Go and Bazel Development Setup](dev-environment.md) |
| Python SDK or `ma` CLI | `python/` | [Building from Source: Python Components](building-michelangelo-ai-from-source.md#python-components) and [Python Utilities](dev/python-utilities.md) |
| Web UI | `javascript/` | [UI Architecture: Build and Bundling](dev/ui/index.md#build-and-bundling) |
| Documentation | `docs/`, `website/` | [Documentation Guide](documentation-guide.md) |

For changes that need a running control plane, create the local sandbox. See [Sandbox Setup](../getting-started/sandbox-setup.md).

If you touch Python, install the pre-commit hooks once so lint and format checks run on every commit:

```bash
cd python
poetry install -E dev
poetry run pre-commit install
```

## 3. Find an issue

- Browse [GitHub Issues](https://github.com/michelangelo-ai/michelangelo/issues) labeled [`good first issue`](https://github.com/michelangelo-ai/michelangelo/labels/good%20first%20issue) or [`help wanted`](https://github.com/michelangelo-ai/michelangelo/labels/help%20wanted).
- Comment on the issue to say you plan to work on it. This avoids two people doing the same work.
- If you found a bug or have an idea that is not tracked, open an issue first. Use the bug report or feature request template. Do not report security vulnerabilities in public issues. See [CONTRIBUTING.md](https://github.com/michelangelo-ai/michelangelo/blob/main/CONTRIBUTING.md#how-do-i-submit-a-good-bug-report).
- Typos and obvious one-line fixes do not need an issue. Open the PR directly.

## 4. Create a branch

Branch from the current `main`:

```bash
git fetch upstream
git checkout -b fix/ray-job-timeout upstream/main
```

Use a short kebab-case name with a type prefix: `feat/`, `fix/`, `docs/`, `refactor/`, or `test/`. See [Branch Naming](pr-process.md#branch-naming).

## 5. Make your change and commit

Follow the guide for your change type listed in [Contribution Guides by Type](index.md#contribution-guides-by-type). Add or update tests. See the [Testing Strategy](testing.md).

Write commit messages and the PR title in [Conventional Commits](https://www.conventionalcommits.org/) format:

```
type(scope): short description
```

- Allowed types: `feat`, `fix`, `docs`, `ci`, `chore`, `refactor`, `test`, `perf`.
- Allowed scopes: `python`, `helm`, `ci`, `npm`, `ui`, `go`. The scope is optional.
- Use the imperative mood, no capital first letter, no trailing period, and keep the subject line to 72 characters or fewer.

Examples: `fix(go): handle nil pipeline spec in scheduler`, `docs: fix broken link in quickstart`.

Full rules, including the `BREAKING CHANGE:` footer, are in [Commit Messages](https://github.com/michelangelo-ai/michelangelo/blob/main/CONTRIBUTING.md#commit-messages).

:::note
No GitHub Actions workflow in this repository checks the PR title or commit format. The convention is still required. Release notes and version bumps are generated from commit messages, and the repository squash-merges, so your PR title becomes the commit message on `main`. See [Merging](pr-process.md#merging).
:::

## 6. Run checks locally

Run the checks for the area you changed before you push. They are the same checks CI runs.

**Go** (from the repository root):

```bash
tools/gazelle
cd go && ../tools/go mod tidy && cd ..
tools/goimports -w go
./tools/bazel test //go/... //proto/... --build_tests_only
cd go && golangci-lint run --new-from-rev=upstream/main ./... && cd ..
```

If you changed protos, also run `tools/gen-proto-go.sh` and `tools/gen-transcoder-services.sh`. Details are in [CI Pipeline Guide: Dirty Check failure](ci.md#dirty-check-failure).

**Python** (from `python/`):

```bash
cd python
poetry run pre-commit run --all-files
poetry run pytest
```

**UI** (from `javascript/`):

```bash
cd javascript
yarn setup
yarn lint
yarn typecheck
yarn format
yarn test
```

**Docs** (from `website/`):

```bash
cd website
bun install --frozen-lockfile
bun run build
```

The docs build catches broken links and invalid markdown. Relative links to other pages must end in `.md`.

## 7. Open the pull request

Rebase on the latest `main`, push to your fork, and open the PR against `michelangelo-ai/michelangelo` `main`:

```bash
git fetch upstream
git rebase upstream/main
git push -u origin fix/ray-job-timeout
```

GitHub pre-fills the description from the [pull request template](https://github.com/michelangelo-ai/michelangelo/blob/main/.github/pull_request_template.md). Fill in every section:

- **What type of PR is this?** Check the types that apply.
- **What changed?** and **Why?** Link the issue with `Closes #123`.
- **How did you test it?** List the commands you ran and what you saw.
- **Potential risks**, **Breaking Changes**, **Release notes**, and **Documentation Changes**.

If you check any breaking-change box other than "No breaking changes", you must also fill in the **Migration guide** section and mark the commit with a `BREAKING CHANGE:` footer or a `!` suffix. See [PR Description](pr-process.md#pr-description).

## 8. Sign the CLA

You are asked to sign the Contributor License Agreement when you open your first PR. It is managed by [CLA Assistant](https://cla-assistant.io/michelangelo-ai). Every PR shows a `license/cla` status check. It passes once you have signed. A pending or failing `license/cla` check means you have not signed yet. See [Contributor License Agreement](pr-process.md#contributor-license-agreement-cla).

## 9. Watch the CI checks

CI is path-filtered. Only the workflows that match the files you changed run. The **Bazel Test** workflow (jobs `bazel-build`, `python-build`, and `dirty-check`) runs on any PR that changes files outside `docs/`, `website/`, and `javascript/`.

| If you changed | Checks that run on the PR |
|----------------|---------------------------|
| `go/` or `proto/` | Bazel Test, Go Lint & TODO Tracking, Go Coverage, API Surface Check |
| `python/` | Bazel Test, Python Ruff Lint & Format, Python Coverage Check |
| `javascript/` | UI Quality Checks (lint, typecheck, format, unit tests), JavaScript Coverage |
| `helm/` | Bazel Test, Helm lint, API Surface Check |
| `docs/` or `website/` | Docs Check |

The API Surface Check jobs are labeled advisory, and the Codecov configuration marks coverage as informational. For the exact triggers and the full list, see the [CI Pipeline Guide](ci.md) and the files in `.github/workflows/`.

The `license/cla` check shows on every PR.

To read a failure:

1. Open the **Checks** tab on the PR and click the failed job.
2. Find the first `FAILED` or `ERROR` line in the log. Go Lint and Python Lint also post their output as a PR comment.
3. Reproduce it locally with the matching command from step 6. The [CI Pipeline Guide](ci.md#reading-ci-failures) lists the cause and fix for each common failure.
4. Commit the fix and push. CI re-runs automatically. If a failure looks unrelated to your change, use **Re-run failed jobs** from the same page.

Do not use `[skip ci]` on PRs that target `main`.

:::note
The nightly integration tests run against `main` after the Nightly Build. They do not run on pull requests.
:::

## 10. Respond to review

- At least one approving review is required before merge.
- Address every comment: make the change, or explain why you disagree.
- Push fixes as new commits. Re-request review when you are ready, and resolve conversations you have addressed.
- Keep your branch current with `upstream/main` if reviewers ask you to rebase.

Reviewers check correctness, test coverage, and the coding guidelines for the language. See [Review Process](pr-process.md#review-process).

## 11. Merge

A maintainer merges your approved PR with a squash merge. Merged branches are deleted automatically. After the merge, you can delete your local branch and sync your fork:

```bash
git checkout main
git pull upstream main
git branch -d fix/ray-job-timeout
```

## Getting help

Ask in [GitHub Discussions](https://github.com/michelangelo-ai/michelangelo/discussions). Do not file an issue to ask a question.
