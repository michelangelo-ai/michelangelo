---
sidebar_position: 2.7
sidebar_label: "How a Model Flows Through the Registry"
last_verified: 2026-12-16
---

# How a Model Flows Through the Registry

This page traces one trained model from a pipeline task to a running inference server. It names the SDK calls, the API objects created, where the files land and how a `Deployment` finds the model later. It is a map. Each stop links to the page that covers it in depth.

All paths below are relative to the repository root.

## The short version

1. A `@uniflow.task` calls `push()` with an `AssembledModel`.
2. The model plugin uploads two artifacts, `raw` and `deployable`, to object storage.
3. The plugin calls `register_model()` on a registry client. The built-in `APIRegistryClient` sends a `CreateModel` request to the Michelangelo AI API server.
4. The API server stores a `Model` resource that holds the artifact URIs, kind, labels and a link to the pipeline run.
5. A `Deployment` names that model in `spec.desiredRevision`. Its controller reads the `Model` and tells the inference server to load the `deployable_artifact_uri`.

```text
Task (push)          Storage backend      API server (ModelService)     Deployment controller
    |                      |                        |                            |
    |-- upload raw ------->|                        |                            |
    |-- upload deployable->|                        |                            |
    |-- CreateModel (URIs, kind, labels, pipeline run) ->|                       |
    |<-- Model (spec.revision_id) ----------------------|                        |
    |                                                    |                       |
    |   (later) Deployment.spec.desiredRevision.name = <model name>              |
    |                                                    |<-- Get Model ---------|
    |                                                    |-- deployable URI ---->|
    |                                                    |      sync to inference server
```

## Step 1: The task calls `push()`

