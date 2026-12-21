---
sidebar_label: "ADR-0001 Ray as compute runtime"
sidebar_position: 3
last_verified: 2026-12-16
---

# ADR-0001: Use Ray, through KubeRay, as the primary distributed compute runtime

- **Status:** Proposed, needs maintainer confirmation
- **Date:** 2026-12-16 (record written; the decision dates from December 2024 to February 2025)
- **Deciders:** Not recorded

:::note
This record was requested as "the Ray-native migration". The repository has no commit, doc, or comment that describes a migration to Ray from another runtime. Ray CRDs and controllers are in the first commits of the open-source history. This ADR therefore records Ray as the original and primary compute runtime, not a migration. <!-- TODO(maintainers): confirm whether an earlier, non-open-source runtime was migrated to Ray, and if so supply the history. -->
:::

## Context

Michelangelo AI pipeline steps need distributed compute on Kubernetes. What the repository shows about the choices:

- The platform has two compute runtimes, Ray and Spark. Each has a custom resource, a controller, a worker plugin, and a Uniflow task type. See [System Architecture](../../getting-started/architecture.md) and the code in `go/components/ray/`, `go/components/spark/`, `python/michelangelo/uniflow/plugins/ray/`, and `python/michelangelo/uniflow/plugins/spark/`.
- There is no code for plain Kubernetes `Job` resources. Pipeline steps run on Ray or Spark ([System Architecture](../../getting-started/architecture.md)).
- Ray was in the first open-source commits. `a233004a0` (2024-12-17) added the Ray and Spark job CRD protos. `63e376b34` (2024-12-23, #21) added the Ray cluster proto and made `RayJob` "kubeRay compatible". `934bce820` (2024-12-21, #29) moved to KubeRay v1.2.2 "which using v1 spec of Ray".
- The controllers followed in January 2025 (`c636c0fba` RayCluster, `9ca12033b` RayJob), and the worker activities and Starlark plugin in February 2025 (`4d1eeacbb`, `08a38ca30`).

The commit messages describe what was built. None of them states why Ray was chosen over other runtimes, or which alternatives were weighed.

## Decision

Michelangelo AI runs Ray workloads through the KubeRay operator. The control plane accepts its own `RayCluster` and `RayJob` resources (`michelangelo.api/v2`), translates them into `ray.io/v1` resources using the upstream KubeRay Go types, and a scheduler places them on a registered compute cluster. The platform does not replace KubeRay or fork Ray. Ray libraries are used directly: `ray.data.Dataset` is a first-class pipeline IO type, and the bundled Lightning trainer subclasses Ray Train's `TorchTrainer`.

This is documented in [Migrating from KubeRay](../../user-guides/migration/migrate-from-kuberay.md), which describes the indirection as "the point": it enables federated dispatch across compute clusters and lets a Ray cluster be one step in a larger pipeline.

## Consequences

Positive:

- Existing KubeRay installs, Ray versions, and cluster topologies keep working. The resources that land on a compute cluster are ordinary `ray.io/v1` objects ([migrate-from-kuberay.md](../../user-guides/migration/migrate-from-kuberay.md)).
- Ray Data and Ray Train are available to pipeline authors without a wrapper layer.

Negative or constraining:

- Operators must install and run KubeRay themselves. The Helm chart does not bundle it ([Helm Chart](../../operator-guides/helm-chart.md), [migrate-from-kuberay.md](../../user-guides/migration/migrate-from-kuberay.md)).
- No minimum KubeRay version is documented. `go/go.mod` compiles against `github.com/ray-project/kuberay/ray-operator v1.5.0`, and the sandbox installs operator `v1.7.1` ([migrate-from-kuberay.md](../../user-guides/migration/migrate-from-kuberay.md)).
- The control plane's `RayCluster` and `RayJob` shapes differ from KubeRay's (`spec.head` and `spec.workers[]` instead of `headGroupSpec` and `workerGroupSpecs[]`), so manifests need translating.
- `RayService` has no equivalent. Online serving is a separate stack (see [ADR-0003](./0003-triton-as-the-serving-backend.md)).

## Evidence

- Commits: `a233004a0`, `63e376b34` (#21), `934bce820` (#29), `c636c0fba` (#55), `9ca12033b` (#64), `4d1eeacbb` (#89), `08a38ca30` (#90).
- Files: `proto/api/v2/ray_cluster.proto`, `proto/api/v2/ray_job.proto`, `go/components/ray/`, `go/worker/plugins/ray/`, `python/michelangelo/uniflow/plugins/ray/`, `python/michelangelo/lib/trainer/torch/pytorch_lightning/lightning_trainer.py`, `go/go.mod`.
- Docs: [Migrating from KubeRay](../../user-guides/migration/migrate-from-kuberay.md), [System Architecture](../../getting-started/architecture.md).

## Open questions

<!-- TODO(maintainers): why Ray was chosen as the primary runtime, and which alternatives (for example Spark-only, Kubeflow training operators, or plain Kubernetes Jobs) were considered. No commit message or doc records this. -->
<!-- TODO(maintainers): whether any earlier runtime was migrated to Ray, as the "Ray-native migration" title implies. -->
<!-- TODO(maintainers): the minimum supported KubeRay operator version. -->
