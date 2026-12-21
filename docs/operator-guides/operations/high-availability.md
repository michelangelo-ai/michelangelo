---
last_verified: 2026-12-16
sidebar_position: 4
sidebar_label: "High Availability"
---

# High Availability Configuration

This guide is for platform operators who want to run the Michelangelo AI control plane with more than one replica of each component. It covers what the Helm chart (`helm/michelangelo`) supports today, what it does not, and how to fill the gaps yourself.

**Prerequisites**: A Michelangelo AI control plane installed from the Helm chart. See [Helm chart](../helm-chart.md) and [Platform setup](../setup/platform-setup.md).

:::warning
The chart does not make the control plane highly available out of the box. Replica counts for three of the five workloads are fixed at `1` in the templates, the chart ships no `PodDisruptionBudget`, and no workload defines liveness or readiness probes. This guide marks every step that goes beyond what the chart provides.
:::

## What the chart supports

The table below was checked against the templates in `helm/michelangelo/templates/core/` and `values.yaml`.

| Component | Replica count | Leader election | Scheduling values |
|-----------|---------------|-----------------|-------------------|
| `apiserver` | Fixed at `1` in the template. No Helm value. | Not applicable | Global `nodeSelector`, `tolerations`, `affinity` |
| `controllermgr` | Fixed at `1` in the template. No Helm value. | `controllermgr.leaderElection` (default `false`) | Global `nodeSelector`, `tolerations`, `affinity` |
| `worker` | `worker.replicas` (default `1`) | Not applicable | Global `nodeSelector`, `tolerations`, `affinity` |
| `envoy` | Fixed at `1` in the template. No Helm value. | Not applicable | Global `nodeSelector`, `tolerations`, `affinity` |
| `ui` | Fixed at `1` in the template. No Helm value. | Not applicable | Global `nodeSelector`, `tolerations`, `affinity` |

Other facts about the chart:

- **Only `worker.replicas` is configurable.** `apiserver`, `controllermgr`, `envoy`, and `ui` are rendered with `replicas: 1`.
- **Scheduling values are global.** `nodeSelector`, `tolerations`, and `affinity` apply to every Pod in the release. There are no per-component overrides.
- **There is no `topologySpreadConstraints` value.** The templates do not render it.
- **There is no `PodDisruptionBudget` template** and no HorizontalPodAutoscaler template.
- **No Deployment defines `livenessProbe` or `readinessProbe`.** Kubernetes treats a container as ready as soon as it starts. During a rolling update, a new replica can receive traffic before it can serve it.
- **Deployments use the Kubernetes default rolling-update strategy.** The templates do not set `strategy`.

## Controller manager and leader election

The controller manager runs every Michelangelo AI controller in one process. It is built on `controller-runtime`.

### What the code does

In `go/controllermgr/module.go`, the manager is created with two leader-election options taken from configuration: `LeaderElection` and `LeaderElectionID`. The code sets no other leader-election option (for example, lease namespace or lease timings), so `controller-runtime` defaults apply to those.

With leader election on, every replica starts, but only the elected leader runs the controllers. Some background tasks are registered as leader-only runnables (for example, the cluster status monitor in `go/components/jobs/cluster/controller.go`).

### Enable it

Set these values (see `controllermgr` in `values.yaml`):

```yaml
controllermgr:
  leaderElection: true
  leaderElectionID: decaf1259.michelangelo.uber.com   # chart default
```

The chart writes both values into the controller manager ConfigMap as `controllermgr.leaderElection` and `controllermgr.leaderElectionID`.

| Value | Default | Notes |
|-------|---------|-------|
| `controllermgr.leaderElection` | `false` | The chart comment says it is off to match the source sandbox YAML. |
| `controllermgr.leaderElectionID` | `decaf1259.michelangelo.uber.com` | Name of the lease. Use a different ID for each independent control plane that shares a lease namespace. |

The controller manager ServiceAccount already has permission to manage `coordination.k8s.io` `leases`. The chart grants it both in the cluster-wide ClusterRole and in the per-namespace Roles created when `controllermgr.watchNamespace` is set. No extra RBAC is needed.

### Run more than one replica