`push()` lives in `python/michelangelo/workflow/tasks/pusher/task.py`. For a model, you give it a `PusherPluginConfig` with a `model_plugin` and an `AssembledModel` artifact. The call, its config and its error handling are covered in [Push Models and Artifacts](./push-models-and-artifacts.md#using-push). Packaging the model into the `AssembledModel` comes first. See the [Model Registry Guide](./model-registry-guide.md).

`push()` builds a `ModelPusherPlugin` (`python/michelangelo/workflow/tasks/pusher/plugins/model_plugin.py`). It needs a storage backend and at least one registry client.

## Step 2: Artifacts are uploaded

`ModelPusherPlugin.execute()` resolves the model name. If `ModelPluginConfig.model_name` is `None`, it generates a unique name. Then it uploads:

| Artifact | Storage key | Notes |
| --- | --- | --- |
| Raw model | `models/<model_name>/raw` | Training-format files. |
| Deployable model | `models/<model_name>/deployable` | Loose files under that prefix. If the deployable artifact is a single file, or you set `tar_deployable_package=True` on a directory, the key is `models/<model_name>/deployable/model.tar`. |

The storage key is relative to the storage backend you pass to `push()`. The backend decides the bucket and prefix, and returns a fully qualified URI such as `s3://...`. The deployable upload is skipped when the `AssembledModel` has no `deployable_model`.

:::warning Same name, same keys
The keys contain only the model name. Pushing again under the same `model_name` overwrites the earlier files, even though the registry records a new entry. Use a distinct `model_name` per push if you need old artifacts to stay intact.
:::

Uploads and registration are at-least-once. A failure between the upload and the registration can leave files in storage with no `Model` pointing at them.

## Step 3: The model is registered

After the uploads, the plugin calls `register_model()` on each registry client, passing the two URIs, the description, `kind`, labels, metadata and the source pipeline run. The pipeline run comes from the `MA_PIPELINE_RUN_NAME` and `MA_NAMESPACE` environment variables that the pipeline worker sets in task pods. Outside a pipeline it is `None`.

The built-in client is `APIRegistryClient` (`python/michelangelo/lib/model_manager/registry/api_client.py`). It maps the call onto a `Model` resource (`proto/api/v2/model.proto`):

| `register_model()` argument | Field on the `Model` |
| --- | --- |
| `name` | `metadata.name` |
| client `namespace` (default `default`) | `metadata.namespace` |
| `artifact_uri` | `spec.model_artifact_uri[0]` |
| `deployable_artifact_uri` | `spec.deployable_artifact_uri[0]` |
| `description` | `spec.description` |
| `kind` | `spec.kind`. A missing or unrecognised kind is stored as `MODEL_KIND_CUSTOM`. |
| `labels` | `metadata.labels`. A value that is not a valid Kubernetes label value (over 63 characters, or disallowed characters) is moved into the metadata annotation instead. |
| `metadata` | JSON in the annotation `michelangelo.io/metadata` |
| `source_pipeline_run` | `spec.source_pipeline_run.name` and `.namespace` |
| `schema` | Ignored. `APIRegistryClient` has no schema field to fill. |

The client calls `CreateModel` first. If the model already exists (`ALREADY_EXISTS`), it fetches the current `resourceVersion` and sends `UpdateModel`. A concurrent write (`FAILED_PRECONDITION`) retries the whole sequence, up to 3 attempts.

The `ModelService` API server hook (`go/components/model/apihook/apihook.go`) runs on create and update. It rejects descriptions longer than 768 characters. It also sets the environment label: the operator's default if one is configured, then the source `PipelineRun`'s label if that run exists and has one.

## Step 4: Where the `Model` lives

`Model` is declared an immutable kind in the proto (`option (michelangelo.api.resource) = { immutable: true }`). The ingester copies an immutable object into metadata storage, then deletes it from Kubernetes/etcd (`go/components/ingester/controller.go`, `handleImmutableObject`). After that, the API server is the reliable place to read it. Controllers do this too: the deployment code reads `Model` through the API handler rather than a Kubernetes client, for this reason.

Use the CLI or the Python client to read a registered model:

```bash
ma model get -n <namespace> --name <model-name>
```

<!-- TODO(maintainers): the operator guide documents `kubectl get models`. Confirm whether that still returns models once the ingester has moved them to metadata storage. -->

For the field reference, the artifact URI discovery commands and retention advice, see the operator-side [Model Registry](../../operator-guides/components/model-registry.md) guide.

## Versioning

There are three separate things called a version, and they are easy to mix up.

- **`spec.revision_id`** is an integer on the `Model`. `APIRegistryClient` returns it as `RegisteredModel.version` and builds `registry_uri` as `models:/<namespace>/<name>/<version>`.
- **Registering the same name again** goes through the create-then-update path above. It reuses the same `Model` name. It does not create a second `Model`.
- **`ModelPusherPlugin` storage keys** carry no version at all (see Step 2).

<!-- TODO(maintainers): I found no code in this repository that assigns `spec.revision_id` on create or update. The operator guide says users set it. Confirm who is responsible for incrementing it, and what `version` a pushed model reports today. -->

`get_model(name, version)` on `APIRegistryClient` ignores `version`, logs a warning, and returns the model with that name.

## Model families

`ModelFamily` is a separate resource (`proto/api/v2/model_family.proto`) with a `name` and a `description`. A `Model` can point to one through `spec.model_family`, and a `Deployment` can through `spec.modelFamily`. `push()` and `APIRegistryClient` do not set either field, so a model registered through the SDK has no family unless you set it yourself.

## Step 5: How a deployment finds the model

A `Deployment` names its model in `spec.desiredRevision`. The deployment controller resolves it in `go/components/deployment/plugins/common/model.go`:

1. It reads `spec.desiredRevision.name`. If the reference has no namespace, it uses the `Deployment`'s namespace. An empty name is reported as `ModelNotFound`.
2. It loads the `Model` with that **name** through the API handler. A missing model is `ModelNotFound`.
3. It checks `spec.package_type`. `TRITON` and unset are accepted. Any other value is `ModelPackageTypeMismatch`. The code notes that registration does not set `package_type` yet, so unset means Triton.
4. It takes `spec.deployable_artifact_uri[0]`. An empty list is `NoDeployableArtifact`. A URI that does not start with `s3://` is `UnsupportedArtifactScheme`.
5. It uses the URI as the sync path for the inference server. A trailing `/` is added unless the URI ends in `.tar`, which is treated as a single archive to download and unpack.

These reasons appear on the `Deployment`'s `AssetsPrepared` condition when a rollout stops. The rollout, rollback and canary code all use this same resolution.

:::note Revision objects
The [Model Registry Guide](./model-registry-guide.md#register-a-revision) and [Deploy a Model](./deploy-a-model.md) describe creating a `Revision` resource for a model. The deployment code above reads the `Model` by the name in `desiredRevision`. It does not load a `Revision`. The only `Revision` handler registered in the controller code is for pipelines.
:::

<!-- TODO(maintainers): reconcile the Revision wording in model-registry-guide.md and deploy-a-model.md with go/components/deployment/plugins/common/model.go, which resolves desiredRevision.name as a Model name. -->

For the serving side, see [Deploy a Model](./deploy-a-model.md) and the operator [serving guide](../../operator-guides/serving/index.md).

## Related pages

- [Push Models and Artifacts](./push-models-and-artifacts.md): `push()` and its extension points.
- [Model Registry Guide](./model-registry-guide.md): packaging a model.
- [Deploy a Model](./deploy-a-model.md): creating the `Deployment`.
- [Model Registry (operator guide)](../../operator-guides/components/model-registry.md): storage permissions, RBAC and retention.
