---
last_verified: 2026-12-16
sidebar_position: 2
sidebar_label: "Ray Cluster Sizing"
---

# Sizing Ray Clusters

This guide is for ML engineers who set `RayTask` resources and for platform operators who run the node pools those clusters land on. It covers what you can configure in Michelangelo AI, how it reaches the Kubernetes pods, and how to size head and worker nodes for CPU and GPU workloads.

It documents only what Michelangelo AI exposes. For general advice on choosing Ray node shapes, see the [Ray cluster configuration guide](https://docs.ray.io/en/latest/cluster/kubernetes/user-guides/config.html).

## What you can configure

There are two ways to get a Ray cluster, and they differ in how much you control.

| | `RayTask` (pipeline task) | `RayCluster` resource |
|---|---|---|
| Who creates the cluster | The platform, per task run. It is torn down after the task | You, with `ma ray_cluster apply` |
| Sizing fields | Flat fields such as `worker_cpu`, `worker_gpu`, `worker_instances` | A full pod template for the head and for each worker group |
| Worker groups | Exactly one | One or more |
| Min and max workers | Always equal | Independent (`minInstances`, `maxInstances`) |
| Node selectors and tolerations | Not settable | Set in the pod template |
| Ray version | Fixed at `2.3.1` | Honored from `rayVersion` |

For the resource-level mapping from KubeRay manifests, see [Migrate from KubeRay](../../user-guides/migration/migrate-from-kuberay.md).

## Size a RayTask

`RayTask` takes the following fields. Any field you leave unset falls back to a platform default.

| Field | Type | Default | Becomes |
|---|---|---|---|
| `head_cpu` | `int` | `8` | Head container CPU request |
| `head_memory` | `str` | `"32Gi"` | Head container memory request |
| `head_disk` | `str` | `"512Gi"` | Head `ephemeral-storage` request, only when you set a non-default value |
| `head_gpu` | `int` | `0` | Head `nvidia.com/gpu` request and limit |
| `head_object_store_memory` | `int` (bytes) | Ray's default | `--object-store-memory` on the head |
| `worker_cpu` | `int` | `8` | Worker container CPU request |
| `worker_memory` | `str` | `"32Gi"` | Worker container memory request |
| `worker_disk` | `str` | `"512Gi"` | Worker `ephemeral-storage` request, only when you set a non-default value |
| `worker_gpu` | `int` | `0` | Worker `nvidia.com/gpu` request and limit |
| `worker_object_store_memory` | `int` (bytes) | Ray's default | `--object-store-memory` on each worker |
| `worker_instances` | `int` | `1` | Number of workers. `0` gives a head-only cluster |

```python
import michelangelo.uniflow.core as uniflow
from michelangelo.uniflow.plugins.ray import RayTask

@uniflow.task(
    config=RayTask(
        head_cpu=4,
        head_memory="16Gi",
        worker_cpu=8,
        worker_memory="64Gi",
        worker_gpu=1,
        worker_instances=4,
    )
)
def train(data_path: str):
    ...
```

Things that surprise people:

- **Unset fields use the defaults, not zero.** A task that sets only `head_cpu=1` still gets one worker with 8 CPUs and 32Gi of memory. Set `worker_instances=0` if you want a head-only cluster.
- **CPU and GPU counts are whole numbers.** `head_cpu`, `worker_cpu`, `head_gpu`, and `worker_gpu` are converted with `int()`, so fractional values are not supported.
- **Requests, not limits, for CPU and memory.** The generated container sets only `requests` for CPU, memory, and disk. GPUs are set as both request and limit, because Kubernetes requires that for extended resources.
- **The head can run work too.** The generated head does not set `num-cpus` to zero, so Ray can schedule tasks on it. Size it for that.
- **Disk is forwarded only when you change it.** The `512Gi` default never reaches the pod spec. A value you set explicitly does.
- **`gpu_sku` and `zone` do not select nodes.** The Starlark task function accepts `gpu_sku` and `zone`, but they are not `RayTask` fields and the generated cluster spec does not use them.

You can change the defaults for one run by putting `RAY_DEFAULT_*` variables in that run's environment, for example `--environ RAY_DEFAULT_WORKER_MEMORY=64Gi` on `remote-run`, or the `environ` in a pipeline's config. To change one task's resources, set `RAY_OVERRIDE_<FIELD>.<task_path>` the same way, for example `RAY_OVERRIDE_WORKER_CPU.<task_path>`. These are read from the run's environment, not from the workflow worker's, so setting them on the worker has no effect, and there is no Helm value for them.

### Object store memory

Ray carves its object store out of node memory. `head_object_store_memory` and `worker_object_store_memory` are byte counts passed straight through as `ray start --object-store-memory`. Leave them unset unless you have a reason. If you raise them, raise `*_memory` by at least the same amount, because Ray's object store lives in node memory. For what the object store holds and how Ray spills to disk, see the [Ray memory management documentation](https://docs.ray.io/en/latest/ray-core/scheduling/memory-management.html).

## Request GPUs

Set `worker_gpu` to the number of GPUs each worker pod needs. The platform writes `nvidia.com/gpu` into both the requests and limits of the container, which is the resource name the NVIDIA device plugin advertises.

```python
RayTask(
    head_cpu=4,
    head_memory="16Gi",
    worker_cpu=8,
    worker_memory="64Gi",
    worker_gpu=1,
    worker_instances=4,
)
```

Guidance:

- **Keep the head on CPU.** `head_gpu` defaults to `0`. The head coordinates the cluster, and a GPU there idles unless your driver code uses it. Put GPUs on workers.
- **Match Ray Train to the cluster.** If you use `LightningTrainer`, `ScalingConfig(num_workers=N, use_gpu=True)` must fit inside `worker_instances` and `worker_gpu`. A request larger than the cluster makes training wait for resources that never arrive. See [Distributed Training](../../user-guides/train-and-deploy-models/distributed-training.md).
- **One group, one shape.** A `RayTask` cluster has a single worker group, so every worker has the same GPU count. You cannot mix CPU and GPU workers in one `RayTask` cluster. If you need a CPU preprocessing stage and a GPU training stage, use two tasks, each with its own cluster and its own `RayTask` config. [Workflow Patterns](../../user-guides/ml-pipelines/workflow-patterns.md) shows tasks with different `RayTask` settings in one workflow.
- **GPU type.** `RayTask` has no way to ask for a specific GPU model. To target a node pool or GPU model, use the `RayCluster` resource with `nodeSelector` in the pod template.

## Autoscaling

Autoscaling is not available. Michelangelo AI does not enable Ray's in-tree autoscaler on any cluster it creates, and no field exposes it.

What does reach KubeRay:

- Each worker group is written with `replicas` and `minReplicas` set to `minInstances`, and `maxReplicas` set to `maxInstances`.
- For a `RayTask`, `minInstances` and `maxInstances` are both `worker_instances`, so the cluster is fixed size.
- For a `RayCluster` resource you can set a different `maxInstances`. The cluster still starts at `minInstances` and stays there, because nothing turns the autoscaler on.

Size for the peak your task needs. For work that varies in size, split it into separate tasks with different `worker_instances` values rather than relying on a range.

## Use the RayCluster resource for more control

When `RayTask` is too coarse, create the cluster yourself. The head and each worker group take a full Kubernetes `PodTemplateSpec`, so you can set node selectors, tolerations, images, and per-container resources. A sketch of a GPU worker group:

```yaml
apiVersion: michelangelo.api/v2
kind: RayCluster
metadata:
  name: gpu-training
  namespace: my-project
spec:
  user:
    name: your-username
  rayVersion: "2.9.0"
  head:
    rayStartParams:
      dashboard-host: "0.0.0.0"
  workers:
    - nodeType: gpu-workers
      minInstances: 2
      maxInstances: 2
      pod:
        spec:
          nodeSelector:
            example.com/gpu-pool: a100
          containers:
            - name: worker
              resources:
                requests:
                  cpu: "16"
                  memory: 128Gi
                limits:
                  nvidia.com/gpu: 4
```

Notes:

- Apply it with `ma ray_cluster apply --file=...`. See the [CLI reference](../../user-guides/reference/cli.md).
- The node label above is a placeholder. Use whatever label your node pool carries.
- You can list several worker groups, but each generated group is named after the cluster rather than its `nodeType`. See [What does not map yet](../../user-guides/migration/migrate-from-kuberay.md#what-does-not-map-yet) before relying on heterogeneous groups.

## Plan node pools (operators)

Michelangelo AI creates pods. Your compute cluster supplies the nodes. These points affect how you shape the pools.

**Size nodes to fit the defaults.** Without overrides, every `RayTask` pod asks for 8 CPUs and 32Gi of memory. A node pool with smaller nodes leaves those pods `Pending`. A head and a worker each need a node that can hold them.

**GPU taints are handled for you.** When a Ray head or worker pod asks for `nvidia.com/gpu`, the controller adds a toleration for the `nvidia.com/gpu` taint (operator `Exists`, effect `NoSchedule`) if the pod does not already have one. This is what lets pods run on a GPU pool tainted the way the NVIDIA GPU operator taints it. Pods that do not request a GPU get no toleration, so the taint keeps non-GPU work off those nodes.

**Other taints and labels are not added.** If your GPU or CPU pools use a different taint, or if you need to pin pods to a pool with a node selector, the `RayTask` path cannot express that. Use the `RayCluster` resource with a pod template, or taint-free pools for `RayTask` workloads.

**Capacity for the cluster, not per node.** The cluster is created through KubeRay on the compute cluster the scheduler picks. See [Jobs Overview](./index.md) and [Register a Compute Cluster](../setup/register-a-compute-cluster-to-michelangelo-control-plane.md). A `RayTask` with `worker_instances=8` needs room for nine pods at once. The job controller does not gang-schedule nodes, so some pods can start before others are placed. The Uniflow Ray task waits up to 30 minutes for cluster creation.

**Controller load.** For a platform running many Ray clusters at once, the Kubernetes client rate limits for the `rayCluster` controller are the Helm values `controllermgr.controllers.rayCluster.qps` (default `300`) and `controllermgr.controllers.rayCluster.burst` (default `600`).

**Log persistence adds a sidecar.** If you enable `controllermgr.jobs.k8sengine.mapper.logPersistence`, every Ray head and worker pod gets a collector sidecar. Leave headroom on nodes for it. See [KubeRay log-collector sidecar](../helm-chart.md#kuberay-log-collector-sidecar).

**Preemption and spot nodes.** Michelangelo AI has no setting for spot or preemptible capacity. `RayTask` worker pods are created with `restartPolicy: Never`. Plan on non-preemptible nodes for `RayTask` workloads.

## Quick sizing checklist

1. Start with defaults and watch the first run. Check pod CPU and memory in the compute cluster before changing anything.
2. Set `worker_instances` to the parallelism you need. It is fixed for the life of the task.
3. Put GPUs on workers with `worker_gpu`. Leave `head_gpu` at `0`.
4. Make `ScalingConfig` fit inside the cluster.
5. Keep `*_memory` larger than any explicit object store size.
6. Use a `RayCluster` resource if you need node selectors, a specific Ray version, or several worker groups.

## Related pages

- [Distributed Training](../../user-guides/train-and-deploy-models/distributed-training.md): `ScalingConfig` and `LightningTrainerParam`
- [Migrate from KubeRay](../../user-guides/migration/migrate-from-kuberay.md): resource mapping and known gaps
- [Jobs Overview](./index.md): how Ray jobs are scheduled
- [Running Uniflow Pipelines](../../user-guides/ml-pipelines/running-uniflow.md): authoring tasks
