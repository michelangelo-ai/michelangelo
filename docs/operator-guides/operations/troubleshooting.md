---
last_verified: 2026-12-16
sidebar_position: 3
---

# Troubleshooting

This guide is a playbook for platform operators diagnosing a Michelangelo AI deployment. Entries are grouped by area, then by failure mode. Each entry follows the same shape: what you **see**, the **likely causes**, how to **confirm** which one applies, and the **fix**.

All `kubectl` commands assume access to the control plane cluster. Commands use `<release-namespace>` for the namespace the Helm chart is installed in and resource names for a Helm release named `michelangelo` (workload names are `<release>-<component>`). Cluster resources are stored in the `ma-system` namespace.

Error strings are quoted as the code produces them. Match on the stable part of the message. Names, versions and paths vary.

## Quick index

| What you see | Area | Entry |
|---|---|---|
| `helm install` or `helm upgrade` fails with `cannot both be true`, `requires`, or `must be` | Install / Helm | [Helm install fails validation](#helm-install-fails-validation) |
| `register-namespace` Job keeps restarting, or `domain not found` | Install / Helm | [Temporal namespace setup Job does not finish](#temporal-namespace-setup-job-does-not-finish) |
| API server exits at startup with `failed to update CRD ... schema incompatible with existing instances` | API server | [CRD sync refuses a schema update](#crd-sync-refuses-a-schema-update) |
| API server exits with `CRD ... has version ... that is not in the new CRD` | API server | [CRD sync finds a version missing from the binary](#crd-sync-finds-a-version-missing-from-the-binary) |
| API server exits with `metadata storage is enabled but mysql config is empty` or `failed to ping database` | Storage | [MySQL metadata storage will not start](#mysql-metadata-storage-will-not-start) |
| API server exits with `default interpreter ... has no release file in ...` or a release file error | API server | [Declarative pipeline release files rejected](#declarative-pipeline-release-files-rejected) |
| Calls fail with `token verification failed`, `missing authorization header`, or `... cannot <verb> <kind> in namespace ...` | UI / auth | [API calls rejected by authentication or authorization](#api-calls-rejected-by-authentication-or-authorization) |
| Jobs stay pending, Scheduled condition `NoClustersFoundForAssignment` or `NoClusterMatchedRequirements` | Controller manager | [Jobs not being scheduled](#jobs-not-being-scheduled) |
| Cluster resource shows unhealthy or unknown | Controller manager | [Compute cluster registration failures](#compute-cluster-registration-failures) |
| Pipeline stuck in `Terminating` | Controller manager | [Pipeline stuck in Terminating after cascade delete](#pipeline-stuck-in-terminating-after-cascade-delete) |
| Pipeline is gone but its runs remain | Controller manager | [Child resources not deleted after Pipeline cascade delete](#child-resources-not-deleted-after-pipeline-cascade-delete) |
| Worker crash-loops, connection refused or TLS errors to the API server | Workflow engine / worker | [Worker cannot connect to the API server](#worker-cannot-connect-to-the-api-server) |
| `failed to connect to temporal`, `context deadline exceeded`, `domain not found` | Workflow engine / worker | [Temporal / Cadence connectivity issues](#temporal--cadence-connectivity-issues) |
| TriggerRun `FAILED` with `... is not supported by the Cadence cron provider` | Workflow engine / worker | [Trigger fails on Cadence](#trigger-fails-on-cadence) |
| TriggerRun running but error message says `catch-up ... did not run` | Workflow engine / worker | [Cron trigger catch-up did not replay](#cron-trigger-catch-up-did-not-replay) |
| RayJob message `waiting for RayCluster assignment` or `failed to create ray job` | Ray jobs | [RayJob waits for assignment or fails to launch](#rayjob-waits-for-assignment-or-fails-to-launch) |
| RayCluster condition reason `ClusterCreationFailed` | Ray jobs | [RayCluster creation fails](#raycluster-creation-fails) |
| Ray head or worker pods Pending or CrashLoopBackOff | Ray jobs | [Ray pods not starting on the compute cluster](#ray-pods-not-starting-on-the-compute-cluster) |
| SparkJob `Succeeded` condition false, or `create spark job` errors | Spark jobs | [SparkJob fails or is never created](#sparkjob-fails-or-is-never-created) |
| Access denied or endpoint unreachable against S3 or MinIO | Storage | [S3 / object store errors](#s3--object-store-errors) |
| Blank UI page, CORS error, 502 or 504 | UI / auth | [UI not loading or API calls failing](#ui-not-loading-or-api-calls-failing) |
| InferenceServer not Ready | Serving | [InferenceServer not becoming healthy](#inferenceserver-not-becoming-healthy) |
| InferenceServer or Deployment cannot reach its cluster: `token from secret ... is empty` | Serving | [Inference cluster credentials rejected](#inference-cluster-credentials-rejected) |
| Deployment stuck before models load | Serving | [Model not loading (Deployment stuck in asset preparation)](#model-not-loading-deployment-stuck-in-asset-preparation) |

---

## Install and Helm

### Helm install fails validation

**Symptom**: `helm install` or `helm upgrade` fails before creating any resource. The error comes from the chart's `validations.yaml`. Examples of the messages:

- `cadence.enabled and temporal.enabled cannot both be true — pick one workflow engine per release.`
- `monitoring.enabled requires controllermgr.enabled=true`
- `apiserver.auth.mode must be "dummy" or "k8s-rbac"`
- `apiserver.auth.mode=k8s-rbac requires apiserver.auth.oidc.issuerUrl and/or apiserver.auth.serviceAccounts.enabled=true`
- `apiserver.auth.oidc.issuerUrl is set but apiserver.auth.oidc.audiences is empty`
- `worker.runnerToken.enabled=true has no effect unless apiserver.auth.mode=k8s-rbac`
- `envoy.corsAllowCredentials=true requires an explicit, non-wildcard envoy.corsOrigins regex`
- `ui.apiCredentials=include requires envoy.corsAllowCredentials=true`
- `gcsStorage.anonymous and gcsStorage.existingSecret cannot both be set`
- `gcsStorage.endpoint must start with https:// unless gcsStorage.anonymous=true`
- `... must be a boolean (true or false)` for `gcsStorage.anonymous` or `envoy.corsAllowCredentials`

**Likely causes**:
- Two workflow engines enabled in one release, or a value that depends on another value that is off.
- A boolean passed with `--set-string`. The value becomes a non-empty string, which Helm treats as true.
- A typo in `apiserver.auth.mode`. The chart rejects it so it cannot silently fall back to the permissive `dummy` mode.

**How to confirm**: the failing message names the exact value. Render locally to reproduce without installing:
```bash
helm template michelangelo ./helm/michelangelo -f values.yaml > /dev/null
```

**Fix**: change the named value. For booleans use `--set key=true|false`, not `--set-string`. For the workflow engine, set `workflow.engine=cadence` with `cadence.enabled=true`, or `workflow.engine=temporal` with `temporal.enabled=true`. See the [Helm chart reference](../helm-chart.md) and the [Authentication guide](../setup/authentication.md).

### Temporal namespace setup Job does not finish

**Symptom**: With `temporal.enabled=true` and `workflow.engine=temporal`, the chart creates a `temporal-namespace-setup` Job. Its pod restarts, or the Job never completes. Workflows later fail with `domain not found`.

**Likely causes**:
- The Temporal frontend named in `workflow.endpoint` is not reachable. The Job's init container loops on `waiting for temporal frontend <host>:7233...` until it is.
- `tctl namespace register` fails. The Job retries up to 10 times (`backoffLimit: 10`).

**How to confirm**:
```bash
kubectl -n <release-namespace> get jobs
kubectl -n <release-namespace> logs job/<release>-temporal-namespace-setup -c wait-for-temporal-frontend
kubectl -n <release-namespace> logs job/<release>-temporal-namespace-setup -c register-namespace
```
Success logs `Namespace '<domain>' registered.` or `Namespace '<domain>' already exists — skipping registration.`

**Fix**: correct `workflow.endpoint` (host and port) or bring the Temporal frontend up, then let the Job retry. The namespace name is `workflow.domain` (default `default`).

---

## API server

### CRD sync refuses a schema update

**Symptom**: The API server crash-loops at startup. The log has an error-level line `incompatible CRD schema diff` and the process exits with:

`failed to update CRD <name>: schema incompatible with existing instances; version <version>: [<reason>; <reason>]`

The reasons name the field paths, for example `deleted field .spec.someField` or `type changed at ".spec.x": <from> → <to>`.

**Likely causes**:
- The API server binary has a CRD schema that removes or retypes a field that existing resources may use, and the CRD has existing instances. The sync refuses the change rather than break stored objects.

**How to confirm**: read the `incompatible CRD schema diff` log line. It carries `name`, `version`, `reasons`, and the `old_schema` (what the cluster has) and `new_schema` (what this binary wants) for each incompatible version.
```bash
kubectl -n <release-namespace> logs deployment/michelangelo-apiserver | grep "incompatible CRD schema diff"
kubectl get crd <crd-name> -o yaml
```

**Fix**: run an API server version whose schema does not remove or retype fields the cluster has. If the change is intentional, migrate or delete the affected instances first. The sync only blocks when instances exist. The per-CRD allowlist (`incompatibleUpdateAllowList`) and `crdSync.skipIncompatibleCheck` bypass the check. Both can break stored objects, so treat them as a last resort for development environments. If you manage CRDs yourself, set `apiserver.crdSync.enableUpdate=false` and apply the CRDs out of band.

### CRD sync finds a version missing from the binary

**Symptom**: The API server exits at startup with `CRD <name> has version <version> that is not in the new CRD`.

**Likely causes**: The cluster's CRD has a version that this API server binary no longer defines. The sync does not support removing CRD versions.

**How to confirm**:
```bash
kubectl get crd <crd-name> -o jsonpath='{.spec.versions[*].name}'
kubectl -n <release-namespace> logs deployment/michelangelo-apiserver | grep "not in the new CRD"
```

**Fix**: deploy a binary that still defines every version the cluster's CRD lists.

### Declarative pipeline release files rejected

**Symptom**: With `apiserver.declarative.enabled=true`, the API server fails to start with one of:
- `default interpreter "<name>" has no release file in <releasesDir>`
- `release file "<file>" declares version "<v>"; the file name must equal the version`
- `release "<v>" is declared by both "<a>" and "<b>"; keep one`
- `load declarative releases: ...`

**Likely causes**: `apiserver.declarative.defaultInterpreter` does not match a release file in `apiserver.declarative.releasesDir`, a release file is named differently from its `version`, or two files declare the same version.

**How to confirm**: compare the file names in the releases ConfigMap (rendered from the chart) with `defaultInterpreter`.
```bash
kubectl -n <release-namespace> get configmap -o name | grep declarative
kubectl -n <release-namespace> logs deployment/michelangelo-apiserver | grep -i "release"
```

**Fix**: rename or remove release files so each file name equals its version, and set `defaultInterpreter` to one of them. See the "Declarative pipelines (alpha)" section of the chart README (`helm/michelangelo/README.md`). If `apiserver.crdSync.enableUpdate` is `false`, apply the updated Pipeline CRD first. Otherwise Kubernetes drops `interpreterPin` without an error and the controller marks the pipeline ERROR.

### API calls rejected by authentication or authorization

See [Authentication troubleshooting](../setup/authentication.md#troubleshooting) for the full table. In short:

**Symptom**: callers get `missing authorization header`, `authorization header must use the Bearer scheme`, `empty bearer token`, `token verification failed`, `authentication failed`, or `<user> cannot <verb> <kind> in namespace "<namespace>"`.

**Likely causes**: no or malformed token (for worker calls, `worker.runnerToken` not enabled); issuer, audience or expiry mismatch; no Role or RoleBinding granting the verb on the `michelangelo.api` resource in that namespace.

**How to confirm**: the API server logs `token verification failed` and `authorization denied` at the server side with the reason. The caller-visible message is deliberately generic.
```bash
kubectl -n <release-namespace> logs deployment/michelangelo-apiserver | grep -E "token verification failed|authorization denied"
```

**Fix**: see the linked table. For RBAC, add a RoleBinding in the project namespace.

---

## Controller manager

### Jobs not being scheduled

**Symptom**: Jobs are submitted but remain in a pending state with no cluster assignment. The job's `Scheduled` condition is false with reason `NoClustersFoundForAssignment` (no clusters registered or visible) or `NoClusterMatchedRequirements` (clusters exist, none fit).

**Diagnostics**:
```bash
# Check for scheduler errors in the controller manager
kubectl -n <release-namespace> logs deployment/michelangelo-controllermgr | grep -i "scheduler\|assign\|enqueue"

# List registered compute clusters and their status
kubectl -n ma-system get clusters

# Inspect a specific cluster's status conditions
kubectl -n ma-system describe cluster <cluster-name>
```

The controller manager logs `No clusters found for assignment` or `No cluster matched job requirements. Updating number of attempts.` for the two reasons. A failed assignment logs `Failed to schedule job` with `failed assignment for job name:<name> namespace:<ns>`.

**Likely causes**:
- No compute clusters are registered — complete the [cluster registration steps](../setup/register-a-compute-cluster-to-michelangelo-control-plane.md)
- The Cluster CRD has the wrong `host` or `port` — the control plane cannot reach the compute cluster's API server
- The `ray-manager` token Secret in the control plane is missing or has expired
- The job requested resources (GPU, CPU) that no registered cluster can satisfy

**Fix**: register a cluster, correct its `host`/`port` and credentials, or request resources a registered cluster can provide.

### Compute cluster registration failures

**Symptom**: The Cluster CRD is created but the cluster status shows unhealthy or unknown.

**Diagnostics**:
```bash
# Inspect cluster conditions
kubectl -n ma-system describe cluster <cluster-name>

# Verify the token and CA secrets exist in the control plane
kubectl -n default get secret cluster-<cluster-name>-client-token
kubectl -n default get secret cluster-<cluster-name>-ca-data

# Confirm the token secret is populated (output should be > 0)
kubectl -n default get secret cluster-<cluster-name>-client-token \
  -o jsonpath='{.data.token}' | wc -c

# Test network connectivity from the control plane to the compute API server
kubectl -n <release-namespace> run connectivity-test --rm -it --restart=Never \
  --image=curlimages/curl -- curl -k https://<compute-host>:<port>/healthz
```

**Likely causes**:
- Network policy or firewall is blocking the control plane from reaching the compute cluster's API server
- The token Secret is missing the `token` key or was not populated (check the `kubernetes.io/service-account.name` annotation on the Secret)
- The CA data does not match the compute cluster's TLS certificate (CA data mismatch)

**Fix**: fix connectivity, repopulate the token and CA Secrets, then re-check the cluster conditions. The controller reads these Secrets from the `default` namespace of the control plane cluster.

### Pipeline stuck in Terminating after cascade delete

**Symptoms**: A Pipeline has a `deletionTimestamp` set but does not disappear. Under `foreground` propagation (the `ma pipeline delete` default) it remains in `Terminating` state because one or more child runs are still draining.

**Diagnostics**:
```bash
# Check Pipeline finalizers and deletion timestamp
kubectl get pipeline <name> -n <namespace> -o jsonpath='{.metadata.finalizers}'
kubectl get pipeline <name> -n <namespace> -o jsonpath='{.metadata.deletionTimestamp}'

# List child PipelineRuns (and TriggerRuns — same query) that still have drain
# finalizers, with each child's own deletionTimestamp (the per-child 24h clock)
kubectl get pipelineruns -n <namespace> -o json | \
  jq '.items[] | select(.metadata.ownerReferences[]?.uid == "<pipeline-uid>") | {name: .metadata.name, deletionTimestamp: .metadata.deletionTimestamp, finalizers: .metadata.finalizers}'

# Check controller manager logs for cascade-related messages
kubectl -n <release-namespace> logs deployment/michelangelo-controllermgr | grep -i "cascade\|drain\|force"
```

The safety timeout is **per child**, keyed off each child's own `deletionTimestamp` (above) — there is no Pipeline-level cascade annotation or clock. Watch the per-kind drain metrics to see which kind is wedged: `cascade_child_drain_active{kind="pipeline_run"|"trigger_run"}` (currently draining) and `cascade_child_drain_timeout_total{kind=...}` (drains that blew past the 24h backstop).

**Likely causes**:
- Child PipelineRuns or TriggerRuns still have drain finalizers — their workflows have not finished cancelling. Wait for drains to complete (or up to 24 hours after each child's `deletionTimestamp` for that child's safety timeout to force-remove its finalizer).
- The controller manager is not running — the drain controllers need to be running to process child drain finalizers. Ensure the controller manager is healthy.
- The workflow engine (Cadence/Temporal) is unreachable — the drain controller cannot cancel the workflow. Check workflow engine connectivity (see [Temporal / Cadence connectivity issues](#temporal--cadence-connectivity-issues)).

**Fix**: restore the controller manager and workflow engine, then wait for the drains. Each child is force-released at its 24 hour safety timeout.

### Child resources not deleted after Pipeline cascade delete

**Symptoms**: The Pipeline is gone, but PipelineRuns or TriggerRuns that belonged to it remain.

**Diagnostics** — check whether the orphaned children carry an ownerReference to the Pipeline:
```bash
kubectl get pipelineruns -n <namespace> -o json | \
  jq '.items[] | select(.metadata.ownerReferences[]?.name == "<pipeline-name>") | .metadata.name'
```

**Likely cause**: the Pipeline was deleted with a non-cascading [propagation policy](../cascade-delete.md#controlling-cascade-behavior) (`--cascade=orphan`/`background`), or the children predate the ownerReference backfill (lazy, applied on each child's next reconcile).

**Remedy**: re-run with foreground cascade — or, if the Pipeline is already gone, delete the runs directly (`ma pipeline_run delete` / `kubectl delete pipelinerun …`), which drains and removes them individually:
```bash
kubectl delete pipeline <name> -n <namespace> --cascade=foreground
```

---

## Workflow engine (Temporal / Cadence) and worker

### Worker cannot connect to the API server

**Symptoms**: Worker pods crash-loop or restart repeatedly. Logs show connection refused, TLS errors, or authentication failures connecting to the API server.

**Diagnostics**:
```bash
# Check recent worker logs
kubectl -n <release-namespace> logs deployment/michelangelo-worker --tail=100

# Verify the worker's configured API server address
kubectl -n <release-namespace> get configmap michelangelo-worker-config -o yaml | grep -A3 "worker:"

# Confirm the API server deployment is running
kubectl -n <release-namespace> get deployment michelangelo-apiserver
kubectl -n <release-namespace> get pods -l app.kubernetes.io/component=apiserver
```

**Likely causes**:
- `worker.address` in the worker ConfigMap (rendered from the API server Service name and `apiserver.port`) points to the wrong hostname or port — it must resolve to the API server from within the release namespace
- `worker.useTLS: true` is set but the API server's certificate is not trusted — ensure the CA bundle is mounted into the worker pod
- The API server is not yet ready (check its pod status and readiness probe)
- The API server rejects the worker's token — see [API calls rejected by authentication or authorization](#api-calls-rejected-by-authentication-or-authorization)

**Fix**: correct the address or TLS trust, or wait for the API server to become ready.

### Temporal / Cadence connectivity issues

**Symptoms**: Workflows fail to start. Worker logs contain errors like `failed to connect to temporal`, `context deadline exceeded`, or `domain not found`.

**Diagnostics**:
```bash
# Check worker logs for workflow engine errors
kubectl -n <release-namespace> logs deployment/michelangelo-worker | grep -i "temporal\|cadence\|workflow"

# Inspect the configured workflow engine endpoint
kubectl -n <release-namespace> get configmap michelangelo-worker-config -o yaml \
  | grep -A8 "workflow-engine:"

# Test TCP connectivity to Temporal from a worker pod
kubectl -n <release-namespace> exec deployment/michelangelo-worker -- \
  nc -zv temporal.your-domain.com 7233
```

**Likely causes**:
- `workflow-engine.host` has the wrong hostname or port (Temporal default is `7233`)
- The Temporal domain (`uniflow`, `default`) has not been created — create it with the Temporal CLI or admin tools (the chart can do this: see [Temporal namespace setup Job does not finish](#temporal-namespace-setup-job-does-not-finish))
- Network policy in the release namespace is blocking egress to the Temporal endpoint
- For Cadence, the transport is neither `grpc` nor `tchannel`: the worker fails with `unsupported transport: <value>`

**Fix**: correct the host, port or transport, create the domain, or open egress.

### Trigger fails on Cadence

**Symptom**: A cron TriggerRun goes to `FAILED`. Its `status.errorMessage` is one of:
- `catch-up (spec.catchup) is not supported by the Cadence cron provider`
- `a schedule window (spec.start_timestamp / spec.end_timestamp) is not supported by the Cadence cron provider`
- `starting a paused workflow is not supported by Cadence`

Pausing or resuming a Cadence trigger fails with `PauseTrigger not supported by Cadence provider (workflowID: ...)` or `UnpauseTrigger not supported by Cadence provider (workflowID: ...)`.

**Likely causes**: The workflow engine is Cadence (the chart and sandbox default). Schedule windows, catch-up and pause are Temporal schedule features. Cadence runs cron triggers as cron workflows.

**How to confirm**:
```bash
kubectl -n <namespace> get triggerrun <name> -o jsonpath='{.status.errorMessage}'
kubectl -n <release-namespace> get configmap michelangelo-worker-config -o yaml | grep -A8 "workflow-engine:"
```

**Fix**: use the Temporal engine (`workflow.engine=temporal` with `temporal.enabled=true`; in the sandbox, `ma sandbox create --workflow temporal`), or remove `catchup`, `start_timestamp`/`end_timestamp` and the paused start from the trigger. See [Set up triggers](../../user-guides/ml-pipelines/set-up-triggers.md).

### Cron trigger catch-up did not replay

**Symptom**: A cron TriggerRun is running, but `status.errorMessage` reads `schedule <id> is live but catch-up from <timestamp> did not run: <cause>`. Or the TriggerRun fails with `catch-up from <timestamp> would replay more than 500 occurrences of "<cron>"; narrow the window or split it across several TriggerRuns`.

**Likely causes**:
- The Temporal schedule was created but the backfill call failed. The controller keeps the trigger running and records the missed window. It does not retry, because a retry could replay occurrences twice.
- The window from `start_timestamp` to now (or `end_timestamp`) contains more than 500 cron occurrences.

**How to confirm**:
```bash
kubectl -n <namespace> get triggerrun <name> -o jsonpath='{.status.errorMessage}'
kubectl -n <release-namespace> logs deployment/michelangelo-controllermgr | grep "catch-up did not replay"
```

**Fix**: for a failed backfill, decide whether the missed period needs to be run and create the runs yourself (for example with a separate backfill TriggerRun for that range). For the 500-occurrence limit, narrow the window or split it across TriggerRuns.

---

## Ray jobs

### RayJob waits for assignment or fails to launch

**Symptom**: A RayJob stays in its initial state with `status.message` of `waiting for RayCluster assignment`, or goes to `FAILED` with `failed to create ray job: <cause>`.

**Likely causes**:
- The RayCluster the job runs on has no assignment yet (see [Jobs not being scheduled](#jobs-not-being-scheduled)), or the assigned cluster is not in the controller manager's cluster cache. The controller logs `assigned cluster not in cache` with `cluster not found`.
- Creating the job on the compute cluster failed. The cause is appended to the message.

**How to confirm**:
```bash
kubectl -n <namespace> get rayjob <name> -o jsonpath='{.status.message}'
kubectl -n <namespace> get raycluster <cluster> -o jsonpath='{.status.assignment}'
kubectl -n <release-namespace> logs deployment/michelangelo-controllermgr | grep -i "assigned cluster not in cache\|failed to create ray job"
```

**Fix**: resolve the scheduling or cluster registration problem. See [Compute cluster registration failures](#compute-cluster-registration-failures).

### RayCluster creation fails

**Symptom**: A RayCluster is in state `FAILED`. Its `Succeeded` condition is false with reason `ClusterCreationFailed` and a message holding the error from the compute cluster.

**Likely causes**: the create call to the compute cluster failed (credentials, connectivity, admission). A cluster that already exists is treated as launched, so this is not a name collision.

**How to confirm**:
```bash
kubectl -n <namespace> get raycluster <name> -o jsonpath='{.status.conditions}'
kubectl -n <release-namespace> logs deployment/michelangelo-controllermgr | grep "failed to create ray cluster via federated client"
```

**Fix**: act on the message. Common causes are listed in [Compute cluster registration failures](#compute-cluster-registration-failures).

### Ray pods not starting on the compute cluster

**Symptoms**: A RayCluster or RayJob resource is created on the compute cluster, but head or worker pods remain Pending or enter CrashLoopBackOff.

**Diagnostics**:
```bash
# Check on the compute cluster (use its kubectl context)
kubectl --context <compute-context> get rayclusters,rayjobs
kubectl --context <compute-context> describe raycluster <name>

# List pods for the cluster
kubectl --context <compute-context> get pods -l ray.io/cluster=<cluster-name>

# Check head pod logs
kubectl --context <compute-context> logs <head-pod-name>

# Verify storage config is present on the compute cluster
kubectl --context <compute-context> get configmap michelangelo-config
kubectl --context <compute-context> get secret aws-credentials
```

**Likely causes**:
- The `michelangelo-config` ConfigMap is missing or has the wrong `AWS_ENDPOINT_URL`
- The container image cannot be pulled (wrong registry, missing imagePullSecret)
- Insufficient CPU or memory quota on the compute cluster — check `kubectl --context <compute-context> describe nodes`

**Fix**: create or correct the ConfigMap and Secret, fix the image reference or pull secret, or free capacity on the compute cluster.

---

## Spark jobs

### SparkJob fails or is never created

**Symptom**: A SparkJob has its `Succeeded` condition false. The message is the error text from the SparkApplication, or `Spark job failed` when none was reported. Or the controller manager logs `create spark job "<namespace>/<name>": <cause>` and retries.

**Likely causes**:
- The Spark application itself failed. The SparkJob reports the Spark Operator's error message.
- The controller could not create the SparkApplication through the Spark Operator API (`sparkoperator.k8s.io/v1beta2`). The cause is in the wrapped error.

**How to confirm**:
```bash
kubectl -n default get sparkjob <name> -o jsonpath='{.status.conditions}'
kubectl -n <release-namespace> logs deployment/michelangelo-controllermgr | grep -i "SparkApplication\|spark job"
kubectl -n default get sparkapplications
kubectl -n default describe sparkapplication <name>
```

**Fix**: fix the application error reported in the message. If creation fails, check the Spark Operator. The controller manager creates the SparkApplication on its own cluster, in the SparkJob's namespace (always `default` for Uniflow Spark tasks), with the `spark-operator-spark` service account. So the `sparkoperator.k8s.io/v1beta2` API must be served on that cluster, that service account must exist in `default`, and the controller manager's service account must be allowed to create SparkApplications there. For installing the operator, see [Spark tasks](../../user-guides/ml-pipelines/spark-tasks.md).

---

## Storage (object store and MySQL)

### S3 / object store errors

**Symptoms**: Jobs fail with access denied or endpoint unreachable errors. Model downloads fail in model-sync.

**Diagnostics**:
```bash
# Check controller manager storage config
kubectl -n <release-namespace> get configmap michelangelo-controllermgr-config -o yaml \
  | grep -A6 "minio:"

# Test S3 access from a worker pod
kubectl -n <release-namespace> exec deployment/michelangelo-worker -- \
  aws s3 ls s3://your-bucket/ --endpoint-url http://your-minio-endpoint

# Check for IAM role annotation on the relevant ServiceAccount
kubectl -n <release-namespace> get serviceaccount michelangelo -o yaml \
  | grep -i iam
```

**Likely causes**:
- The object storage credentials are missing or wrong — the chart injects `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` from the object-storage Secret (`objectStorage.existingSecret`), so check that the Secret exists and holds both keys. If you rely on IAM roles instead, check that the pod's ServiceAccount (`serviceAccount.annotations`) carries the role annotation
- `awsEndpointUrl` is missing the URL scheme (`http://` or `https://`) or has the wrong port
- The S3 bucket does not exist or is in a different region than `awsRegion` specifies
- Pod-level network policy is blocking outbound traffic to the S3 endpoint

**Fix**: correct the credentials Secret or role annotation, the endpoint URL and region, or open egress to the endpoint.

### MySQL metadata storage will not start

**Symptom**: With metadata storage enabled, the API server fails at startup with one of:
- `metadata storage is enabled but mysql config is empty`
- `failed to ping database: <cause>`
- `failed to open database connection: <cause>`

**Likely causes**:
- `apiserver.metadataStorage.enable` is on but the MySQL host, database and user are all unset.
- MySQL is unreachable from the API server pod, or the user or password is wrong. The startup connection check pings the database.

**How to confirm**:
```bash
kubectl -n <release-namespace> logs deployment/michelangelo-apiserver | grep -i "metadata storage\|ping database"
kubectl -n <release-namespace> get configmap michelangelo-apiserver-config -o yaml | grep -i -A8 "mysql"
```

**Fix**: set `metadataStorage.host` and credentials in the chart values (see the [Helm chart reference](../helm-chart.md)), and open network access from the API server to MySQL.

---

## UI and authentication

### UI not loading or API calls failing

**Symptoms**: The Michelangelo AI UI shows a blank page, a CORS error in the browser console, or API calls return 502/504.

**Diagnostics**:
```bash
# Check Envoy and UI pod status
kubectl -n <release-namespace> get pods | grep -E "envoy|ui|apiserver"
kubectl -n <release-namespace> logs deployment/michelangelo-ui
kubectl -n <release-namespace> logs deployment/michelangelo-envoy

# Check Envoy configuration
kubectl -n <release-namespace> get configmap michelangelo-envoy-config -o yaml
```

**Likely causes**:
- `apiBaseUrl` in the UI's `config.json` (`ui.apiBaseUrl`) does not match the actual Envoy ingress hostname — they must match exactly
- The Envoy cluster's `socket_address.address` for `michelangelo-apiserver` is wrong — it must be the Kubernetes service name for the API server within the cluster
- `envoy.corsOrigins` (a regular expression) does not match the origin from which users are accessing the UI
- The Ingress resource for the UI or API server is misconfigured (wrong hostname, missing TLS secret)

**Fix**: align `ui.apiBaseUrl`, the Envoy upstream address, `envoy.corsOrigins` and the Ingress. If the UI returns 401 or 403 rather than a CORS or gateway error, see [API calls rejected by authentication or authorization](#api-calls-rejected-by-authentication-or-authorization).

---

## Serving (inference servers and deployments)

### InferenceServer not becoming healthy

**Symptoms**: An InferenceServer resource is created but stays in a non-Ready state. The Deployment controller cannot deploy models to it because the server is not healthy.

**Diagnostics**:
```bash
# Check InferenceServer status and conditions
kubectl get inferenceservers
kubectl describe inferenceserver <name>

# Check the underlying Kubernetes Deployment
kubectl get deployment triton-<inferenceserver-name>   # Triton backend
kubectl describe deployment triton-<inferenceserver-name>

# Check the model-sync logs (in the sandbox, model-sync runs as a DaemonSet)
kubectl logs -l app=model-sync
```

**Likely causes**:
- The backend type is not supported — the `Validation` condition reports `InvalidBackendType` ("unsupported backend type"); check the InferenceServer conditions and controller manager logs
- The inference server container image cannot be pulled
- The model-sync component cannot connect to S3 to download models (see [S3 errors](#s3--object-store-errors) below)
- Insufficient GPU resources on the node — check `kubectl describe node` for allocatable GPU count
- The image pull policy is invalid: validation fails with `spec.initSpec.servingSpec.image.imagePullPolicy "<value>": must be one of ...`

**Fix**: use a supported backend type and a valid `imagePullPolicy`, make the image pullable, restore S3 access, or schedule onto a node with enough GPUs.

### Inference cluster credentials rejected

**Symptom**: An InferenceServer or Deployment targeting a remote cluster cannot reach it. Controller manager logs show one of:
- `token from secret "<name>" is empty`
- `CA certificate from secret "<name>" is empty`
- `parse CA certificate from secret "<name>": invalid PEM`
- `secret default/<name> key "<key>" is missing or empty`
- `cluster "<id>" has no kubernetes connection spec`

**Likely causes**: The credential Secrets named by the cluster's `tokenTag` and `caDataTag` are missing, empty or malformed. They are read from the `default` namespace of the control plane cluster. The clients are rebuilt when the credentials change.

**How to confirm**:
```bash
kubectl -n <release-namespace> logs deployment/michelangelo-controllermgr | grep -i "from secret\|connection spec"
kubectl -n default get secret <secret-name> -o jsonpath='{.data}' | head -c 200
```

**Fix**: populate the Secret with a valid token and PEM CA bundle, and make sure the Cluster resource has a Kubernetes connection spec.

### Model not loading (Deployment stuck in asset preparation)

**Symptoms**: A Deployment resource is created but its `AssetsPrepared` condition stays false, or it remains in the `DEPLOYMENT_STAGE_RESOURCE_ACQUISITION` stage indefinitely.

**Diagnostics**:
```bash
# Check Deployment status
kubectl get deployments.michelangelo.api
kubectl describe deployment.michelangelo.api <name>

# Check model-sync for download errors (in the sandbox, a DaemonSet)
kubectl logs -l app=model-sync

# Verify the model config ConfigMap was created
kubectl get configmap <inferenceserver-name>-model-config -o yaml   # in the InferenceServer's namespace
```

**Likely causes**:
- The model artifact is not at the expected S3 path — verify the registered model's `spec.deployableArtifactUri` matches what is actually in S3
- S3 credentials in the inference pod do not have `s3:GetObject` permission on the model bucket
- The inference server has reached its maximum number of loaded models — check the serving framework's capacity limits
- The Deployment has no inference server reference: the controller reports `deployment <ns>/<name> has no inference server reference`

**Fix**: correct the artifact URI, grant `s3:GetObject`, free model capacity, or set the Deployment's inference server reference.

## What's Next

- **Monitoring**: Set up proactive alerting so issues surface before users report them in the [Monitoring guide](./monitoring.md)
- **Network & Ingress**: Resolve Ingress and CORS issues at the source with the [Network guide](../setup/network.md)
- **Authentication**: Fix RBAC and OIDC configuration issues with the [Authentication guide](../setup/authentication.md)
