---
last_verified: 2026-12-16
---

# Inference Server Lifecycle

This page follows one `InferenceServer` and one `Deployment` through the controller manager: what is created, in what order, how the model gets loaded, which status values you will see, and what happens on update and delete. It describes the stock Triton backend and the OSS plugins.

For the high-level picture, rollout stages, health gates and rollout settings, see the [Serving overview](./index.md). To replace a piece of this machinery, see [Integrate with Your Custom Backend](./integrate-custom-backend.md) and [Extend the Deployment and Inference Server Controllers](./extend-controller-plugins.md).

## Resources and the objects they own

Both kinds are in API group `michelangelo.api/v2`.

| Resource | `kubectl` name | Written by | Reconciled by |
| -------- | -------------- | ---------- | ------------- |
| `InferenceServer` | `inferenceservers` | You or the API server | InferenceServer controller (`go/components/inferenceserver`) |
| `Deployment` | `deployments.michelangelo.api` | You or the API server | Deployment controller (`go/components/deployment`) |

Both controllers run inside the controller manager (`go/cmd/controllermgr`). For an InferenceServer named `<is>` the controllers create the following objects:

| Object | Where | Created by |
| ------ | ----- | ---------- |
| `Deployment` `triton-<is>` and `Service` `<is>-inference-service` | Each cluster in `spec.clusterTargets` | `BackendProvision` |
| `ConfigMap` `<is>-model-config` | Each target cluster | `ModelConfigProvision` |
| `HTTPRoute` `<is>-traffic` | Each target cluster | `TrafficRouteProvision` |
| `HTTPRoute` `<is>-discovery` | Control plane | `DiscoveryRouteProvision` |
| `Service` `<is>-endpoints` and one `EndpointSlice` per cluster | Control plane | `EndpointPublish` |

The Kubernetes `Deployment` named `triton-<is>` is not the Michelangelo AI `Deployment` resource. The first is the pod workload. The second is a request to serve one model revision on an InferenceServer.

## Request path

A request to `/<is>/<deployment>/...` enters the control-plane gateway and takes two hops:

1. The discovery route rewrites `/<is>/<deployment>` to `/cluster/<is>/<deployment>` and sends it to the `<is>-endpoints` Service. That Service has no selector. Its EndpointSlices hold each cluster's gateway address, so traffic fans out across clusters.
2. In the chosen cluster, the traffic route matches `/cluster/<is>/<deployment>`, rewrites it to `/v2/models/<model>`, and sends it to `<is>-inference-service`, which fronts the Triton pods.

The Deployment controller adds and removes the per-deployment rules on both routes. The InferenceServer controller creates the routes with only the server-level default rules. Route names and paths are shared between the controllers in `go/components/inferenceserver/common/routenames/names.go`.

## InferenceServer: creation

### How reconcile works

Each reconcile does the following:

1. Fetch the InferenceServer. If it is not found, log and stop.
2. Pick the creation plugin, or the deletion plugin when `metadata.deletionTimestamp` is set or `spec.decomSpec.decommission` is `true`.
3. Run the plugin's condition actors through the shared condition engine.
4. Derive `status.state` from the resulting conditions, then write the object and its status if anything changed.

The engine walks the actors in order. For each actor it calls `Retrieve`, which reports whether the condition already holds. It calls `Run` on the first actor that does not hold and on no later actor, so one reconcile makes at most one actor's worth of progress. Every actor's condition is still refreshed on each pass.

Controller-level behavior:

| Behavior | Value |
| -------- | ----- |
| Concurrent reconciles | 3 |
| Reconcile timeout | 1 minute |
| Requeue while any condition is not satisfied | 1 minute |
| Requeue when all conditions hold | 10 minutes |
| Errors | Never returned to controller-runtime. The controller records a `ReconciliationError` warning event and returns success, so there is no exponential backoff |

Multi-cluster actors (`BackendProvision`, `ModelConfigProvision`, `Cleanup`) use a rolling helper. It walks `spec.clusterTargets` in order, does the work for the first cluster that is not done, then returns a `False` condition with the code `RollingInProgress`. A server with N clusters therefore needs at least N reconciles per such actor.

### Creation conditions

The creation plugin's actors run in this order. Each one is a condition in `status.conditions`.

