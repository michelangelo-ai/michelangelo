---
sidebar_label: "ADR-0002 Cadence and Temporal"
sidebar_position: 4
last_verified: 2026-12-16
---

# ADR-0002: Support both Cadence and Temporal as workflow engines

- **Status:** Proposed, needs maintainer confirmation
- **Date:** 2026-12-16 (record written; the decision dates from January to May 2025)
- **Deciders:** Not recorded

:::note
This record was requested as "Temporal over Cadence". The code does not support that reading. Michelangelo AI supports **both** engines, and **Cadence is the default** in the Helm chart and the sandbox. This ADR records what the repository shows.
:::

## Context

Uniflow pipelines compile to Starlark and run as durable workflows in a workflow engine. The history in the repository:

- `42e437b71` (2025-01-31, #78) imported the Cadence `starlark-worker`. It added a Starlark module to the Go worker and a Ray plugin.
- `14b7beb20` (2025-04-22, #147), "Use agnostic starlar-worker to support Temporal", bumped `github.com/cadence-workflow/starlark-worker` from v1.0.0 to v1.0.4 and added the Temporal SDK (`go.temporal.io/sdk`) to `go/go.mod`, so the same Starlark worker can run on Temporal.
- `fe9b7eee5` (2025-05-01, #177), "Add temporal to sandbox setup", added Temporal to the sandbox, including a Temporal worker manifest.
- `a04663e53` (#1162) made Cadence and Temporal optional Helm subcharts.
- Later features were built against both engines: the `workflowclient` package selects an engine from `workflowClient.provider` (`go/base/workflowclient/module.go`, where `Temporal` selects Temporal and any other value selects Cadence), and fixes such as `605964760` (#2126) apply to "Temporal/Cadence".

The commit messages say what changed. None of them records why Temporal support was added or why Cadence is the default.

## Decision

Michelangelo AI supports two workflow engines. One deployment uses one of them.

- The worker selects the engine with `workflow-engine.provider` (`cadence` or `temporal`). The Helm chart sets it from `workflow.engine`, whose default is `cadence` (`helm/michelangelo/values.yaml`). The chart's `templates/validations.yaml` rejects enabling both bundled subcharts ([Helm Chart](../../operator-guides/helm-chart.md)).
- `ma sandbox create` defaults to Cadence. `--workflow temporal` selects Temporal ([Sandbox Setup](../../getting-started/sandbox-setup.md)).
- The sandbox guide calls Cadence "the most-tested path" and the recommended choice for most users, and says the engines are interchangeable from a workflow author's point of view.

## Consequences

Positive:

- Operators can use whichever engine they already run, or install either one through the Helm chart.
- Pipeline authors do not change their code between engines.

Negative or constraining:

- Features are not at parity. Cron trigger catch-up (`spec.catchup`, `#2047`, `0a4329cd6`) needs Temporal. The Cadence client rejects it with "catch-up (spec.catchup) is not supported by the Cadence cron provider" (`go/base/workflowclient/cadenceclient/cadenceclient.go`). The PR description for `#2047` calls Cadence cron "legacy" and lists a "Cadence Schedules adapter" as a later step.
- Both client libraries are carried in `go/go.mod` (`go.uber.org/cadence`, `go.temporal.io/sdk`), and bug fixes often need to be made twice (for example `35ca4fec8` for Cadence start retries and `898d2d87c` for a Temporal schedule race).
- Temporal and Cadence setup differ in small ways that affect operators, such as registering a Temporal namespace in the sandbox (`e7003fcf1`) versus a Cadence domain (`0fb3eb2ab`).

## Evidence

- Commits: `42e437b71` (#78), `14b7beb20` (#147), `fe9b7eee5` (#177), `a04663e53` (#1162), `0a4329cd6` (#2047), `605964760` (#2126).
- Files: `helm/michelangelo/values.yaml` (`workflow.engine: cadence`), `go/base/workflowclient/module.go`, `go/base/workflowclient/cadenceclient/cadenceclient.go`, `go/base/workflowclient/temporalclient/temporalclient.go`, `python/michelangelo/cli/sandbox/sandbox.py`, `go/go.mod`.
- Docs: [Run lifecycle](../../getting-started/run-lifecycle.md) ("Which engine?"), [Sandbox Setup](../../getting-started/sandbox-setup.md), [Helm Chart](../../operator-guides/helm-chart.md), [Glossary: Cadence / Temporal](../../getting-started/glossary.md).

## Open questions

<!-- TODO(maintainers): why Temporal support was added in April 2025 alongside Cadence. No commit message or doc gives the reason. -->
<!-- TODO(maintainers): why Cadence remains the default, beyond the sandbox guide's "most-tested path" remark. -->
<!-- TODO(maintainers): the long-term direction. Is the intent to keep both engines, converge on one, or add Cadence Schedules parity (#2047 lists it as a later step)? -->
