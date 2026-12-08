---
last_verified: 2026-09-22
---

# Uniflow caching and pipeline run resume

## What you'll learn

* How to configure task-level caching to skip re-execution
* How cache keys are determined
* How to resume a pipeline run from a specific step

## Prerequisites

- **A working remote execution setup** — Caching and resume only apply to remote runs. See [Running Uniflow Pipelines](./running-uniflow.md) to get remote execution working first.
- **Ray or Spark tasks** — Only Ray and Spark tasks support caching. Local execution does not cache results.

## Task caching

For each task in a Uniflow Remote Run, we cache and index the task results after execution. Next time you execute the task, you have the option to skip execution by reusing the cached results.

We support caching the results produced by **Ray or Spark tasks**. The cached result will be available for **28 days** (platform-managed, not user-configurable).

The following is an example of how to configure a Ray task to index and reuse results. The same method can also be applied to a Spark task.

```python
import michelangelo.uniflow.core as uniflow
from michelangelo.uniflow.plugins.ray import RayTask

# Argument
#   cache_enabled: True => Reuse the cache if there is a cache hit
#                  False => Force rerun the step.
#   cache_version: A user defined string including numbers, letters and '-'.
@uniflow.task(
    config=RayTask(
        ....
    ),
    cache_enabled=True,
    cache_version="test-cache-version",
)
def feature_join(...):
    ...
    return results
```

In this configuration, the result of the task `feature_join` will be indexed with the following cache keys:

* **Task function path** -- Users cannot specify this cache key. It is the relative function module path, e.g., `michelangelo.maf.feature_prep.feature_prep`.
* **Hash value of task input metadata** -- Users cannot specify this cache key. It is calculated by the serialized metadata of the task inputs. The task input metadata includes storage location, task data type, etc.
* **User-defined cache_version** -- Users can specify this cache key with a string consisting of numbers, letters, `-` and `_`.

If you leave `cache_version` unset, Uniflow picks one for you. A task uses the first of these that is set:

1. The `CACHE_VERSION_GET_<task name>` environment variable when it looks up a result, and `CACHE_VERSION_PUT_<task name>` when it stores one. For each task that an earlier run in the resume chain ran successfully and stored a result for, [resume](#pipeline-run-resume) sets the lookup variable to the name of the nearest such run: the run you resume from or, if that run was itself resumed, a run before it. A run that skipped the task because of a cache hit does not count. Resume adds no lookup variable for a task with no such run.
2. The `CACHE_VERSION` environment variable. A pipeline run sets it to its own name, whether you start it with `ma pipeline run`, `ma pipeline dev-run` or a trigger, so it reuses another run's results only through resume. With `remote-run`, you can pass it yourself (`--env CACHE_VERSION=...`).
3. A hash of the task image name and tag, for each operation (lookup or store) whose own variable and `CACHE_VERSION` are both unset. Only a `remote-run` gets here, because a pipeline run always sets `CACHE_VERSION`. With [file sync](./file-sync-testing-flow-runbook.md), the hash also covers the content of the synced files, so a run reuses results only from runs that synced the same content.

A `cache_version` that you set on the task takes precedence over all of these.

The image is identified by its name and tag, not by its content. If you rebuild a tag such as `latest` with new code, a `remote-run` can still reuse results from the old build. To avoid this, give each build its own tag, or set a new `cache_version` each time you rebuild.

If `cache_enabled=True`, when executing `feature_join`, we will try to query the cached results with the above cache keys and skip the task if any cached results are hit.

If `cache_enabled=False`, we will force rerun the `feature_join` task and the produced result will be indexed with the cache keys. Note that in this case, any existing cached result with the same cache keys will be overwritten by the new result.

## Pipeline run resume

Uniflow pipeline runs support resume from a specific step. This relies on the Uniflow cache logic.

Resume from a specific step using the `ma` CLI (the `-n` flag specifies your project):

```bash
ma pipeline run -n <namespace> --name <pipeline-name> --resume_from <pipeline-run-name>:<step-name>
```

**Important:** To skip a step during resume, Uniflow requires that the input of the step has not changed.

## Next Steps

- **Run pipelines on a schedule** — See [Set Up Triggers](./set-up-triggers.md) to automate pipeline execution with cron triggers
- **Test changes without rebuilding** — Use [file sync](./file-sync-testing-flow-runbook.md) to iterate faster during development
- **Monitor pipeline runs** — Open MA Studio at `http://localhost:8090/<your-project>` to view run history, step status, and cached results
