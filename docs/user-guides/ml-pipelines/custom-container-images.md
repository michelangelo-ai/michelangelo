---
sidebar_position: 4.6
sidebar_label: "Custom Container Images"
last_verified: 2026-12-16
---

# Custom Container Images and ImageSpec

This guide is for ML engineers whose tasks need dependencies that the images in the examples don't have. It explains which image a task runs in, how to build one of your own, how to point a run at it, what `ImageSpec` does today, and how to use a custom image in the local sandbox.

Michelangelo AI does not build task images. You build and publish the image, then tell the run its name.

## Which image a task runs in

Every task in a run uses one image. Where the name comes from depends on how you run:

| Run mode | Where the image name comes from |
| --- | --- |
| Local run | No image. Tasks run in your own Python environment. |
| Remote run (`remote-run`) | The required `--image` flag. The CLI stores it as the `UF_TASK_IMAGE` environment variable of the workflow. |
| Pipeline dev run and pipeline run | The `michelangelo/uniflow-image` annotation on the `Pipeline`. |

There is no platform default image. If you register a pipeline without the annotation, the run fails at its `Image Build` step. That step only reads the annotation. It does not build anything. See [Run Lifecycle](../../getting-started/run-lifecycle.md) and [Pipeline Running Modes](./pipeline-running-modes.md).

Both Ray and Spark tasks read the name through the same helper, `get_task_image` in `python/michelangelo/uniflow/commons.star`. The Ray head and worker pods and the Spark driver and executor pods of one task all use that image.

## Build a custom image

### What the image must contain

The task runtime starts containers from your image and runs Uniflow code in them. From the Starlark task definitions in `python/michelangelo/uniflow/`:

- **Python and the Michelangelo AI SDK, with your code under `/app`.** Ray tasks run `python3 -m michelangelo.uniflow.core.run_task`. Spark tasks run `local:///app/michelangelo/uniflow/core/run_task.py`. `PYTHONPATH` defaults to `/app`.
- **Ray, for Ray tasks.** `pyproject.toml` pins `ray[default]` to `>=2.41.0,<2.52.0` on Python 3.9 and `^2.55.1` on Python 3.10 and later.
- **Java and Apache Spark, for Spark tasks.** `pyproject.toml` pins `pyspark` to `4.0.4` on Python 3.9 and `4.2.0` on Python 3.10 and later. The example image installs Spark under `/opt/spark`.
- **Your own libraries and task code.** Task functions are imported by dotted path inside the container, so every module your tasks import must be in the image.

### Start from the example Dockerfile

The repository ships a working image definition at `python/examples/Dockerfile`. It is the best starting point. It:

- starts from `nvidia/cuda:12.8.0-base-ubuntu22.04`
- builds Python 3.11 from source and installs Poetry
- installs OpenJDK 17, Apache Spark 4.2.0, and the Hadoop S3A jars
- copies the contents of `python/` into `/app` and runs `poetry install -E example`
- sets `ENTRYPOINT` to `examples/entrypoint.sh`, which runs a non-Spark command as-is and rewrites Spark role arguments into a `spark-submit` call

`python/examples/Dockerfile.optimized` is a multi-stage variant of the same image. `python/examples/Dockerfile-vllm` is a Python 3.9 image for the vLLM examples.

Copy the Dockerfile, then add your dependencies. For example, to add packages after the base install, append a layer before the `ENTRYPOINT` line:

```dockerfile
RUN python -m pip install --no-cache-dir my-internal-lib==1.4.0
```

Build from the `python/` directory, because the Dockerfile copies the build context into `/app`:

```bash
cd python
docker build -t my-task-image:1.0 -f ./examples/Dockerfile .
```

:::tip
Use a unique tag for every build, such as a version or a git SHA. Reusing `latest` makes it hard to tell which build a run used. When `cache_version` isn't set, the task cache version is derived from the image, so a new image also invalidates cached results. See [Caching and Pipeline Run Resume](./cache-and-pipelinerun-resume-form.md).
:::

If your image doesn't need Spark, you can leave out Java and Spark. Keep the Python, SDK, Ray, and `/app` layout above.

### Push the image

For a real cluster, push the image to a registry the cluster nodes can pull from, then use the full name, for example `registry.example.com/team/my-task-image:1.0`.

```bash
docker tag my-task-image:1.0 registry.example.com/team/my-task-image:1.0
docker push registry.example.com/team/my-task-image:1.0
```

