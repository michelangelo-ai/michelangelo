---
last_verified: 2026-12-16
sidebar_position: 4
---

# Workflow Engine Tuning for ML Workloads

This guide is for platform operators who run Michelangelo AI on [Cadence](https://cadenceworkflow.io/docs/) or [Temporal](https://docs.temporal.io/) and need to size and tune the workflow layer for long-running ML jobs.

**Prerequisites**: A running control plane with a worker and controller manager. See [Platform Setup](../setup/platform-setup.md) and the [Helm chart guide](../helm-chart.md).

Michelangelo AI uses the workflow engine to run pipeline runs and trigger runs. The controller manager starts workflows. The worker hosts the workflows and activities, including the Ray, Spark, and deployment plugins that Uniflow pipelines call. Most tuning decisions come down to two questions. Which queues does each worker poll, and which timeouts apply to a job that runs for hours or days?

This page separates three kinds of settings:

- **Configurable**: exposed through Helm values or the service config files.
- **Hardcoded**: set in Go code. Changing them means building your own image.
- **Engine-side**: set on the Cadence or Temporal server, outside Michelangelo AI.

## Configurable settings

### Engine connection and task lists

| Helm value | Default | What it controls |
|------------|---------|------------------|
| `workflow.engine` | `cadence` | `cadence` or `temporal`. Any other value fails `helm template`. |
| `workflow.endpoint` | `""` (required) | Frontend `host:port`. Rendered into both `workflow-engine.host` (worker) and `workflowClient.host` (controller manager). |
| `workflow.domain` | `default` | Cadence domain or Temporal namespace. The chart does not create Cadence domains. See [Retention](#retention). |
| `workflow.taskLists` | `default`, `trigger_run`, `pipeline_run` (deprecated), `notification_worker` | One worker is started per entry in each worker pod. |
| `worker.replicas` | `1` | Number of worker pods. |
| `worker.resources` | `{}` | Pod resources. Falls back to the global `resources` if empty. |
| `controllermgr.workflowClient.executionUrlFormat` | `""` | Web UI URL template. Variables: `{{.Domain}}`, `{{.ExecutionID}}`, `{{.RunID}}`. Display only. |
| `notification.taskList` | `notification_worker` | Task list for notification workflows. Empty disables notifications. |

Sources: `helm/michelangelo/values.yaml`, `templates/core/worker-configmap.yaml`, `templates/core/controllermgr-configmap.yaml`, `go/cmd/controllermgr/config/base.yaml`.

Things to know:

- **The controller manager task list is not a Helm value.** The chart writes `workflowClient.taskList: default` into the controller manager config. Pipeline runs use a different queue only when the run's `Project` has the `michelangelo/worker_queue` annotation. See [Run Lifecycle](../../getting-started/run-lifecycle.md).
- **`trigger_run` is hardcoded in the controller.** Cron and backfill trigger workflows always start on `trigger_run` (`go/components/triggerrun/cron_trigger.go`, `backfill_trigger.go`). Keep it in `workflow.taskLists`.
- **A queue with no worker never runs.** If you set `michelangelo/worker_queue` to a new name, add that name to `workflow.taskLists`, or run a worker that polls it. Workflows on an unpolled queue wait until a worker appears.
- **Temporal ignores the per-worker domain.** For Temporal, workers use `workflow-engine.client.domain` as the namespace. The `domain` on each `workers[]` entry only matters for Cadence.
- **TLS is not rendered by the chart.** The Go configs accept `useTLS` under `workflow-engine` and `workflowClient`, but the chart templates do not set it. Supplying it needs a custom config.
- **The chart renders one worker Deployment.** All pods in it poll the same task lists. To split workloads across separate worker pools, you need a separately configured worker Deployment. The chart does not do this.

### Worker concurrency

The worker sets no concurrency options. In `go/worker/workflowfx/module.go`:

- Cadence workers are created with only a metrics scope, logger, data converter, and background activity context.
- Temporal workers are created with only a background activity context.

Poller counts and `MaxConcurrentActivityExecutionSize`-style limits therefore take the SDK defaults for the pinned SDK versions (`go.uber.org/cadence` v1.4.0, `go.temporal.io/sdk` v1.35.0). Michelangelo AI exposes no config or Helm value for them. Changing them requires editing `newCadenceWorker` / `newTemporalWorker` and rebuilding the worker image.

Because one worker object is created for each task list, a default install runs four workers in each pod.

:::note
Worker SDK metrics are not exported by the code reviewed. The Cadence worker uses `tally.NoopScope`. The Temporal worker uses a tally root scope with no reporter attached. Use the engine's own server-side metrics to watch queue backlog. See [Monitoring](./monitoring.md).
:::

### Scaling workers

Workers are stateless. Raise `worker.replicas` to add polling capacity for every task list in the release:

```bash
helm upgrade michelangelo ./helm/michelangelo --reuse-values \
  --set worker.replicas=3
```

Each worker pod makes API calls to the API server, so check API server capacity when you scale. Sensor activities that poll Ray, Spark, and deployment status each call the API server.

Tell whether you need more workers by watching task-queue backlog and schedule-to-start latency in the engine's metrics. Those are engine metrics, not Michelangelo AI metrics. See the engine docs on worker tuning: [Temporal workers](https://docs.temporal.io/workers) and [Cadence topology](https://cadenceworkflow.io/docs/concepts/topology).

## Timeouts and retries for long training jobs

A pipeline run is one workflow. Each Ray or Spark step inside it is a Starlark call that creates the resource, then polls its status through a "sensor" activity.

### Workflow-level timeouts (hardcoded)

| Workflow | Execution timeout | Decision/workflow task timeout | Source |
|----------|-------------------|--------------------------------|--------|
| Pipeline run | **7 days** | 1 minute | `go/components/pipelinerun/actors/executeworkflow.go` |
| Cron trigger | 1 year | 30 seconds | `go/components/triggerrun/cron_trigger.go` |
| Backfill trigger | 1 year | 30 seconds | `go/components/triggerrun/backfill_trigger.go` |
| Notification | 60 hours | 30 seconds | `go/components/pipelinerun/notification/notifier.go` |

:::warning
**A pipeline run that runs longer than 7 days is timed out by the engine.** This applies to the whole run, not to a single step. The value is hardcoded in `StartWorkflow`. There is no Helm value or Pipeline field for it. If your training runs can exceed 7 days, you must change the code and rebuild the controller manager image.
:::

### Step-level polling and timeouts

The Starlark plugins set a retry policy on the sensor activity. The sensor returns a retryable error until the resource is ready, so "waiting" is the engine retrying the activity at a fixed interval.

| Starlark call | User-settable | Poll interval | Overall wait |
|---------------|---------------|---------------|--------------|
| `ray` `create_cluster` | `timeout_seconds` | 10 s, fixed | Wait for the cluster to become ready: `timeout_seconds`; 0 means about 10 years |
| `ray` `create_job` | none | 10 s, fixed | Wait for the job to finish: about 10 years |
| `spark` `create_job` | `timeout_seconds` | n/a | Bounds only the submit call (`DefaultRetryPolicy`, 1 attempt). It does not wait for the job to finish. |
| `spark` `sensor_job` | none | 10 s, fixed | Wait for the job to finish: about 10 years, in a loop of up to 100 sensor activities |
| `pipeline` `run_pipeline` | `timeout_seconds`, `poll_seconds` (default 10) | `poll_seconds` | `timeout_seconds`; 0 means about 10 years |
| `deployment` `wait_for_deployment` | `timeout`, `poll` (default 600 s) | `poll` | `timeout`; 0 means about 10 years |

Sources: `go/worker/plugins/{ray,spark,pipeline,deployment}/starlark_module.go`, `go/worker/plugins/utils/utils.go`.

The "about 10 years" value is `utils.LongTimeout`, a constant meant to mean "no timeout". In practice, the pipeline run's 7-day execution timeout is the real upper bound.

Default retry policies in `go/worker/plugins/utils/utils.go`:

| Policy | Initial interval | Backoff | Expiration | Max attempts |
|--------|------------------|---------|------------|--------------|
| `DefaultSensorRetryPolicy` | 10 s | 1 (fixed) | about 10 years | unlimited |
| `DefaultRetryPolicy` (create calls) | 15 s | 1 (fixed) | 5 minutes | 1 |

Both policies share a list of non-retriable error reasons, including HTTP 400, 401, 403, 404, 405, 502, and several gRPC codes. A Ray cluster that reaches a terminal state returns a non-retriable error, so the step fails immediately instead of polling forever.

Do not rely on a short `poll_seconds` for large fleets. Every poll is an API server call from a worker.

### Heartbeats

The Ray and Spark activities do not record heartbeats. The only heartbeat timeout set in Go code is on the notification activities (1 minute). Ray and Spark training jobs run in Kubernetes. The activity only creates or reads the resource, so a long training job does not hold an activity open. That is why no heartbeat is needed there.

### Other hardcoded activity options

| Where | Setting |
|-------|---------|
| Trigger workflows | Schedule-to-start 30 s, start-to-close 30 s, 5 attempts, 500 ms initial interval, backoff 2.0 (`go/worker/workflows/trigger/cron_trigger_workflows.go`) |
| Trigger sensor retry | 20 s interval, expiration 14 days |
| Notification activities | Schedule-to-start 1 min, start-to-close 30 min, heartbeat 1 min, 3 attempts, interval 1 s to 30 s (`go/worker/workflows/notification/workflows.go`) |
| Buildkite plugin | `timeout_seconds` 1 to 86400, `poll_interval` 1 to 3600, validated in `go/worker/plugins/buildkite/plugin.go` |

<!-- TODO(maintainers): Ray/Spark/pipeline/deployment plugin activities set only a retry policy. Their schedule-to-start and start-to-close defaults come from the starlark-worker library (v1.0.15 in go.mod), whose source was not available when this page was written. -->

The Ray, Spark, pipeline, and deployment plugins set only a retry policy on their activities. Their schedule-to-start and start-to-close timeouts come from the `starlark-worker` library, not from this repository. Check that library's source for the values in your pinned version.

## History size and continue-as-new

There is no use of continue-as-new anywhere in `go/`. Michelangelo AI workflows do not roll over their history.

What this means in practice:

- Sensor polling is done by activity retries, not by a loop that sleeps in the workflow. The engine performs the retries, so polling does not add an event per poll in the Ray readiness and job sensors.
- The Spark `sensor_job` loop is different. It executes up to 100 sensor activities in sequence, and each one adds events.
- Cron trigger workflows use the engine's cron scheduling with a one-year execution timeout.
- How the Starlark interpreter in `starlark-worker` records events for each Starlark call is outside this repository.

If your pipelines have thousands of steps or fan-out, watch history size for those runs in the engine. See the engine docs on event history limits: [Temporal event history](https://docs.temporal.io/workflow-execution/event#event-history).

## Retention

Retention is an engine setting. Michelangelo AI does not set it, except as follows:

- **Temporal**: when `temporal.enabled=true` and `workflow.engine=temporal`, a Helm hook Job registers the namespace with `tctl ... namespace register --retention 7` if it does not exist. If the namespace already exists, the Job leaves it alone. To change retention, use the engine's admin tooling. See `helm/michelangelo/templates/core/temporal-namespace-setup-job.yaml`.
- **Cadence**: the chart never registers a domain. Create it yourself with the retention you want.
- The local sandbox overrides `system.minRetentionDays: 0` for the bundled Cadence. This is for local development only (`helm/michelangelo/values-k3d.yaml`).

Retention affects how long you can open a finished run in the engine UI. The `PipelineRun` resource keeps its own status. Pick retention for debugging needs, such as how long after a failure someone will look at the execution.

## Engine-side settings

These are not set by Michelangelo AI. Check the official docs for the engine and version you run, and do not copy values from other deployments.

- **Frontend and history sizing**: see [Temporal self-hosted guide](https://docs.temporal.io/self-hosted-guide) and the [Cadence documentation](https://cadenceworkflow.io/docs/).
- **Persistence and visibility stores**: the database behind the engine is usually the first bottleneck. The bundled subcharts are for evaluation.
- **Dynamic config / rate limits**: both engines have server-side per-namespace or per-domain limits. Check them if workflow starts or polls are throttled.
- **Strongly consistent queries (Cadence)**: the controller manager's Cadence client queries the `task_progress` handler with strong consistency (`go/base/workflowclient/cadenceclient/cadenceclient.go`). The Cadence server must allow this. Without it, queries fail and `PipelineRun` step and activity details stay empty. The sandbox enables `history.EnableConsistentQuery` and `history.EnableConsistentQueryByDomain` for this reason (`helm/michelangelo/values-k3d.yaml`). Check your server's dynamic config.

## Verification checklist

1. Confirm every task list your projects use is in `workflow.taskLists`, including any `michelangelo/worker_queue` values.
2. Compare your longest expected pipeline run to the 7-day limit.
3. For each Ray or Spark step, set `timeout_seconds` to a value you can explain, so a stuck cluster does not wait indefinitely.
4. After scaling `worker.replicas`, check API server load and engine queue metrics.
5. Confirm retention on the namespace or domain matches how long you need history.

## See also

- [Monitoring & Observability](./monitoring.md)
- [Troubleshooting: Temporal / Cadence connectivity](./troubleshooting.md#temporal--cadence-connectivity-issues)
- [Platform Setup](../setup/platform-setup.md)
- [Helm Chart](../helm-chart.md)
- [Run Lifecycle](../../getting-started/run-lifecycle.md)
