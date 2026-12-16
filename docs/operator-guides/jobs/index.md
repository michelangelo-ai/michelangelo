# Michelangelo AI Jobs

Michelangelo AI provides a unified way to run large-scale data processing and ML training jobs on Kubernetes, using **Ray** and **Spark** as execution engines. This guide explains *the core concepts*, how jobs run, compute is allocated, and how users interact with the system.

## **What Is a Michelangelo AI Job?**

A Michelangelo AI job is any workload—training, batch inference, ETL, feature generation—that runs on a managed compute cluster.
Users define *what to run*, and Michelangelo AI handles:

* Selecting a compute cluster
* Creating the necessary Ray or Spark resources
* Running the workload
* Streaming logs/status
* Cleaning up when finished

You focus on the job logic; Michelangelo AI manages the infrastructure.

## **Architecture**

The image below displays the Michelangelo AI (MA) architecture for running Spark and Ray batch jobs end-to-end: submission, scheduling, execution, and reporting.

![Job Controller Flow](./images/job-controller-flow.png)

## **How Jobs Run**

The execution flow is very similar across Ray and Spark:

1. **Submit**
   Your pipeline or service submits a job request to Michelangelo AI.
2. **Schedule & Assign**
   Michelangelo AI assigns the job to a registered compute cluster: the one named by the `michelangelo/cluster-affinity` label in the job's resource affinity selector, if that cluster is registered, otherwise the first registered cluster.
3. **Materialize on Compute**
   The system creates the appropriate resources in the target cluster:
   * Ray: `RayCluster` + `RayJob`
   * Spark: `SparkApplication`
4. **Execute the Workload**
   The job runs on the generated compute cluster.
   For Ray, each worker group starts with its `min_instances` workers. Michelangelo AI doesn't enable the KubeRay autoscaler, so the group doesn't scale toward `max_instances` on its own.
5. **Monitor & Complete**
   Michelangelo AI collects logs, metrics and job status.
   After completion, compute resources follow retention/TTL policies.

This mirrors the same control-plane to compute-plane flow seen in platforms like **Databricks** and **Kubeflow**.

## **Choosing Ray or Spark**

| Engine | Best For | Why |
| ----- | ----- | ----- |
| **Ray** | ML training, Python-native preprocessing, GPU workloads | Flexible execution, actors, distributed training, great for deep learning |
| **Spark** | Large-scale ETL, SQL/DataFrame pipelines, joins/aggregations | Mature, optimized shuffle engine, strong SQL performance |

A simple rule:

* **If your workload is Python/ML/GPU → use Ray**
* **If your workload is SQL/ETL/joins → use Spark**

## **What You Need to Specify**

Michelangelo AI abstracts away most of the details. Users only provide the essentials:

### **For Ray jobs**

* The **container image** with your training code
* The **entrypoint** (e.g., `python train.py`)
* Desired **head/worker compute sizing**
* Optional: min/max workers per worker group (`min_instances` sets the starting size; see step 4 above on autoscaling)

### **For Spark jobs**

* Your **application file** (Python or JAR)
* Application **arguments**
* Driver/executor resource sizes
* Optional: dynamic allocation configuration

## **Observability & Operations**

Michelangelo AI automatically provides:

* Job status and lifecycle events
* Logs from driver/head + workers
* Optional access to Ray Dashboard or Spark UI
* Automatic cleanup via TTL policies

## gRPC API Services

Job submission and lifecycle are backed by two gRPC services defined in `proto/api/v2/`:

| Service | Proto file | Purpose |
|---|---|---|
| `RayJobService` | `ray_job_svc.proto` | Submit, track, and cancel Ray training or batch inference jobs |
| `SparkJobService` | `spark_job_svc.proto` | Submit, track, and cancel Spark ETL and batch processing jobs |

Both services follow the standard CRUD pattern (Create, Get, List, Update, Delete) and also expose `DeleteXxxCollection` for bulk deletion. See the [full API reference](../../api-reference/grpc/jobs.md) for complete request/response schema and status fields.

## Next Steps

* [Full gRPC API Reference](../../api-reference/grpc/jobs.md): Complete RPC and field reference for RayJobService and SparkJobService
* [Run a Pipeline on a Compute Cluster](./run-uniflow-pipeline-on-compute-cluster.md): Submit and monitor a Uniflow pipeline on a registered cluster
* [Sizing Ray Clusters](./ray-cluster-sizing.md): CPU and GPU sizing, autoscaling status, and node pool planning
