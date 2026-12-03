---
last_verified: 2026-09-22
---

# Running Uniflow Pipelines

This guide covers how to run [Uniflow](../../getting-started/glossary.md#uniflow) pipelines locally and remotely.

## What you'll learn

* How to set up your environment for local and remote execution
* The differences between local and remote execution modes
* How to debug workflows and container issues

## Prerequisites

- **A running [sandbox](../../getting-started/glossary.md#sandbox) environment** — Remote execution requires a local Kubernetes cluster. Follow the [Sandbox Setup](../../getting-started/sandbox-setup.md) guide if you haven't done this yet.
- **Python 3.11+ and Poetry installed** — See the [Sandbox Setup prerequisites](../../getting-started/sandbox-setup.md#prerequisites).
- **A Uniflow workflow defined** — See [Getting Started with ML Pipelines](../getting-started/getting-started.md) for a walkthrough of defining tasks and workflows.
- **Docker** — Required for building images used in remote execution.

## Environment setup

Create Python virtual environment and install packages:

```bash
cd $REPO_ROOT/python
poetry install
```

This will create a `.venv` directory if it doesn't already exist. This directory contains a Python virtual environment with all the dependencies installed. You can activate this virtual environment and use it like any other Python virtual environment, or you can run commands via the Poetry CLI, e.g., `poetry run python`, `poetry run pytest`, etc.

## Execution modes

Uniflow supports two primary modes of execution: **Local Execution** and **Remote Execution**. Each is suited for different stages of development and deployment.

### Local Execution

Local execution runs workflows directly in a standard Python environment, making it ideal for rapid iteration and debugging.

#### Pros
- Fast feedback loop for development
- Simple to run and test locally

#### Limitations
- **No caching or retries**: Caching and retries are not supported. Neither is the mechanism that applies your uncommitted working-tree changes on top of a registered revision for remote runs — local mode runs your working tree directly, so it does not apply.
- **No resource constraints**: Configurations for CPU, GPU, memory, and worker instances are ignored.
- **No authentication support**: If your tasks depend on external cloud services (e.g., S3, HDFS, Kubernetes APIs), local mode does not support automatic authentication. Test these interactions in remote environments.

#### Example
```bash
python your_workflow_script.py
```

### Remote Execution

Remote execution deploys workflows to a **Kubernetes** cluster for production-scale workloads, fault tolerance, and reproducibility.

#### Benefits
- Full support for resource constraints (CPU/GPU)
- Caching and retry mechanisms enabled
- Handles large datasets and distributed execution
- Secure cloud access (via service accounts, mounted credentials, etc.)

#### Running a workflow remotely

```bash
PYTHONPATH=. poetry run python ./examples/bert_cola/bert_cola.py remote-run \
  --image docker.io/library/my_image:latest \
  --storage-url s3://<my_bucket_name> \
  --yes
```

Sample Output:

```
Started Workflow Id: examples.bert_cola.bert_cola.train_workflow.97lal
Run Id: 56f90eb2-c570-4926-a1fe-993816cd1baf
```

## Example: BERT-COLA

1. Go to python repo: `cd $REPO_ROOT/python`
2. Install dependencies: `poetry install -E example`
3. See the [BERT-COLA README](https://github.com/michelangelo-ai/michelangelo/tree/main/python/examples/README.md)

### Local runs

```bash
PYTHONPATH=. poetry run python ./examples/bert_cola/bert_cola.py
```

### Remote runs

Install Cadence for command-line interaction with Cadence workflow:
```bash
brew install cadence-workflow
```

Running workflows in remote mode requires a docker container that contains code of the workflow tasks:

1. Build docker image:
   ```bash
   docker build -t examples:latest -f ./examples/Dockerfile .
   ```
   > Note: you may experience an error with poetry installed via brew. Uninstall from brew and install with curl, then docker build with `--no-cache`

2. Push images to registry:
   ```bash
   k3d image import examples:latest -c michelangelo-sandbox
   ```

3. Check that the `default` bucket exists. `ma sandbox create` creates it for you, so there is nothing to do unless it is missing:
   - SeaweedFS (the default backend): open the Filer at http://localhost:9090/buckets/default/ (no login).
   - MinIO (`--object-store minio`): open the MinIO Console at http://localhost:9090/browser/default (login: `michelangeloadmin` / `michelangeloadmin`), and create the bucket there if it is missing.

4. Create default domain if not exists:
   ```bash
   cadence --do default d re
   ```

5. Run example:
   ```bash
   PYTHONPATH=. poetry run python ./examples/bert_cola/bert_cola.py remote-run \
     --image docker.io/library/examples:latest \
     --storage-url s3://default \
     --yes
   ```

## Debugging workflows

### See where a run spent its time in MA Studio

This view is for pipeline runs, which you create with `ma pipeline run` (see [Run the registered pipeline](../getting-started/getting-started.md#run-the-registered-pipeline)). A workflow started with `remote-run` isn't a pipeline run, so it doesn't appear in MA Studio. Follow it in the Cadence UI instead (see [Useful URLs](#useful-urls)).

Open the run in MA Studio ([`http://localhost:8090`](../../getting-started/ma-sandbox-ports-and-endpoints.md) in the sandbox) and go to its **Steps** tab. The **Overview** header has a **Flow | Timetable** switch. **Flow** is the default and draws the steps as a graph. **Timetable** shows how long each step took, on one shared timeline.

| Part of the timetable | What it shows |
| :---- | :---- |
| **Task** column | One row per step, with its status icon and name. Sub-steps get their own rows, indented under their parent. |
| Timeline | A bar for each step, positioned from the earliest recorded time in the run. The axis labels are elapsed time since that point, such as `30s` or `1m`. A step that is still running extends to the time the view was last drawn. It doesn't advance on its own, so reload the page to update it. Any other step with only one timestamp, or with a span too short to draw, shows as a marker instead of a bar. A step with no timestamps has no bar. |
| **Duration** column | The step's elapsed time in a short form such as `45s`, `1m 45s` or `2h 5m`. A step that isn't running and has only one timestamp shows `0s`. It shows `—` when the step has neither a start nor an end time. |

Select a row, or focus it and press Enter or Space, to scroll to that step's section on the page. A sub-step's section only exists while its parent step's section is expanded. Otherwise the page scrolls to the parent's section, and you expand it from there.

The switch only appears when at least one step has a start or end time. If the run has none yet, for example when every step is still pending, you see the Flow view alone.

### Useful URLs
- **Cadence** (workflow status): http://localhost:8088/domains/default/workflows
- **Object storage** (SeaweedFS Filer by default): http://localhost:9090/buckets/default/ (with `--object-store minio`, the MinIO Console is at http://localhost:9090/browser/default)
- **Ray Dashboard**: http://localhost:8265

### Accessing Ray Dashboard for failed tasks

1. Set `breakpoint=True` in task to keep Ray cluster running:
   ```python
   @uniflow.task(config=RayTask(
       ...
       breakpoint=True,
   ))
   ```

2. Get the service name:
   ```bash
   kubectl get svc
   ```

3. Port forward to access dashboard:
   ```bash
   kubectl port-forward svc/<service-name> 8265:8265 -n default
   ```

## Debugging container issues

```bash
# Check pod status
kubectl get pods
kubectl get pods -n ray-system
kubectl logs michelangelo-worker
kubectl describe pod michelangelo-worker

# Delete and restart the object store for partial pod failure (SeaweedFS, the default)
kubectl delete pod seaweedfs
kubectl apply -f michelangelo/cli/sandbox/resources/weed-server.yaml
# With --object-store minio, restart MinIO instead
kubectl delete pod minio
kubectl apply -f michelangelo/cli/sandbox/resources/minio.yaml

# Test docker pull
docker pull ghcr.io/michelangelo-ai/worker:latest

# Debug container starting issues
docker images
docker exec -it k3d-michelangelo-sandbox-server-0 crictl images
```

## Next Steps

- **Speed up iteration** — Use [file sync](./file-sync-testing-flow-runbook.md) to test local code changes on remote infrastructure without rebuilding Docker images
- **Cache task results** — Learn how [Uniflow caching and pipeline run resume](./cache-and-pipelinerun-resume-form.md) can speed up repeated runs
- **Run on a schedule** — See [Set Up Triggers](./set-up-triggers.md) to run your pipeline automatically on a cron schedule
- **Register your model** — After a successful training run, follow the [Model Registry Guide](../train-and-deploy-models/model-registry-guide.md) to package and version your model