The chart fixes `controllermgr` at one replica. To run more, you must change the replica count outside the chart (see [Changing replica counts](#changing-replica-counts)).

:::danger
Do not run more than one controller manager replica with `controllermgr.leaderElection: false`. Every replica would then reconcile the same objects at the same time. Turn leader election on first, then add replicas.
:::

Leader election gives you failover, not more throughput. Only the leader does reconciliation work. The other replicas wait for the lease.

## API server

The API server is the gRPC front end for the Michelangelo AI API.

What the source shows:

- State lives outside the process. API resources are stored as CRD objects in the Kubernetes API (etcd). When `apiserver.metadataStorage.enable` is `true`, metadata also goes to the database in `metadataStorage`.
- Authorization results are cached in memory per Pod (`apiserver.auth` `sarCache` TTLs, when `k8s-rbac` auth is on). Replicas do not share this cache. That affects latency, not correctness.
- Each Pod runs two init containers on start: `wait-for-metadata-storage` and `schema-init`. The schema file uses `CREATE ... IF NOT EXISTS`, so replicas starting together can apply it safely.
- Each Pod runs CRD sync at startup (`apiserver.crdSync.enableUpdate`, default `true`). The code retries Kubernetes calls (`k8sMaxRetries = 3`). <!-- TODO(maintainers): confirm that several apiserver replicas starting at once is safe for CRD sync. The sync code retries but this was not tested. -->

The `apiserver` Service is a standard Kubernetes Service of the type in `apiserver.service.type`. Clients that hold long-lived gRPC connections stay on the replica they first connected to. New replicas do not take over existing connections until clients reconnect.

The chart fixes the Deployment at one replica. Scale it with the methods in [Changing replica counts](#changing-replica-counts).

## Worker

The worker connects to the workflow engine (Cadence or Temporal) and runs pipeline-run workflows.

- `worker.replicas` is the only replica value in the chart. Its comment in `values.yaml` says workers are stateless and that runs are distributed by the workflow engine task list.
- Set it to `2` or more for availability and throughput:

  ```yaml
  worker:
    replicas: 3
  ```

- Task lists come from `workflow.taskLists`. All replicas of one release poll the same lists.

Workflow state is held by the workflow engine, not by the worker. If a worker Pod is lost, the engine's persistence layer still has the workflow history. The availability of in-flight runs therefore depends on the workflow engine (see [Dependencies](#dependencies)).

## Envoy and UI

`envoy` and `ui` are fixed at one replica each. Envoy fronts the API for external clients. With one replica, a Pod restart or node drain interrupts external API and UI access until the new Pod starts. Scale both outside the chart if you need them highly available. <!-- TODO(maintainers): confirm that envoy and ui are safe to run with multiple replicas. The templates have no per-replica state, but this was not tested. -->

## Changing replica counts

For `apiserver`, `controllermgr`, `envoy`, and `ui`, the chart has no value to set. These options are **not provided by the chart**.

**Option 1: `kubectl scale`.** Quick, but outside the Helm release.

```bash
kubectl -n <release-namespace> scale deployment/<release>-apiserver --replicas=3
```

Deployment names are `<release>-<component>`, for example `michelangelo-apiserver`. Because the chart renders `replicas: 1`, check the replica count after every `helm upgrade`. Do not assume the manual change persists.

**Option 2: a Helm post-renderer.** Use `helm upgrade --post-renderer` with a script (for example, Kustomize) that patches `spec.replicas` on the Deployments. This keeps the change in version control and applies it on every upgrade.

**Option 3: change the chart.** Add a `replicas` value to the template and send a pull request to the chart.

## Spreading replicas across nodes and zones

### Pod anti-affinity (chart-supported)

The global `affinity` value is passed through unchanged to every Deployment's Pod spec. You can use it to spread Pods:

```yaml
affinity:
  podAntiAffinity:
    preferredDuringSchedulingIgnoredDuringExecution:
      - weight: 100
        podAffinityTerm:
          topologyKey: kubernetes.io/hostname
          labelSelector:
            matchLabels:
              app.kubernetes.io/name: michelangelo
              app.kubernetes.io/instance: <release>
```

The labels come from the chart's selector helpers: `app.kubernetes.io/name` is the chart name (`michelangelo`, unless you set `nameOverride`), and `app.kubernetes.io/instance` is the release name. Each Pod also has `app.kubernetes.io/component` set to `apiserver`, `controllermgr`, `worker`, `envoy`, or `ui`.

:::note
Because `affinity` is global, this rule spreads all of the release's Pods apart from each other, not only replicas of the same component. You cannot write a per-component rule through the chart. To keep the rule per component, you would need a post-renderer or a chart change. Prefer `preferredDuring...` over `requiredDuring...`, since a required rule leaves replicas unschedulable when there are fewer nodes than Pods.
:::

To spread across zones, use `topologyKey: topology.kubernetes.io/zone` in the same structure.

### Topology spread constraints (not chart-provided)

The chart does not render `topologySpreadConstraints`. To use them, patch the Deployments with a post-renderer. For example, a Kustomize patch for one component:

```yaml
# Not provided by the chart. Apply with a post-renderer.
apiVersion: apps/v1
kind: Deployment
metadata:
  name: <release>-apiserver
spec:
  template:
    spec:
      topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: topology.kubernetes.io/zone
          whenUnsatisfiable: ScheduleAnyway
          labelSelector:
            matchLabels:
              app.kubernetes.io/name: michelangelo
              app.kubernetes.io/instance: <release>
              app.kubernetes.io/component: apiserver
```

## PodDisruptionBudgets (not chart-provided)

The chart has no `PodDisruptionBudget` template. Without one, a node drain can evict every replica of a component at once.

A PDB only helps when the component has at least two replicas. For a single replica, `minAvailable: 1` blocks voluntary evictions entirely, and a node drain will hang until you delete the Pod or the PDB.

Create PDBs yourself, one per scaled component. Example for the API server:

```yaml
# Not provided by the chart. Apply separately.
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: <release>-apiserver
  namespace: <release-namespace>
spec:
  minAvailable: 1
  selector:
    matchLabels:
      app.kubernetes.io/name: michelangelo
      app.kubernetes.io/instance: <release>
      app.kubernetes.io/component: apiserver
```

Repeat with `app.kubernetes.io/component` set to `controllermgr`, `worker`, `envoy`, or `ui` as needed. These objects are not part of the Helm release, so `helm uninstall` does not remove them.

## Dependencies

The control plane is only as available as the services it depends on. The chart does not install or replicate these in a production configuration. Run them as managed or highly available services.

| Dependency | Chart value | Used by | HA notes |
|------------|-------------|---------|----------|
| Kubernetes API server and etcd | n/a | All components. API resources are CRD objects. | Use a multi-control-plane-node cluster. Leader election leases also depend on it. |
| Metadata database (MySQL or PostgreSQL) | `metadataStorage.*` (`driver`, `host`, `port`, `database`, `existingSecret`) | `apiserver` init containers and runtime, `controllermgr` ingester | The chart takes a single `host`. Point it at an endpoint that handles failover for you, such as a managed multi-AZ database or a proxy. The chart does not deploy the database. |
| Object storage (S3-compatible or GCS) | `objectStorage.*`, `gcsStorage.*` | `controllermgr`, `worker` | Use a durable, multi-AZ service. The chart takes a single `endpoint`. |
| Workflow engine (Cadence or Temporal) | `workflow.engine`, `workflow.endpoint`, `workflow.domain` | `worker`, `apiserver` | Use your own cluster. The bundled `cadence` and `temporal` subcharts are off by default, and the chart comments say to bring your own in production. |

Notes on the workflow engine:

- The chart does not create the Cadence domain or Temporal namespace named in `workflow.domain`. It exists before install. (The optional `temporal-namespace-setup` Job is the exception for Temporal when `temporal.enabled` is set.)
- If you enable the bundled `cadence` or `temporal` subchart, review its own persistence settings in `values.yaml`. They point at MySQL hosts you provide. Replicas for those subcharts are governed by the upstream charts, not by this guide.

## Verify

After you scale and enable leader election:

```bash
# Replicas are ready and spread across nodes
kubectl -n <release-namespace> get pods -l app.kubernetes.io/instance=<release> -o wide

# Exactly one controller manager holds the lease
kubectl -n <release-namespace> get lease decaf1259.michelangelo.uber.com -o jsonpath='{.spec.holderIdentity}{"\n"}'

# PDBs exist and report allowed disruptions
kubectl -n <release-namespace> get pdb
```

<!-- TODO(maintainers): the lease namespace is not set by Michelangelo AI code. Confirm it resolves to the release namespace in your deployment, or use `kubectl get lease -A | grep <leaderElectionID>`. -->

To test failover, delete the leader Pod named in `holderIdentity` and confirm another replica takes the lease.

## Related

- [API Framework](../api-framework.md): architecture of the API server and controller manager
- [Monitoring & Observability](monitoring.md): metrics and alerts for each component
- [Troubleshooting](troubleshooting.md): diagnostic commands
- [Compliance](compliance.md): availability recommendations for regulated deployments
