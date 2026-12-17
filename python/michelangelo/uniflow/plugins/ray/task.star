load("@plugin", "atexit", "json", "os", "ray", "time")
load("../../commons.star", "CACHE_OPERATION_GET", "CACHE_OPERATION_PUT", "DEFAULT_RETRY_ATTEMPTS", "TASK_STATE_FAILED", "TASK_STATE_KILLED", "TASK_STATE_PENDING", "TASK_STATE_RUNNING", "TASK_STATE_SKIPPED", "TASK_STATE_SUCCEEDED", "TIME_FOMART", "create_cached_output", "get_cache_enabled", "get_cache_keys", "get_cached_output", "get_pythonpath", "get_result_url", "get_task_image", "get_task_name", "io_read_json", "io_read_json_if_exists", "process_terminated_job", "report_progress", COMMONS_ENV = "ENV")

DEFAULT_CREATE_CLUSTER_TIMEOUT_SECONDS = 60 * 30  # Timeout duration for cluster creation in seconds.
RAY_ENV = {
    "RAY_DEDUP_LOGS": "0",
    # RAY_NUM_REDIS_GET_RETRIES controls the number of retries for a worker node to connect to the GCS (Global Control Service) at startup.
    # Source: https://github.com/ray-project/ray/blob/releases/2.9.2/python/ray/_private/node.py#L688
    # The default value is 20, giving a worker about 140 seconds to connect to the GCS (7 seconds per retry).
    # We need to provide workers more time to connect because the Job Controller doesn't support gang scheduling of nodes.
    # As a result, a worker node might start significantly earlier than the head node.
    # Calculate RAY_NUM_REDIS_GET_RETRIES to allow workers approximately DEFAULT_CREATE_CLUSTER_TIMEOUT_SECONDS to connect to the GCS, assuming 7 seconds per retry.
    "RAY_NUM_REDIS_GET_RETRIES": str((DEFAULT_CREATE_CLUSTER_TIMEOUT_SECONDS // 7) + 1),
    "PYTHONPATH": get_pythonpath(),
}
RAY_DEFAULT_HEAD_CPU = os.environ.get("RAY_DEFAULT_HEAD_CPU", "8")
RAY_DEFAULT_HEAD_MEMORY = os.environ.get("RAY_DEFAULT_HEAD_MEMORY", "32Gi")
RAY_DEFAULT_HEAD_DISK = os.environ.get("RAY_DEFAULT_HEAD_DISK", "512Gi")
RAY_DEFAULT_HEAD_GPU = os.environ.get("RAY_DEFAULT_HEAD_GPU", "0")

RAY_DEFAULT_WORKER_CPU = os.environ.get("RAY_DEFAULT_WORKER_CPU", "8")
RAY_DEFAULT_WORKER_MEMORY = os.environ.get("RAY_DEFAULT_WORKER_MEMORY", "32Gi")
RAY_DEFAULT_WORKER_DISK = os.environ.get("RAY_DEFAULT_WORKER_DISK", "512Gi")
RAY_DEFAULT_WORKER_GPU = os.environ.get("RAY_DEFAULT_WORKER_GPU", "0")
RAY_DEFAULT_WORKER_INSTANCES = os.environ.get("RAY_DEFAULT_WORKER_INSTANCES", "1")

RAY_DEFAULT_GPU_SKU = os.environ.get("RAY_DEFAULT_GPU_SKU", "")
RAY_DEFAULT_ZONE = os.environ.get("RAY_DEFAULT_ZONE", "")

USER_ID = os.environ.get("USER_ID", "default_user")
IMAGE_PULL_POLICY = os.environ.get("IMAGE_PULL_POLICY", "Never")

# This function defines the orchestration logic for Ray tasks.
#
# Configures and starts a Ray cluster based on provided specifications and environment,
# then runs a specified Ray job on this cluster. It continuously monitors the job's status, reporting progress
# and handling job completion or failure. The function ensures the Ray cluster is terminated upon job completion
# or failure to release resources.
#
# Parameters:
#     task_path (str): The path to the Ray task to be executed. Ex: uber.ai.michelangelo.sandbox.bert_cola.train.train
#     cache_version (str, optional): The version of the cache to use. If not provided, we will use a default cache version calculated from the image id and apply_to_local_diff/draft.
#     cache_enabled (bool, optional): If True, the task will try to reuse cached results if the same task is run with the same arguments. Otherwise, the task will always run and produce a new cached result.
#     head_cpu (int, optional): The number of CPUs for the head node.
#     head_memory (str, optional): The memory allocation for the head node.
#     head_disk (str, optional): The disk size for the head node.
#     head_gpu (int, optional): The number of GPUs for the head node. Can be 0 if no GPU is required.
#     head_object_store_memory (int, optional): The amount of memory (in bytes) to start the object store with on the head node. https://docs.ray.io/en/releases-2.9.2/cluster/cli.html#cmdoption-ray-start-object-store-memory
#     worker_cpu (int, optional): The number of CPUs for each worker node.
#     worker_memory (str, optional): The memory allocation for each worker node.
#     worker_disk (str, optional): The disk size for each worker node.
#     worker_gpu (int, optional): The number of GPUs for each worker node. Can be 0 if no GPU is required.
#     worker_object_store_memory (int, optional): The amount of memory (in bytes) to start the object store with on each worker node. https://docs.ray.io/en/releases-2.9.2/cluster/cli.html#cmdoption-ray-start-object-store-memory
#     worker_instances (int, optional): The number of worker instances. Can be 0 for head-only clusters.
#     gpu_sku (str, optional): The SKU for GPUs.
#     zone (str, optional): The deployment zone for the cluster.
#     breakpoint (bool, optional): If True, runs the task till completion or failure, however the cluster is not immediately terminated afterwards, allowing time for debugging and profiling the cluster's state.
#     runtime_env (dict, optional): The runtime environment for the cluster. https://docs.ray.io/en/latest/ray-core/api/doc/ray.runtime_env.RuntimeEnv.html
# Returns:
#     callable: A callable function that, when executed, runs the specified Ray job on the configured Ray cluster,
#     monitors its execution, and handles cleanup and reporting.
#
# Note:
#     The function uses environmental variables for overriding resource specifications.
#     It also ensures proper cleanup by terminating the Ray cluster and unregistering exit hooks upon job completion or failure.
def task(
        task_path,
        alias = None,
        cache_version = None,
        cache_enabled = False,
        retry_attempts = DEFAULT_RETRY_ATTEMPTS,
        head_cpu = RAY_DEFAULT_HEAD_CPU,
        head_memory = RAY_DEFAULT_HEAD_MEMORY,
        head_disk = RAY_DEFAULT_HEAD_DISK,
        head_gpu = RAY_DEFAULT_HEAD_GPU,
        head_object_store_memory = None,
        worker_cpu = RAY_DEFAULT_WORKER_CPU,
        worker_memory = RAY_DEFAULT_WORKER_MEMORY,
        worker_disk = RAY_DEFAULT_WORKER_DISK,
        worker_gpu = RAY_DEFAULT_WORKER_GPU,
        worker_object_store_memory = None,
        worker_instances = RAY_DEFAULT_WORKER_INSTANCES,
        gpu_sku = RAY_DEFAULT_GPU_SKU,
        zone = RAY_DEFAULT_ZONE,
        breakpoint = False,
        runtime_env = None):
    def callable(*args, **kwargs):
        task_name = get_task_name(task_path, alias)
        namespace = os.environ.get("MA_NAMESPACE", "default")
        start_time_seconds = time.time()
        start_time_formated_str = time.utc_format_seconds(TIME_FOMART, start_time_seconds)
        final_cache_enabled, first_activity_id = get_cache_enabled(cache_enabled, task_name, namespace, task_path)
        if final_cache_enabled:  # Check if the result is cached
            cache_keys = get_cache_keys(task_path, task_name, args, kwargs, cache_version, CACHE_OPERATION_GET)
            print("ray | cache enabled with key", "key:", cache_keys)
            cached_output = get_cached_output(namespace, cache_keys)
            if cached_output != None:
                cached_result_json_url = cached_output.get("spec", {}).get("storageUri", "")
                if cached_result_json_url != "":
                    print("ray | found cache output", "cached_result_json_url:", cached_result_json_url)
                    # Read before reporting SKIPPED: if the cached result is missing from
                    # storage (for example expired by a bucket lifecycle rule), treat it as a
                    # cache miss and run the task instead of failing on the read.
                    found, result = io_read_json_if_exists(cached_result_json_url)
                    if found:
                        end_time_seconds = time.time()
                        end_time_formated_str = time.utc_format_seconds(TIME_FOMART, end_time_seconds)
                        report_progress(
                            task_path = task_path,
                            task_name = task_name,
                            task_log = "",
                            task_message = "Ray Task Skipped with Cache Hit",
                            task_state = TASK_STATE_SKIPPED,
                            start_time = start_time_formated_str,
                            end_time = end_time_formated_str,
                            output = cached_output.get("metadata", {}).get("name", ""),
                            retry_attempt_id = "",
                            first_activity_id = first_activity_id,
                        )
                        print("ray | cached", "result:", result)
                        return result
                    print(
                        "ray | cached result missing, treating as cache miss",
                        "cached_output:",
                        cached_output.get("metadata", {}).get("name", ""),
                        "url:",
                        cached_result_json_url,
                    )

        # Apply resource overrides
        _head_cpu = os.environ.get("RAY_OVERRIDE_HEAD_CPU." + task_path, head_cpu)
        _head_memory = os.environ.get("RAY_OVERRIDE_HEAD_MEMORY." + task_path, head_memory)
        _head_disk = os.environ.get("RAY_OVERRIDE_HEAD_DISK." + task_path, head_disk)
        _head_gpu = os.environ.get("RAY_OVERRIDE_HEAD_GPU." + task_path, head_gpu)

        _worker_cpu = os.environ.get("RAY_OVERRIDE_WORKER_CPU." + task_path, worker_cpu)
        _worker_memory = os.environ.get("RAY_OVERRIDE_WORKER_MEMORY." + task_path, worker_memory)
        _worker_disk = os.environ.get("RAY_OVERRIDE_WORKER_DISK." + task_path, worker_disk)
        _worker_gpu = os.environ.get("RAY_OVERRIDE_WORKER_GPU." + task_path, worker_gpu)
        _worker_instances = os.environ.get("RAY_OVERRIDE_WORKER_INSTANCES." + task_path, worker_instances)

        _gpu_sku = os.environ.get("RAY_OVERRIDE_GPU_SKU." + task_path, gpu_sku)
        _zone = os.environ.get("RAY_OVERRIDE_ZONE." + task_path, zone)

        _retry_attempts = retry_attempts

        # Apply resource types
        _head_cpu = int(_head_cpu)
        _head_gpu = int(_head_gpu)
        _worker_cpu = int(_worker_cpu)
        _worker_gpu = int(_worker_gpu)
        _worker_instances = int(_worker_instances)

        result_url = get_result_url()

        # Create cluster
        cluster_namespace = namespace
        cluster_image = get_task_image(task_name)
        print("ray | create cluster:", "ns:", cluster_namespace, "image:", cluster_image, "task_name:", task_name)

        # Forward disk only when it differs from the shipped default. The
        # default (512Gi) has never reached the pod spec, so honoring it now
        # would suddenly attach a large ephemeral-storage request to every
        # existing RayTask; an explicit parameter or env override still wins.
        _head_disk_request = _head_disk if _head_disk != RAY_DEFAULT_HEAD_DISK else None
        _worker_disk_request = _worker_disk if _worker_disk != RAY_DEFAULT_WORKER_DISK else None

        cluster = ray_cluster_spec(
            namespace = cluster_namespace,
            image = cluster_image,
            head_resources = container_resources(
                cpu = _head_cpu,
                memory = _head_memory,
                disk = _head_disk_request,
                gpu = _head_gpu,
            ),
            worker_resources = container_resources(
                cpu = _worker_cpu,
                memory = _worker_memory,
                disk = _worker_disk_request,
                gpu = _worker_gpu,
            ),
            worker_instances = _worker_instances,
            head_object_store_memory = head_object_store_memory,
            worker_object_store_memory = worker_object_store_memory,
            debug_enabled = breakpoint,
            runtime_env = runtime_env,
        )

        total_retry_attempt = retry_attempts + 1
        for retry_attempt_id in range(1, total_retry_attempt + 1):
            # Each retry attempt reports its own start time.
            if retry_attempt_id > 1:
                start_time_formated_str = time.utc_format_seconds(TIME_FOMART, time.time())
            job_state, job, cluster_url, cluster_log_url = execute_ray_task(
                task_path = task_path,
                task_name = task_name,
                first_activity_id = first_activity_id,
                cluster = cluster,
                cluster_namespace = cluster_namespace,
                runtime_env = runtime_env,
                start_time_formated_str = start_time_formated_str,
                result_url = result_url,
                args = args,
                kwargs = kwargs,
                retry_attempt_id = retry_attempt_id,
                total_retry_attempt = total_retry_attempt,
                cache_version = cache_version,
                namespace = namespace,
                breakpoint = breakpoint,
            )

            # Prefer the persisted-log URL published on the RayCluster CR; fall
            # back to the live dashboard URL when log persistence is disabled.
            log_url = cluster_log_url if cluster_log_url else cluster_url

            retryable = process_terminated_job(
                job_state = job_state,
                task_name = task_name,
                task_path = task_path,
                args = args,
                kwargs = kwargs,
                cache_version = cache_version,
                namespace = namespace,
                result_url = result_url,
                start_time_formatted_str = start_time_formated_str,
                retry_attempt_id = retry_attempt_id,
                total_retry_attempt = total_retry_attempt,
                job_type = "Ray",
                log_url = log_url,
            )

            if retryable == False:
                break

        result = io_read_json(result_url)
        print("ray | caching", "result:", result)
        return result

    def with_overrides(alias = alias, config = ray_config(), retry_attempts = DEFAULT_RETRY_ATTEMPTS):
        return task(
            task_path = task_path,
            alias = alias,
            cache_version = cache_version,
            cache_enabled = cache_enabled,
            retry_attempts = retry_attempts,
            head_cpu = head_cpu if "head_cpu" not in config else config["head_cpu"],
            head_memory = head_memory if "head_memory" not in config else config["head_memory"],
            head_disk = head_disk if "head_disk" not in config else config["head_disk"],
            head_gpu = head_gpu if "head_gpu" not in config else config["head_gpu"],
            head_object_store_memory = head_object_store_memory if "head_object_store_memory" not in config else config["head_object_store_memory"],
            worker_cpu = worker_cpu if "worker_cpu" not in config else config["worker_cpu"],
            worker_memory = worker_memory if "worker_memory" not in config else config["worker_memory"],
            worker_disk = worker_disk if "worker_disk" not in config else config["worker_disk"],
            worker_gpu = worker_gpu if "worker_gpu" not in config else config["worker_gpu"],
            worker_object_store_memory = worker_object_store_memory if "worker_object_store_memory" not in config else config["worker_object_store_memory"],
            worker_instances = worker_instances if "worker_instances" not in config else config["worker_instances"],
            gpu_sku = gpu_sku if "gpu_sku" not in config else config["gpu_sku"],
            zone = zone if "zone" not in config else config["zone"],
            breakpoint = breakpoint if "breakpoint" not in config else config["breakpoint"],
            runtime_env = runtime_env if "runtime_env" not in config else config["runtime_env"],
        )

    callable = callable_object(callable)
    callable.with_overrides = with_overrides
    return callable

def execute_ray_task(task_path, task_name, cluster, cluster_namespace, runtime_env, start_time_formated_str, result_url, args, kwargs, retry_attempt_id, total_retry_attempt, cache_version, namespace, breakpoint = False, first_activity_id = ""):
    print("Ray job running, attempt (" + str(retry_attempt_id) + " / " + str(total_retry_attempt) + ")")
    report_progress(
        task_path = task_path,
        task_name = task_name,
        task_log = "",
        task_message = "Provisioning Ray Cluster...",
        task_state = TASK_STATE_PENDING,
        start_time = start_time_formated_str,
        end_time = "",
        retry_attempt_id = retry_attempt_id,
        first_activity_id = first_activity_id,
    )

    cluster_response = ray.create_cluster(cluster, timeout_seconds = DEFAULT_CREATE_CLUSTER_TIMEOUT_SECONDS)

    cluster = cluster_response["rayCluster"]

    # The retry reset anchor: the cache decision activity when one ran, else the
    # cluster creation (explicit cache_enabled=True never consults the backend).
    first_activity_id = first_activity_id or cluster_response["activityId"]

    print("ray | first activity ID:", first_activity_id)

    if cluster == None:
        end_time_seconds = time.time()
        end_time_formated_str = time.utc_format_seconds(TIME_FOMART, end_time_seconds)
        report_progress(
            task_path = task_path,
            task_name = task_name,
            task_log = "",
            task_message = "Ray Cluster Creation Failed",
            task_state = TASK_STATE_FAILED,
            start_time = start_time_formated_str,
            end_time = end_time_formated_str,
            output = "",
            retry_attempt_id = retry_attempt_id,
            first_activity_id = first_activity_id,
        )
        fail("ray | cluster creation failed, activityId=" + first_activity_id)

    cluster_url = cluster["status"].get("jobUrl", "UAPI did not report RayJob URL")

    # Persisted-log URL published by the RayCluster controller on
    # RayClusterStatus.log_url, rendered from the platform's
    # jobs.k8sengine.mapper.logPersistence.logURLFormat. Empty when log
    # persistence is disabled, in which case callers fall back to cluster_url.
    cluster_log_url = cluster["status"].get("logUrl", "")

    # The URL reported to the control plane as this task's log location. The
    # persisted-log URL outlives the cluster; the live dashboard URL stops
    # resolving the moment the cluster is torn down, so prefer the former and
    # fall back to the latter only when log persistence is disabled.
    task_log_url = cluster_log_url if cluster_log_url else cluster_url

    cluster_name = cluster["metadata"]["name"]
    cluster_namespace = cluster["metadata"]["namespace"]

    print("ray | cluster created:", "ns=" + cluster_namespace, "n=" + cluster_name, "url=" + cluster_url, "logUrl=" + cluster_log_url)

    report_progress(
        task_path = task_path,
        task_name = task_name,
        task_log = task_log_url,
        task_message = "Ray Cluster Created Successfully",
        task_state = TASK_STATE_RUNNING,
        start_time = start_time_formated_str,
        end_time = "",
        output = "",
        retry_attempt_id = retry_attempt_id,
        first_activity_id = first_activity_id,
    )

    # atexit.unregister removes the first hook with the same function value.
    # A closure per call keeps concurrent tasks from removing each other's hooks.
    def terminate_this_cluster():
        terminate_cluster(cluster_namespace, cluster_name)

    atexit.register(terminate_this_cluster)

    # Run job
    entrypoint = ray_job_entrypoint(task_path, result_url, args, kwargs)
    print("ray | run job:", "task_path=" + task_path)

    job = ray.create_job(
        entrypoint,
        ray_job_namespace = cluster_namespace,
        ray_job_name = cluster_name,
    )

    print("ray | +run job: job=" + str(job))

    def report_this_result():
        report_ray_task_result(job, task_path, task_name, task_log_url, start_time_formated_str, args, kwargs, retry_attempt_id, cache_version, namespace, result_url, first_activity_id)

    atexit.register(report_this_result)

    if breakpoint:
        print("ray | breakpoint:", "ns=" + cluster_namespace, "n=" + cluster_name)

        time.sleep(seconds = 60 * 60 * 24)
        err_message = "internal: breakpoint timeout"
        print("ray | error:", err_message)
        fail(err_message)

    # Terminate cluster
    job_state = report_ray_task_result(job, task_path, task_name, task_log_url, start_time_formated_str, args, kwargs, retry_attempt_id, cache_version, namespace, result_url, first_activity_id)
    if job_state == TASK_STATE_SUCCEEDED:
        ray.terminate_cluster(cluster_name, cluster_namespace, "job succeeded", "TERMINATION_TYPE_SUCCEEDED")
    else:
        ray.terminate_cluster(cluster_name, cluster_namespace, "job failed", "TERMINATION_TYPE_FAILED")

    atexit.unregister(terminate_this_cluster)
    atexit.unregister(report_this_result)

    return (job_state, job, cluster_url, cluster_log_url)

def terminate_cluster(cluster_namespace, cluster_name):
    ray.terminate_cluster(cluster_name, cluster_namespace, "job failed", "TERMINATION_TYPE_FAILED")
    print("ray | cluster terminated:", "ns=" + cluster_namespace, "n=" + cluster_name)

def report_ray_task_result(job, task_path, task_name, task_log_url, start_time_formated_str, args, kwargs, retry_attempt_id, cache_version, namespace, result_url, first_activity_id = ""):
    end_time_seconds = time.time()
    end_time_formated_str = time.utc_format_seconds(TIME_FOMART, end_time_seconds)

    cached_output_name = ""
    input_str = json.dumps({"args": args, "kwargs": kwargs}) if (args or kwargs) else ""

    if job["status"]["state"] == "RAY_JOB_STATE_SUCCEEDED":
        # Publish the cache record only for a successful job. A failed or killed job
        # never writes result_url, so a record for it would point at nothing, and a
        # later cache hit (e.g. a sibling replayed on a manual retry) would fail
        # reading it instead of re-running the task.
        cache_keys = get_cache_keys(task_path, task_name, args, kwargs, cache_version, CACHE_OPERATION_PUT)
        created_cached_output = create_cached_output(
            namespace = namespace,
            cache_keys = cache_keys,
            zone = "",
            ttl_in_days = 0,
            task_name = task_name,
            result_json_url = result_url,
        )
        cached_output_name = created_cached_output.get("metadata", {}).get("name", "")
        report_progress(
            task_path = task_path,
            task_name = task_name,
            task_log = task_log_url,
            task_message = "Ray Job Succeeded",
            task_state = TASK_STATE_SUCCEEDED,
            start_time = start_time_formated_str,
            end_time = end_time_formated_str,
            output = cached_output_name,
            retry_attempt_id = retry_attempt_id,
            first_activity_id = first_activity_id,
            input = input_str,
        )
        return TASK_STATE_SUCCEEDED
    elif job["status"]["state"] == "RAY_JOB_STATE_KILLED":
        message = job.get("message", "unknown reason")
        task_message = "Ray Job killed with {}".format(message)
        report_progress(
            task_path = task_path,
            task_name = task_name,
            task_log = task_log_url,
            task_message = task_message,
            task_state = TASK_STATE_KILLED,
            start_time = start_time_formated_str,
            end_time = end_time_formated_str,
            output = cached_output_name,
            retry_attempt_id = retry_attempt_id,
            first_activity_id = first_activity_id,
            input = input_str,
        )
        return TASK_STATE_KILLED
    else:
        status = job.get("status", {})
        error_type = status.get("errorType", job.get("errorType", "internal"))
        message = status.get("message", job.get("message", "unknown error"))
        task_message = "Ray Job Failed with {} Error: {}".format(error_type, message)
        report_progress(
            task_path = task_path,
            task_name = task_name,
            task_log = task_log_url,
            task_message = task_message,
            task_state = TASK_STATE_FAILED,
            start_time = start_time_formated_str,
            end_time = end_time_formated_str,
            output = cached_output_name,
            retry_attempt_id = retry_attempt_id,
            first_activity_id = first_activity_id,
            input = input_str,
        )
        return TASK_STATE_FAILED

def ray_job_entrypoint(task_path, result_url, args = None, kwargs = None):
    args = json.dumps(args) if args else "[]"
    kwargs = json.dumps(kwargs) if kwargs else "{}"

    return "python3 -m michelangelo.uniflow.core.run_task --task '" + task_path + "' --args '" + args + "' --kwargs '" + kwargs + "' --result-url '" + result_url + "'"

# Builds the k8s.io.api.core.v1.ResourceRequirements dict for a Ray container.
#
# Unlike the Spark path, which sends a typed ResourceSpec through
# utils.ConvertToResourceList on the Go side, the Ray pod spec is consumed as a
# literal PodTemplateSpec with no renaming step. The keys here must therefore
# be real Kubernetes resource names ("ephemeral-storage", "nvidia.com/gpu"),
# not the proto JSON names produced by resource_dict in commons.star
# ("diskSize", "gpu"), which the scheduler would silently ignore.
def container_resources(cpu, memory, disk = None, gpu = None):
    requests = {
        "cpu": cpu,
        "memory": memory,
    }
    if disk:
        requests["ephemeral-storage"] = disk
    resources = {"requests": requests}
    if gpu:
        # nvidia.com/gpu is an extended resource: Kubernetes requires the
        # limit to be present and equal to the request, so it is set in both.
        requests["nvidia.com/gpu"] = gpu
        resources["limits"] = {"nvidia.com/gpu": gpu}
    return resources

# Constructs a Unified API resource for provisioning a Ray Cluster.
# This function generates a RayJob Custom Resource Definition (CRD) that defines the specifications for a Ray cluster.
# Refer to the RayJob CRD: https://github.com/michelangelo-ai/michelangelo/blob/main/proto/api/v2/ray_job.proto
#
# Parameters:
#     namespace (str):
#         - The Unified API namespace, also known as the Michelangelo Project ID.
#         - Example: "ma-dev-test"
#
#     image (str):
#         - The Docker image containing Ray, application code, and dependencies.
#         - Example: "127.0.0.1:5055/uber-usi/uber-one-michelangelo-sandbox:bkt1-produ-1719018451-45448"
#
#     head_resources (dict):
#         - Kubernetes ResourceRequirements for the Ray **head node** container.
#         - Reference: `container_resources` in this file.
#
#     worker_resources (dict):
#         - Kubernetes ResourceRequirements for the Ray **worker node** containers.
#         - Reference: `container_resources` in this file.
#
#     worker_instances (int):
#         - Number of Ray worker instances to launch.
#         - Must be a non-negative integer.
#
#     head_object_store_memory (int, optional):
#         - Object store memory for the head node, in bytes, passed verbatim to
#           `ray start --object-store-memory` via rayStartParams.
#
#     worker_object_store_memory (int, optional):
#         - Object store memory per worker node, in bytes, same mechanism.
#
#     debug_enabled (bool, optional):
#         - Enables debugging tools if set to True.
#         - Includes additional debugging utilities such as SYS_PTRACE capability.
#         - Defaults to False.
#
#     runtime_env (dict, optional):
#         - The runtime environment for the cluster. https://docs.ray.io/en/latest/ray-core/api/doc/ray.runtime_env.RuntimeEnv.html
#
# Returns:
#     dict: A dictionary representing the RayJob CRD.
def ray_cluster_spec(
        namespace,
        image,
        head_resources,
        worker_resources,
        worker_instances,
        head_object_store_memory = None,
        worker_object_store_memory = None,
        debug_enabled = False,
        runtime_env = None):
    ray_init_kwargs = os.environ.get("_RAY_INIT_KWARGS", {})
    ray_init_kwargs["runtime_env"] = runtime_env
    env = dict(COMMONS_ENV.items())
    env.update(RAY_ENV)
    env.update(os.environ)
    env.update({"_RAY_INIT_KWARGS": str(ray_init_kwargs)})
    env = [
        {"name": k, "value": v}
        for k, v in env.items()
    ]

    # rayStartParams pass through KubeRay verbatim as `ray start` flags, so
    # object store memory is forwarded here rather than as a pod resource.
    head_ray_start_params = {
        "block": "true",
        "dashboard-host": "0.0.0.0",
    }
    if head_object_store_memory:
        head_ray_start_params["object-store-memory"] = str(head_object_store_memory)
    worker_ray_start_params = {
        "block": "true",
        "dashboard-host": "0.0.0.0",
    }
    if worker_object_store_memory:
        worker_ray_start_params["object-store-memory"] = str(worker_object_store_memory)

    annotations = {}
    if debug_enabled:
        # Add SYS_PTRACE capability for profiling.
        annotations["michelangelo/profiling-ptrace-enabled"] = "true"

    return {
        "metadata": {
            "generateName": "uf-ray-",
            "namespace": namespace,
            "annotations": annotations,
        },
        "spec": {
            "user": {"name": USER_ID},
            "rayVersion": "2.3.1",  # Keeping original version
            "head": {
                "serviceType": "ClusterIP",
                "rayStartParams": head_ray_start_params,
                "pod": {
                    "spec": {
                        "volumes": [
                            {
                                "name": "ray",
                                "volumeSource": {
                                    "hostPath": {
                                        "path": "/tmp/ray",
                                    },
                                },
                            },
                        ],
                        "containers": [
                            {
                                "name": "head",
                                "resources": head_resources,
                                "image": image,  # Keeping original variable
                                "imagePullPolicy": IMAGE_PULL_POLICY,
                                "env": env,  # Keeping original variable
                                "envFrom": [
                                    {
                                        "configMapRef": {
                                            "localObjectReference": {
                                                "name": "michelangelo-config",
                                            },
                                        },
                                    },
                                ],
                                "volumeMounts": [
                                    {
                                        "name": "ray",
                                        "mountPath": "/tmp/ray",
                                    },
                                ],
                                "lifecycle": {
                                    "postStart": {
                                        "exec": {
                                            "command": ["/bin/sh", "-c", "echo", "'Initializing Ray Head'"],
                                        },
                                    },
                                },
                            },
                        ],
                    },
                },
            },
            "workers": [
                {
                    "minInstances": worker_instances,
                    "maxInstances": worker_instances,
                    "nodeType": "worker-group-1",
                    "objectStoreMemoryRatio": 0.0,
                    "rayStartParams": worker_ray_start_params,
                    "pod": {
                        "spec": {
                            "restartPolicy": "Never",
                            "containers": [
                                {
                                    "name": "worker",
                                    "resources": worker_resources,
                                    "image": image,
                                    "imagePullPolicy": IMAGE_PULL_POLICY,
                                    "env": env,
                                    "envFrom": [
                                        {
                                            "configMapRef": {
                                                "localObjectReference": {
                                                    "name": "michelangelo-config",
                                                },
                                            },
                                        },
                                    ],
                                    "lifecycle": {
                                        "postStart": {
                                            "exec": {
                                                "command": ["/bin/sh", "-c", "echo", "'Initializing Ray Worker'"],
                                            },
                                        },
                                    },
                                },
                            ],
                        },
                    },
                },
            ],
            "rayConf": {},
        },
    }

def ray_config(
        head_cpu = None,
        head_memory = None,
        head_disk = None,
        head_gpu = None,
        head_object_store_memory = None,
        worker_cpu = None,
        worker_memory = None,
        worker_disk = None,
        worker_gpu = None,
        worker_object_store_memory = None,
        worker_instances = None,
        breakpoint = None,
        runtime_env = None):
    config_overrides = {
        "head_cpu": head_cpu,
        "head_memory": head_memory,
        "head_disk": head_disk,
        "head_gpu": head_gpu,
        "head_object_store_memory": head_object_store_memory,
        "worker_cpu": worker_cpu,
        "worker_memory": worker_memory,
        "worker_disk": worker_disk,
        "worker_gpu": worker_gpu,
        "worker_object_store_memory": worker_object_store_memory,
        "worker_instances": worker_instances,
        "breakpoint": breakpoint,
        "runtime_env": runtime_env,
    }
    return {key: value for key, value in config_overrides.items() if value != None}