Remember that Spark tasks never pull. See [Image pull policy](#image-pull-policy) for what that means for a real cluster.

## Point a run at the image

### Remote run

Pass the full image name to `--image`:

```bash
PYTHONPATH=. poetry run python ./examples/bert_cola/bert_cola.py remote-run \
  --image registry.example.com/team/my-task-image:1.0 \
  --storage-url s3://my-bucket/workflows \
  --yes
```

### Registered pipeline

Set the `michelangelo/uniflow-image` annotation in the pipeline manifest, then apply it:

```yaml
metadata:
  name: my-pipeline
  namespace: my-project
  annotations:
    michelangelo/uniflow-image: registry.example.com/team/my-task-image:1.0
```

Both `ma pipeline dev-run` and `ma pipeline run` use this annotation. See [Getting Started](../getting-started/getting-started.md#container-image) and [Pipeline Management](./pipeline-management.md).

### A different image for one task

The supported way to give one task its own image today is a per-task environment variable. `get_task_image` looks for `UF_TASK_IMAGE_<task name>` first and falls back to `UF_TASK_IMAGE`. The task name is the task's `alias` if it has one, otherwise the last segment of its dotted path (the function name).

For example, to run only a task named `train` in a different image:

```bash
PYTHONPATH=. poetry run python ./examples/bert_cola/bert_cola.py remote-run \
  --image registry.example.com/team/base:1.0 \
  --environ UF_TASK_IMAGE_train=registry.example.com/team/gpu-train:1.0 \
  --storage-url s3://my-bucket/workflows \
  --yes
```

`--env` is an alias of `--environ`. For `ma pipeline dev-run`, pass `--env UF_TASK_IMAGE_train=...`. The control plane copies the annotation into `UF_TASK_IMAGE` only. It writes a per-task variable itself only when the `Image Build` output has more than one entry, and the open-source `Image Build` step always produces one, so your per-task value is not overwritten.

<!-- TODO(maintainers): the per-task variable is verified from commons.star and executeworkflow.go but was not run end to end. Confirm before merging. -->

## ImageSpec

`ImageSpec` is a dataclass in `michelangelo.uniflow.core.image_spec`, also exported from `michelangelo.uniflow.core`. You pass it to `@uniflow.task(image_spec=...)`.

| Field | Type | Intended meaning |
| --- | --- | --- |
| `container_image` | `Optional[str]` | The image to run the task in. |
| `recipe` | `Optional[str]` | A build recipe or target, for example `bazel://path/to:target`. |

Both fields default to `None`.

### What happens today

When a workflow with `image_spec` is compiled, the task decorator adds `container_image=` and `recipe=` keyword arguments (only for fields that are set) to the call of the task's Starlark factory. Nothing in this repository accepts them:

| Runtime | Accepts `container_image` or `recipe`? |
| --- | --- |
| Ray (`plugins/ray/task.star`, `task()`) | No |
| Spark (`plugins/spark/task.star`, `spark_task()`) | No |
| Scala (`plugins/scala/task.star`, `scala_task()`) | No |
| Go control plane | Doesn't read them. It only reads the `michelangelo/uniflow-image` annotation and `UF_TASK_IMAGE*` variables. |

Starlark rejects keyword arguments a function doesn't declare, so a remote run of a task that sets `image_spec` is expected to fail when the workflow reaches that task. Nothing reads `recipe` at all, and Michelangelo AI has no image build step to run it.

:::warning
Leave `image_spec` unset. To give a task different dependencies, build them into the shared image, or use the per-task variable above. A local run doesn't use images, so `image_spec` has no effect there either.
:::

Two more details:

- `TaskFunction.with_overrides()` has no `image_spec` parameter and returns a task whose `image_spec` is `None`. If you ever use `ImageSpec`, declare the task again with `@task(...)` instead of overriding it.
- The Python docstrings show `ImageSpec` with a `bazel://` recipe. That is an example of the field's intent, not a supported open-source feature.

The SDK reference for the class is at [`uniflow.core.image_spec`](../../api-reference/python-sdk/reference/uniflow/core/image_spec.md). The earlier note in Getting Started says the same thing in one paragraph.

<!-- TODO(maintainers): confirm whether ImageSpec should gain Starlark support or be removed; this guide documents the current behavior only. -->

## Image pull policy

The task runtime decides whether the cluster may pull your image.

| Runtime | Pull policy | How to change it |
| --- | --- | --- |
| Ray head and worker pods | `Never` by default. Read from the `IMAGE_PULL_POLICY` environment variable in `plugins/ray/task.star`. | Set `IMAGE_PULL_POLICY=IfNotPresent` in the run's environment, for example `--environ IMAGE_PULL_POLICY=IfNotPresent`. The BERT examples do this in code. |
| Spark driver and executor pods | `Never`, set in `commons.star` | Not configurable. |

With `Never`, the node must already have the image. This matches the sandbox, which has no registry (see below). On a real cluster, either preload the image on every node that can run the task, or use the Ray `IfNotPresent` setting and a registry the nodes can reach. For Spark tasks you must preload the image.

<!-- TODO(maintainers): confirm how production deployments make images available to nodes when Spark pods never pull. -->

## Use a custom image in the local sandbox

`ma sandbox create` starts a k3d cluster named `michelangelo-sandbox` with one server and one agent. It doesn't create a local image registry. You load images into the cluster nodes with `k3d image import`, and the `Never` policy means the nodes use only what you imported.

1. Build the image on your machine:

   ```bash
   cd python
   docker build -t my-task-image:1.0 -f ./examples/Dockerfile .
   ```

2. Import it into the sandbox:

   ```bash
   k3d image import my-task-image:1.0 -c michelangelo-sandbox
   ```

3. Check that the node has it:

   ```bash
   docker exec k3d-michelangelo-sandbox-server-0 crictl images | grep my-task-image
   ```

4. Run with the fully qualified name. Docker stores an untagged-registry image such as `my-task-image:1.0` as `docker.io/library/my-task-image:1.0`, and the existing guides use that form:

   ```bash
   PYTHONPATH=. poetry run python ./examples/bert_cola/bert_cola.py remote-run \
     --image docker.io/library/my-task-image:1.0 \
     --storage-url s3://default \
     --yes
   ```

For a registered pipeline in the sandbox, use the same name in the annotation. The demo manifests under `python/michelangelo/cli/sandbox/demo/pipeline/` use `ghcr.io/michelangelo-ai/examples:main` and `docker.io/library/examples:latest`.

:::note
The sandbox's own code imports images through `docker save --platform` and then `k3d image import <archive>`. Its comment explains why: when Docker uses the containerd image store, a plain `k3d image import <image>` can exit 0 and import nothing. If step 3 shows no image, save the image for your platform and import the archive instead:

```bash
docker save --platform linux/arm64 -o my-task-image.tar my-task-image:1.0
k3d image import my-task-image.tar -c michelangelo-sandbox
```

Use `linux/amd64` on an Intel machine. Match the platform to your Docker server, which `docker version --format '{{.Server.Os}}/{{.Server.Arch}}'` prints.
:::

Rebuilding with the same tag requires importing again. The nodes keep the old image under that name until you import a new one. A new tag is easier.

For the contributor workflow of building the platform's own service images (API server, controller manager, worker), see [Custom Docker Images for Feature Branches and Sandbox Testing](../../contributing/custom-docker-images.md). That page is not about task images.

## Troubleshooting

Find the failing pod and read its events:

```bash
kubectl get pods
kubectl describe pod <pod-name> | grep -A 10 Events
```

| Symptom | Likely cause and fix |
| --- | --- |
| `ErrImageNeverPull` on a Ray or Spark pod | The pull policy is `Never` and the node doesn't have the image. Import it into the sandbox with `k3d image import`, or preload it on the nodes. Check the exact name, because the name in the pod must match the name on the node. |
| `ErrImagePull`, then `ImagePullBackOff` | Only possible where the policy allows pulling, such as Ray with `IMAGE_PULL_POLICY=IfNotPresent`. The node can't reach the registry, the image or tag doesn't exist, or the registry needs credentials. Test with `docker pull <image>` from a machine on the same network. |
| `Image Build` step fails with `michelangelo/uniflow-image not found in source pipeline annotations` | The pipeline has no image annotation. Add it and apply the pipeline again. |
| The run starts but a task fails with `ModuleNotFoundError` | A dependency or your task module isn't in the image. Rebuild, use a new tag, and run again. For quick code-only changes, try [File Sync](./file-sync-testing-flow-runbook.md). |
| `exec format error`, or a Go or Python runtime fault at start | The image architecture doesn't match the node. Rebuild with `--platform` for the node architecture. `kubectl get nodes -o jsonpath='{.items[*].status.nodeInfo.architecture}'` shows it. |
| `failed to get task image` in the workflow | Neither `UF_TASK_IMAGE` nor `UF_TASK_IMAGE_<task>` is set. Pass `--image` on a remote run, or set the annotation. |
| A task fails right after you added `image_spec` | See [What happens today](#what-happens-today). Remove `image_spec`. |
| Imported image, but the old code runs | The node still has the earlier image under the same tag. Import under a new tag. |

For general sandbox image-pull problems with the platform's own pods, see [Sandbox Setup](../../getting-started/sandbox-setup.md#pods-stuck-in-imagepullbackoff-or-errimagepull).

## Next steps

- [Getting Started](../getting-started/getting-started.md): build and run your first pipeline.
- [Spark Tasks](./spark-tasks.md): Spark image requirements and the sandbox flow.
- [Pipeline Running Modes](./pipeline-running-modes.md): when to use remote run, dev run, and pipeline run.
- [File Sync](./file-sync-testing-flow-runbook.md): test code changes without rebuilding an image.
