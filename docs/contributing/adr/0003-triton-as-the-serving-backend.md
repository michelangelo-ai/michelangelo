---
sidebar_label: "ADR-0003 Triton for serving"
sidebar_position: 5
last_verified: 2026-12-16
---

# ADR-0003: Use Triton Inference Server as the serving backend

- **Status:** Proposed, needs maintainer confirmation
- **Date:** 2026-12-16 (record written; the decision dates from November 2025)
- **Deciders:** Not recorded

## Context

Online serving runs through the `InferenceServer` resource, which has a `BackendType`. The repository shows:

- `proto/api/v2/inference_server.proto` defines four backend types: `TRITON`, `LLM_D`, `DYNAMO`, and `TORCHSERVE`.
- Only Triton has an implementation. `NewBackendRegistry` in `go/components/inferenceserver/backends/module.go` registers one backend, `BACKEND_TYPE_TRITON`. The other three enum values appear only in tests and the proto. Correcting an earlier overclaim, `ba42ae19d` (#1928) states that vLLM and SGLang are not managed backends, and that the managed set in the docs should match the enum.
- The `Backend` interface (`go/components/inferenceserver/backends/interface.go`) is written to be framework-neutral ("Triton, vLLM, etc."), and [Integrate a Custom Backend](../../operator-guides/serving/integrate-custom-backend.md) documents how to add one.
- Triton arrived with the first inference-server work: the proto (`67ef1bb16`, 2025-11-13, #535), then "inference server controller with minimal triton plugin" (`a9b33f4ab`, 2025-11-26, #632). The Model Manager has Triton packagers (`TorchTritonPackager` in `f9549baec`, #1373; custom Triton packagers from `0cb6d9896`, #688).
- Later work deepened the Triton integration: a default serving image with torch and transformers "to support custom python triton for model serving" (`0f3ba1686`, #1987), a custom serving image on `InferenceServer` (`01aef463a`, #2114), and a multi-arch build (`64709ac4f`, #2116).
- `82ff30076` (#1999) pinned the Triton base image to `25.01-py3` instead of the newest tag. Its stated reason is that 25.01 is "the Triton version already running in production internally", so it has a production track record.
- The [deploy guide](../../user-guides/train-and-deploy-models/deploy-a-model.md) calls `BACKEND_TYPE_TRITON` "the most common choice for general ML models".

No commit message, doc, or code comment says why Triton was chosen over other serving frameworks.

## Decision

Triton Inference Server is the serving backend that Michelangelo AI implements and ships. Models are packaged in Triton's model-repository format, and the InferenceServer controller deploys and manages Triton pods. The controller sits behind a `Backend` interface and a registry keyed by `BackendType`, so other backends can be added. The proto reserves enum values for LLM-D, Dynamo, and TorchServe, but they have no implementation in this repository.

## Consequences

Positive:

- One supported, tested serving path, with packaging tools, a published serving image, and per-replica readiness gating (`2405221a5`, #2206) built around it.
- The registry and interface keep the door open to other backends without an API change for the enum values already defined.

Negative or constraining:

- Models must be packaged for Triton. Custom Python models use Triton's Python backend (see the [Model Registry guide](../../user-guides/train-and-deploy-models/model-registry-guide.md)).
- The Triton image is a maintained artifact. The default moved from the stock `nvcr.io/nvidia/tritonserver` image to `ghcr.io/michelangelo-ai/triton-serving` because the stock image omits ML framework dependencies (`01aef463a`), and the version pin follows an internal production version (`82ff30076`).
- The proto lists backends that do not work yet. Users who set `BACKEND_TYPE_LLM_D`, `BACKEND_TYPE_DYNAMO`, or `BACKEND_TYPE_TORCHSERVE` get no backend implementation from this repository. <!-- TODO(maintainers): confirm the intended status of these three values (planned, internal-only, or placeholders). -->
- Traffic splitting between model versions is not implemented. Routing is by deployment name (`ba42ae19d`).

## Evidence

- Commits: `67ef1bb16` (#535), `a9b33f4ab` (#632), `f9549baec` (#1373), `0cb6d9896` (#688), `0f3ba1686` (#1987), `82ff30076` (#1999), `01aef463a` (#2114), `64709ac4f` (#2116), `ba42ae19d` (#1928).
- Files: `proto/api/v2/inference_server.proto`, `go/components/inferenceserver/backends/module.go`, `go/components/inferenceserver/backends/interface.go`, `go/components/inferenceserver/backends/triton.go`, `docker/triton-serving.Dockerfile`.
- Docs: [Integrate a Custom Backend](../../operator-guides/serving/integrate-custom-backend.md), [Deploy a Model](../../user-guides/train-and-deploy-models/deploy-a-model.md), [Migrating from KubeRay](../../user-guides/migration/migrate-from-kuberay.md) (says online serving is "a separate Triton-based stack").

## Open questions

<!-- TODO(maintainers): why Triton was chosen over alternatives such as TorchServe, KServe, vLLM, or Ray Serve. The repository records only that Triton runs in production internally (#1999). -->
<!-- TODO(maintainers): the intended status of the LLM-D, Dynamo, and TorchServe backend types. -->
<!-- TODO(maintainers): whether Triton remains the default recommendation once a second backend ships. -->