| Condition | `Retrieve` is true when | `Run` does |
| --------- | ----------------------- | ---------- |
| `Validation` | `backendType` is registered, `clusterTargets` is non-empty, the rollout-strategy annotation is `rolling` (the default), and `initSpec.servingSpec.image` is valid | Nothing. A validation failure is not retried. Fix the spec |
| `BackendProvision` | Every target cluster reports the server as serving | Calls the backend's `CreateServer` on the next cluster that is not done |
| `EndpointPublish` | Every target has a published EndpointSlice and there are no orphans | Resolves each cluster's gateway address and syncs the `<is>-endpoints` Service and EndpointSlices |
| `DiscoveryRouteProvision` | The discovery `HTTPRoute` exists | Creates it with the default rule `/<is>` |
| `TrafficRouteProvision` | The traffic `HTTPRoute` exists in every target cluster | Creates it with the default rule `/cluster/<is>` |
| `ModelConfigProvision` | The model-config ConfigMap exists in every target cluster | Creates an empty one in the next cluster that is not done |
| `HealthCheck` | The backend reports healthy in every target cluster | Nothing. Also fills `status.clusterStatuses` |

`Validation` also checks the image URI. It must carry an explicit tag or digest, `imagePullPolicy` must be `Always`, `IfNotPresent` or `Never`, and `imagePullSecrets` must not contain empty names.

Condition messages: the actors pass a short code (for example `BackendProvisioningFailed` or `ModelConfigNotFound`) and a detail string. The condition helpers store the first argument in the `message` field and the second in `reason`, so the code appears under `message` and the human-readable detail under `reason`.

### What the Triton backend builds

The only backend registered by the stock controller manager is Triton (`BACKEND_TYPE_TRITON`, `go/components/inferenceserver/backends/triton.go`).

**Pod template.**

- Replicas: `initSpec.numInstances`, or 1 if unset.
- One container named `triton`, started with `--model-control-mode=explicit`, `--model-store=/mnt/models` and `--exit-on-error=true`. Explicit mode means Triton loads and unloads models only when asked through its repository API.
- Ports 8000 (HTTP), 8001 (gRPC) and 8002 (metrics). The Service exposes 80 (to 8000) and 8001.
- CPU, memory and GPU requests equal limits, taken from `initSpec.resourceSpec`. GPUs use `nvidia.com/gpu`.
- Volumes: a `hostPath` at `/var/lib/michelangelo/models/<is>` mounted at `/mnt/models`, and the `<is>-model-config` ConfigMap mounted read-only at `/etc/michelangelo/model-config`. The ConfigMap volume is optional, so the pod can start before the ConfigMap exists.
- Startup and liveness probes call `/v2/health/live`.
- Readiness defaults to `model-aware`: a script inside the container requires every `serving` entry in the model config to be `READY` in Triton's repository index.
- A `preStop` sleep and `--exit-timeout-secs` drain in-flight requests when a pod is replaced.

**Image.** In order: `spec.initSpec.servingSpec.image.uri`, then `inferenceServer.triton.defaultImage` from the controller config, then the built-in default image pinned in the backend.

**State of the Kubernetes Deployment.** `GetServerStatus` returns:

| Backend state | When |
| ------------- | ---- |
| `CREATE_PENDING` | The Kubernetes Deployment or Service does not exist yet |
| `FAILED` | The Deployment's `Progressing` condition is false with reason `ProgressDeadlineExceeded` |
| `SERVING` | `Available` is true and `readyReplicas` is at least the desired replicas |
| `CREATING` | Anything else |

`IsHealthy`, used by `HealthCheck`, is stricter: `Available` must be true and `readyReplicas` must equal `replicas`, so a rolling pod replacement shows as unhealthy.

## How a model gets loaded

The controllers never talk to Triton's repository API to load a model. The path is:

1. The Deployment controller resolves the desired revision to a Model resource and its storage path, then writes an entry to `model-list.json` in the `<is>-model-config` ConfigMap. An entry has `name`, `storage_path`, `deployment_name`, `phase` and, for a canary, `canary_pod`. See [Model Config](./index.md#model-config) for what the phases mean.
2. A **model-sync** process on the node downloads the artifact from object storage into the node's `hostPath` repository and asks Triton to load or unload models so that each replica matches the config for its phase.
3. The controller reads the result back. For each Triton pod it calls Triton's `POST /v2/repository/index` through the Kubernetes API server's pod proxy and classifies the model per replica:

| Triton repository state | Controller view |
| ----------------------- | --------------- |
| `READY` | Ready |
| `LOADING` or `UNLOADING` | Still loading |
| `UNAVAILABLE` with a reason other than `unloaded` | Failed. The reason is reported |
| `UNAVAILABLE` with reason `unloaded`, or no entry | Still loading |

A pod that is not `Running` counts as still loading. A `401` or `403` from the pod proxy is reported as an error, because it means the controller is missing `pods/proxy` access, and is not treated as a model state.

**Where model-sync runs.** The Triton pod template built by the stock backend has a single container. It does not include a model-sync container. The sandbox deploys model-sync as a DaemonSet named `model-sync` (`python/michelangelo/cli/sandbox/resources/model-sync.yaml.tmpl`), one per node, because the model repository is a `hostPath`. Each daemon reconciles only the Triton pods on its own node, re-checks every 60 seconds, and keeps a model that left the desired set for 150 seconds before unloading it. The [Serving overview](./index.md#architecture) calls this component a sidecar. <!-- TODO(maintainers): confirm the intended production topology for model-sync (sidecar vs DaemonSet). The OSS Triton pod template contains no sidecar and the only manifest in the repo is the sandbox DaemonSet. -->

Model-sync decides where a model is loaded. Whether the load succeeded is read back by the controller as shown above, so a failed load surfaces as a rollout failure and not as a tight retry loop in the daemon. After a failed load the daemon retries no more often than every 300 seconds.

## InferenceServer: status and states

### `status.state`

`status.state` is derived from conditions only (`ParseState` in `go/components/inferenceserver/plugins/oss/plugin.go`), in this order:

| Rule | State |
| ---- | ----- |
| `deletionTimestamp` is set | `INFERENCE_SERVER_STATE_DELETING` |
| No conditions yet | `INFERENCE_SERVER_STATE_CREATING` |
| Any condition is `False` | `INFERENCE_SERVER_STATE_FAILED` |
| Any condition is `Unknown` (and none `False`) | `INFERENCE_SERVER_STATE_CREATING` |
| All conditions are `True` | `INFERENCE_SERVER_STATE_SERVING` |

A condition is `False` whenever its `Retrieve` fails, including during normal bring-up. The state can therefore read `FAILED` while the first clusters are still being provisioned, and recovers on its own when the conditions turn `True`. Read the failing condition's `message` and `reason` before treating `FAILED` as terminal. <!-- TODO(maintainers): confirm that FAILED during normal bring-up is intended. ParseState maps any False condition, including the transient RollingInProgress, to FAILED. -->

The proto enum also defines `INITIALIZED`, `CREATE_PENDING`, `DELETE_PENDING` and `DELETED`. The controller does not set `INITIALIZED`, `DELETE_PENDING` or `DELETED`. `CREATE_PENDING` is used only as a per-cluster value inside the backend and does not appear in `status.state`.

Other status fields:

| Field | Meaning |
| ----- | ------- |
| `status.clusterStatuses[]` | Per-cluster `state` (`CREATING` or `SERVING`) and a `message` with the last error. Written by `HealthCheck` |
| `status.observedGeneration` | Generation seen at the last write |
| `status.updateTime` | RFC 3339 time of the last write |
| `status.conditions[]` | One entry per actor of the active plugin, with `type`, `status`, `message`, `reason` and `lastUpdatedTimestamp` |

When the creation plugin is active, only its conditions are kept in `status.conditions`. Switching to the deletion plugin drops the creation conditions and replaces them with the deletion ones.

Events on the InferenceServer: `ReconciliationError` (warning) on any reconcile error, `CreationCompleted` (normal) when the backend aggregate reaches serving, and `CreationFailed` (warning) when it reaches failed.

### Inspecting it

```bash
kubectl get inferenceservers
kubectl describe inferenceserver <is>
kubectl get deployment triton-<is>
kubectl get configmap <is>-model-config -o yaml
```

For failure triage, see [InferenceServer not becoming healthy](../operations/troubleshooting.md#inferenceserver-not-becoming-healthy).

## InferenceServer: update

The InferenceServer controller reconciles on every change and at least every 10 minutes. Two update paths exist.

- **Cluster set.** `EndpointPublish` compares `spec.clusterTargets` against the published EndpointSlices. A new cluster gets a slice and, through the rolling actors, a Triton Deployment, Service, ConfigMap and traffic route. A removed cluster's slice is deleted as an orphan. Resources already created in the removed cluster are not deleted by the creation plugin.
- **Pod template.** `CreateServer` compares a hash of the desired pod template (annotation `inferenceserver.michelangelo.ai/spec-hash`) with the one on the existing Kubernetes Deployment and updates the Deployment when they differ. This is how a changed probe, drain or image setting reaches an existing server. The engine only calls `Run` on `BackendProvision` while that condition is not satisfied, which is when a cluster is not serving. <!-- TODO(maintainers): confirm whether edits to spec.initSpec (replicas, image, resources) on an already-SERVING server are reapplied. BackendProvision.Retrieve is true whenever the backend reports serving, so Run (and CreateServer) is not reached in that case. I found no other caller. -->

The Triton Service is created once and is not updated afterward.

## Deployment lifecycle

### Controller behavior

| Behavior | Value |
| -------- | ----- |
| Trigger | Spec generation changes (`GenerationChangedPredicate`) plus the controller's own requeue |
| Concurrent reconciles | 10 |
| Reconcile timeout | 60 seconds |
| Requeue | 10 seconds |
| Finalizer | `deployments.michelangelo.uber.com/finalizer`, added on first reconcile |
| Plugin | Chosen from `spec.definition.type` and `subType`. With no definition, the `TARGET_TYPE_INFERENCE_SERVER` plugin |

Each reconcile picks exactly one workflow, in this order:

| Condition on the Deployment | Workflow |
| --------------------------- | -------- |
| Deleting, `spec.deletionSpec.deleted` is true, or `desiredRevision` is unset while a current or candidate revision exists | Cleanup |
| Rollout in progress (current and candidate revisions differ, stage not terminal) | Health gate, then rollback if it fails or the desired revision changed, otherwise rollout |
| Stage is `ROLLOUT_FAILED` and the candidate never became current | Rollback |
| `spec.desiredRevision` differs from `status.candidateRevision` and the stage is terminal or initial | Start a new rollout: set the candidate, set the stage to `VALIDATION`, run the rollout plugin |
| Stage is `ROLLOUT_COMPLETE` or `ROLLBACK_COMPLETE` | Steady state (no-op) |

A rollout therefore starts when you change `spec.desiredRevision` on an existing Deployment, or create a Deployment with one. Changing it while a rollout is running starts a rollback of the in-flight candidate. The rollout steps, conditions, gates and settings are in the [Serving overview](./index.md#how-serving-works).

### Placement snapshot

`PlacementPrepared` records the clusters that currently report `SERVING` in the InferenceServer's `status.clusterStatuses`. It stores them, with the backend type, in the Deployment annotations `deployment.michelangelo.ai/target-clusters` and a backend-type annotation. The rest of the rollout, rollback and cleanup work from that snapshot. The live InferenceServer is used only to refresh connection details for clusters already in the snapshot. If no cluster is serving yet, the condition stays `Unknown` with reason `NoClusterServing`, so create the InferenceServer and wait for `SERVING` before expecting a rollout to progress. If the set of serving clusters changes, the condition goes `False` with `ClusterSetChanged` and the snapshot is rewritten.

### `status.stage`

| Stage | Meaning |
| ----- | ------- |
| `VALIDATION` | Set at rollout start. Also reported while `Validated` or `AssetsPrepared` are not true |
| `PLACEMENT` | Reported while any other rollout condition is not true |
| `ROLLOUT_COMPLETE` | The `RolloutCompleted` condition is true |
| `ROLLOUT_FAILED` | The plugin reached a terminal failure during a rollout. The conditions are kept in `status.conditionsSnapshot` |
| `ROLLBACK_IN_PROGRESS`, `ROLLBACK_COMPLETE`, `ROLLBACK_FAILED` | Rollback workflow |
| `CLEAN_UP_IN_PROGRESS`, `CLEAN_UP_COMPLETE`, `CLEAN_UP_FAILED` | Cleanup workflow |

The enum also has `RESOURCE_ACQUISITION`. The OSS plugin's `ParseStage` does not set it, although the [troubleshooting page](../operations/troubleshooting.md#model-not-loading-deployment-stuck-in-asset-preparation) mentions it. Each stage change emits a `StageChange` event, and a plugin that exhausts its attempts emits `EarlyTermination`.

Terminal failure means the engine returned a `False` condition after running its action. A rollout in that state is not retried until the Deployment is updated again.

### `status.state`

After the workflow runs, `GetState` sets `status.state` from the live serving state:

| State | When |
| ----- | ---- |
| `INITIALIZING` | `status.currentRevision` is unset |
| `EMPTY` | No current revision and the stage is `CLEAN_UP_COMPLETE` |
| `INVALID` | The Deployment names no inference server |
| `HEALTHY` | The current revision, or the candidate when it differs, is `READY` on every replica of every target cluster |
| `UNHEALTHY` | Neither is |

## Deletion and cleanup

### Deployment

Deleting a Deployment, setting `spec.deletionSpec.deleted: true`, or clearing `spec.desiredRevision` starts cleanup. The finalizer keeps the object until cleanup finishes. The `CleanupComplete` actor, per target cluster:

1. Removes the Deployment's model entry from the model-config ConfigMap. Model-sync unloads the model after its grace period.
2. Removes the Deployment's rule from the traffic `HTTPRoute`.

Then it removes the Deployment's rule from the discovery route. `Retrieve` checks that the model entry and both rules are gone. If the InferenceServer can no longer be read, cleanup uses the cluster snapshot annotation. When the stage reaches `CLEAN_UP_COMPLETE` or `CLEAN_UP_FAILED`, the controller removes the finalizer. A failed cleanup is not retried.

### InferenceServer

Set `spec.decomSpec.decommission: true`, or delete the object. Either switches the reconcile to the deletion plugin, which runs two actors:

| Order | Condition | Does |
| ----- | --------- | ---- |
| 1 | `RouteCleanup` | Deletes the discovery route in the control plane and the traffic route in each target cluster |
| 2 | `Cleanup` | For each target cluster, in order: deletes the model-config ConfigMap, then the Kubernetes Deployment `triton-<is>` and Service `<is>-inference-service`. Done when the backend can no longer find the server |

The control-plane `<is>-endpoints` Service and its EndpointSlices have the InferenceServer as controller owner, so Kubernetes garbage collection removes them when the object is deleted. The discovery route also carries an owner reference. The deletion plugin does not wait for or delete Deployments that target the server. Clean those up first.

With `decommission: true` the object stays, `status.state` is computed from the deletion conditions, and no decommission-specific state is set. When both deletion conditions are `True`, `ParseState` reports `SERVING`. <!-- TODO(maintainers): confirm this is intended; there is no DECOMMISSIONED/DELETED case in ParseState. -->

:::warning Delete may skip cleanup
The InferenceServer controller declares a finalizer name (`inferenceservers.michelangelo.api/finalizer`) but does not add or remove it. The only finalizer on an InferenceServer is the ingester finalizer, which the API server adds only when metadata storage is enabled (`controllermgr.metadataStorage.enable`, off by default in the Helm chart) and which is removed without waiting for the cleanup actors. Without a finalizer the object disappears at once, the controller then gets `NotFound` and stops, and the objects in the target clusters (`triton-<is>`, the Service, the ConfigMap and the traffic route) are left behind. To be sure cleanup runs, set `decommission: true`, wait for the `RouteCleanup` and `Cleanup` conditions to be `True`, then delete the object. <!-- TODO(maintainers): confirm the intended delete flow for InferenceServer and whether a controller-owned finalizer is planned. -->
:::

## Where configuration lives

| Setting | Where | Notes |
| ------- | ----- | ----- |
| `inferenceServer.gateway.{name,serviceName,serviceNamespace,portName}` | Helm `values.yaml`, rendered into the controller manager ConfigMap | Used for route `parentRefs` and endpoint publishing. An empty `serviceName` makes endpoint publishing fail |
| `inferenceServer.triton.defaultImage` | Helm `values.yaml` | The only Triton key the chart renders |
| `inferenceServer.triton.{readinessProbe,probes,drain}` | Controller manager config (`go/cmd/controllermgr/config/base.yaml`) | Not rendered by the Helm chart template, so a stock chart install uses the defaults |
| `deployment.{rollout,rollback,metricGate}.*` | Controller manager config | Same: not rendered by the chart. Keys are listed under [Rollout Configuration](./index.md#rollout-configuration) |

<!-- TODO(maintainers): confirm whether the chart is meant to expose the triton probe/drain keys and the deployment.* block, or whether operators are expected to supply their own controller manager config. helm/michelangelo/templates/core/controllermgr-configmap.yaml renders only inferenceServer.gateway and inferenceServer.triton.defaultImage. -->

## See also

- [Serving overview](./index.md): architecture, rollout stages, health gates, rollout settings
- [Run Inference on a Local Sandbox](./cluster-setup.md): create an InferenceServer and a Deployment end to end
- [Integrate with Your Custom Backend](./integrate-custom-backend.md): the `Backend`, `ModelConfigProvider` and routing `Manager` interfaces
- [Extend the Deployment and Inference Server Controllers](./extend-controller-plugins.md): replace the controller plugins
- [Troubleshooting](../operations/troubleshooting.md): InferenceServer and model-loading failures
- [gRPC Serving API Reference](../../api-reference/grpc/serving.md): fields of `InferenceServer` and `Deployment`
