"""Tests for the Ray cluster Starlark specification builder."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase


def _load_star_functions(*names: str, extra_globals: dict | None = None):
    """Load the named task.star functions with controlled globals."""
    task_path = Path(__file__).resolve().parents[1] / "task.star"
    tree = ast.parse(task_path.read_text(), filename=str(task_path))
    functions = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    assert len(functions) == len(names), f"missing one of {names} in task.star"
    module = ast.fix_missing_locations(ast.Module(body=functions, type_ignores=[]))
    globals_ = {
        "COMMONS_ENV": {},
        "IMAGE_PULL_POLICY": "Never",
        "RAY_ENV": {},
        "USER_ID": "test-user",
        "os": SimpleNamespace(environ={}),
    }
    if extra_globals:
        globals_.update(extra_globals)
    exec(compile(module, str(task_path), "exec"), globals_)
    return tuple(globals_[name] for name in names)


class TestContainerResources(TestCase):
    """Tests for container_resources()."""

    def setUp(self):
        """Load container_resources from task.star."""
        (self.container_resources,) = _load_star_functions("container_resources")

    def test_cpu_memory_only(self):
        """Without disk or gpu the dict has requests only."""
        resources = self.container_resources(cpu=2, memory="4Gi")

        self.assertEqual(resources, {"requests": {"cpu": 2, "memory": "4Gi"}})

    def test_disk_maps_to_ephemeral_storage(self):
        """Disk lands under the real k8s resource name, not diskSize."""
        resources = self.container_resources(cpu=2, memory="4Gi", disk="100Gi")

        self.assertEqual(resources["requests"]["ephemeral-storage"], "100Gi")
        self.assertNotIn("limits", resources)

    def test_gpu_sets_request_and_limit(self):
        """GPU is an extended resource, so request and limit must match."""
        resources = self.container_resources(cpu=2, memory="4Gi", gpu=1)

        self.assertEqual(resources["requests"]["nvidia.com/gpu"], 1)
        self.assertEqual(resources["limits"], {"nvidia.com/gpu": 1})

    def test_gpu_zero_adds_nothing(self):
        """gpu=0 (the default resolved value) must not emit gpu keys."""
        resources = self.container_resources(cpu=2, memory="4Gi", gpu=0)

        self.assertNotIn("nvidia.com/gpu", resources["requests"])
        self.assertNotIn("limits", resources)


class TestRayClusterSpec(TestCase):
    """Tests for ray_cluster_spec()."""

    def _build_spec(self, namespace: str = "default", **kwargs):
        (ray_cluster_spec,) = _load_star_functions("ray_cluster_spec")
        return ray_cluster_spec(
            namespace=namespace,
            image="test-image",
            head_resources=kwargs.pop(
                "head_resources", {"requests": {"cpu": 1, "memory": "1Gi"}}
            ),
            worker_resources=kwargs.pop(
                "worker_resources", {"requests": {"cpu": 1, "memory": "1Gi"}}
            ),
            worker_instances=kwargs.pop("worker_instances", 1),
            **kwargs,
        )

    def _head_container(self, spec):
        return spec["spec"]["head"]["pod"]["spec"]["containers"][0]

    def _worker_container(self, spec):
        return spec["spec"]["workers"][0]["pod"]["spec"]["containers"][0]

    def test_preserves_custom_namespace(self):
        """A project namespace is retained in cluster metadata."""
        spec = self._build_spec("ma-dev-test")

        self.assertEqual(spec["metadata"]["namespace"], "ma-dev-test")

    def test_preserves_default_namespace(self):
        """Default-namespace workflows remain unchanged."""
        spec = self._build_spec("default")

        self.assertEqual(spec["metadata"]["namespace"], "default")

    def test_resources_passed_through_verbatim(self):
        """The ResourceRequirements dicts land on the containers unchanged."""
        head = {
            "requests": {"cpu": 4, "memory": "8Gi", "nvidia.com/gpu": 2},
            "limits": {"nvidia.com/gpu": 2},
        }
        worker = {"requests": {"cpu": 2, "memory": "4Gi", "ephemeral-storage": "100Gi"}}
        spec = self._build_spec(head_resources=head, worker_resources=worker)

        self.assertEqual(self._head_container(spec)["resources"], head)
        self.assertEqual(self._worker_container(spec)["resources"], worker)

    def test_object_store_memory_reaches_ray_start_params(self):
        """Object store bytes are forwarded verbatim as a ray start flag."""
        spec = self._build_spec(
            head_object_store_memory=2_000_000_000,
            worker_object_store_memory=1_000_000_000,
        )

        self.assertEqual(
            spec["spec"]["head"]["rayStartParams"]["object-store-memory"],
            "2000000000",
        )
        self.assertEqual(
            spec["spec"]["workers"][0]["rayStartParams"]["object-store-memory"],
            "1000000000",
        )

    def test_object_store_memory_absent_by_default(self):
        """Without the parameter, rayStartParams stay exactly as before."""
        spec = self._build_spec()

        expected = {"block": "true", "dashboard-host": "0.0.0.0"}
        self.assertEqual(spec["spec"]["head"]["rayStartParams"], expected)
        self.assertEqual(spec["spec"]["workers"][0]["rayStartParams"], expected)


class _TaskHarness:
    """Runs the real task() from task.star with the plugin runtime stubbed out.

    Captures the cluster spec handed to execute_ray_task and the kwargs handed
    to process_terminated_job, so tests can assert on what task() plumbs
    downstream without standing up a Ray cluster.
    """

    _DEFAULT_DISK = "512Gi"

    def _run_task(
        self,
        environ: dict | None = None,
        cluster_log_url: str = "",
        **task_kwargs,
    ):
        captured = {}
        terminated = {}

        def process_terminated_job(**kwargs):
            terminated.update(kwargs)
            return False

        def execute_ray_task(**kwargs):
            captured.update(kwargs)
            return "SUCCEEDED", None, "http://cluster", cluster_log_url

        stubs = {
            "DEFAULT_RETRY_ATTEMPTS": 1,
            "RAY_DEFAULT_HEAD_CPU": "8",
            "RAY_DEFAULT_HEAD_MEMORY": "32Gi",
            "RAY_DEFAULT_HEAD_DISK": self._DEFAULT_DISK,
            "RAY_DEFAULT_HEAD_GPU": "0",
            "RAY_DEFAULT_WORKER_CPU": "8",
            "RAY_DEFAULT_WORKER_MEMORY": "32Gi",
            "RAY_DEFAULT_WORKER_DISK": self._DEFAULT_DISK,
            "RAY_DEFAULT_WORKER_GPU": "0",
            "RAY_DEFAULT_WORKER_INSTANCES": "1",
            "RAY_DEFAULT_GPU_SKU": "",
            "RAY_DEFAULT_ZONE": "",
            "TIME_FOMART": "%Y-%m-%dT%H:%M:%S",
            "TASK_STATE_SKIPPED": "SKIPPED",
            "CACHE_OPERATION_GET": "GET",
            "os": SimpleNamespace(environ=dict(environ or {})),
            "time": SimpleNamespace(
                time=lambda: 0.0,
                utc_format_seconds=lambda fmt, seconds: "2026-01-01T00:00:00",
            ),
            "get_task_name": lambda task_path, alias: "test-task",
            "get_cache_enabled": lambda *_args: (False, ""),
            "get_result_url": lambda: "s3://bucket/result.json",
            "get_task_image": lambda task_name: "test-image",
            "execute_ray_task": execute_ray_task,
            "process_terminated_job": process_terminated_job,
            "io_read_json": lambda url: {"ok": True},
            "report_progress": lambda **kwargs: None,
            "callable_object": lambda func: func,
        }
        task, _, _, _ = _load_star_functions(
            "task",
            "ray_cluster_spec",
            "container_resources",
            "ray_config",
            extra_globals=stubs,
        )
        result = task(task_path="examples.demo.train", **task_kwargs)()
        self.assertEqual(result, {"ok": True})
        self._terminated = terminated
        return captured["cluster"]


class TestTaskResourcePlumbing(_TaskHarness, TestCase):
    """End-to-end tests that task() forwards resources into the cluster spec.

    This is the exact regression surface of the silently-dropped gpu/disk/
    object-store settings.
    """

    def _containers(self, cluster):
        head = cluster["spec"]["head"]["pod"]["spec"]["containers"][0]
        worker = cluster["spec"]["workers"][0]["pod"]["spec"]["containers"][0]
        return head, worker

    def test_defaults_produce_cpu_memory_requests_only(self):
        """With no resource parameters the spec matches the old behavior."""
        cluster = self._run_task()

        head, worker = self._containers(cluster)
        self.assertEqual(head["resources"], {"requests": {"cpu": 8, "memory": "32Gi"}})
        self.assertEqual(
            worker["resources"], {"requests": {"cpu": 8, "memory": "32Gi"}}
        )
        self.assertNotIn(
            "object-store-memory", cluster["spec"]["head"]["rayStartParams"]
        )

    def test_explicit_resources_reach_the_pods(self):
        """gpu, disk and object store memory land where k8s and Ray read them."""
        cluster = self._run_task(
            head_gpu="1",
            head_disk="100Gi",
            head_object_store_memory=2000000000,
            worker_gpu="2",
            worker_disk="200Gi",
            worker_object_store_memory=1000000000,
        )

        head, worker = self._containers(cluster)
        self.assertEqual(head["resources"]["requests"]["nvidia.com/gpu"], 1)
        self.assertEqual(head["resources"]["limits"], {"nvidia.com/gpu": 1})
        self.assertEqual(head["resources"]["requests"]["ephemeral-storage"], "100Gi")
        self.assertEqual(worker["resources"]["requests"]["nvidia.com/gpu"], 2)
        self.assertEqual(worker["resources"]["limits"], {"nvidia.com/gpu": 2})
        self.assertEqual(worker["resources"]["requests"]["ephemeral-storage"], "200Gi")
        self.assertEqual(
            cluster["spec"]["head"]["rayStartParams"]["object-store-memory"],
            "2000000000",
        )
        self.assertEqual(
            cluster["spec"]["workers"][0]["rayStartParams"]["object-store-memory"],
            "1000000000",
        )

    def test_default_disk_is_not_forwarded(self):
        """Passing exactly the shipped default disk keeps requests unchanged."""
        cluster = self._run_task(head_disk=self._DEFAULT_DISK)

        head, _ = self._containers(cluster)
        self.assertNotIn("ephemeral-storage", head["resources"]["requests"])

    def test_env_override_gpu_reaches_the_pod(self):
        """A RAY_OVERRIDE_*_GPU env var flows through like the parameter."""
        cluster = self._run_task(
            environ={"RAY_OVERRIDE_HEAD_GPU.examples.demo.train": "2"}
        )

        head, _ = self._containers(cluster)
        self.assertEqual(head["resources"]["requests"]["nvidia.com/gpu"], 2)
        self.assertEqual(head["resources"]["limits"], {"nvidia.com/gpu": 2})


class TestTaskLogURL(_TaskHarness, TestCase):
    """task() must report the log URL published on the RayCluster CR.

    RayClusterStatus.log_url is rendered by the controller from the platform's
    logPersistence.logURLFormat and points at durable, post-mortem logs. The
    dashboard URL in status.job_url dies with the cluster, so it is only a
    fallback for when log persistence is switched off.
    """

    _CR_LOG_URL = "http://localhost:9090/browser/ma/logs/uf-ray-abc_ray/"

    def test_cr_log_url_is_reported(self):
        """The CR's logUrl reaches process_terminated_job verbatim."""
        self._run_task(cluster_log_url=self._CR_LOG_URL)

        self.assertEqual(self._terminated["log_url"], self._CR_LOG_URL)

    def test_falls_back_to_dashboard_when_log_persistence_disabled(self):
        """An empty logUrl (persistence off) falls back to the cluster URL."""
        self._run_task(cluster_log_url="")

        self.assertEqual(self._terminated["log_url"], "http://cluster")


class TestReportRayTaskResultLogURL(TestCase):
    """report_ray_task_result() stamps the persisted log URL on every report.

    task_log is what the control plane records as the substep's logUrl
    (executeworkflow.go copies TaskProgress.TaskLog into StepInfo.LogUrl), so a
    terminal report carrying the live dashboard URL leaves operators with a link
    that stops resolving the moment the cluster is reclaimed.
    """

    _LOG_URL = "http://localhost:9090/browser/ray-history/log/uf-ray-abc_default/"

    def _report(self, job_state: str):
        """Run report_ray_task_result for a job state, returning (state, report)."""
        reports = []
        self.created_cached_outputs = []

        def _create_cached_output(**kwargs):
            self.created_cached_outputs.append(kwargs)
            return {"metadata": {"name": "cached-1"}}

        stubs = {
            "TIME_FOMART": "%Y-%m-%dT%H:%M:%S",
            "TASK_STATE_SUCCEEDED": "SUCCEEDED",
            "TASK_STATE_KILLED": "KILLED",
            "TASK_STATE_FAILED": "FAILED",
            "CACHE_OPERATION_PUT": "PUT",
            "json": json,
            "time": SimpleNamespace(
                time=lambda: 0.0,
                utc_format_seconds=lambda fmt, seconds: "1970-01-01T00:00:00",
            ),
            "get_cache_keys": lambda *args: [],
            "create_cached_output": _create_cached_output,
            "report_progress": lambda **kwargs: reports.append(kwargs),
        }
        (report_ray_task_result,) = _load_star_functions(
            "report_ray_task_result",
            extra_globals=stubs,
        )
        state = report_ray_task_result(
            {"status": {"state": job_state}},
            "examples.demo.train",
            "train",
            self._LOG_URL,
            "1970-01-01T00:00:00",
            (),
            {},
            1,
            "v1",
            "demo",
            "s3://bucket/result.json",
        )
        self.assertEqual(len(reports), 1)
        return state, reports[0]

    def test_succeeded_reports_persisted_log_url(self):
        """A successful job's terminal report carries the CR log URL."""
        state, report = self._report("RAY_JOB_STATE_SUCCEEDED")

        self.assertEqual(state, "SUCCEEDED")
        self.assertEqual(report["task_log"], self._LOG_URL)

    def test_killed_reports_persisted_log_url(self):
        """A killed job's terminal report carries the CR log URL."""
        state, report = self._report("RAY_JOB_STATE_KILLED")

        self.assertEqual(state, "KILLED")
        self.assertEqual(report["task_log"], self._LOG_URL)

    def test_succeeded_publishes_cached_output(self):
        """A successful job publishes its cache record and reports its name."""
        _, report = self._report("RAY_JOB_STATE_SUCCEEDED")

        self.assertEqual(len(self.created_cached_outputs), 1)
        self.assertEqual(
            self.created_cached_outputs[0]["result_json_url"],
            "s3://bucket/result.json",
        )
        self.assertEqual(report["output"], "cached-1")

    def test_failed_and_killed_do_not_publish_cached_output(self):
        """No result is written on failure, so no cache record may point at it."""
        for job_state in ("RAY_JOB_STATE_FAILED", "RAY_JOB_STATE_KILLED"):
            with self.subTest(job_state=job_state):
                _, report = self._report(job_state)

                self.assertEqual(self.created_cached_outputs, [])
                self.assertEqual(report["output"], "")

    def test_failed_reports_persisted_log_url(self):
        """A failed job's terminal report carries the CR log URL.

        This is the branch that matters most: a failure is exactly when someone
        follows the link, and by then the cluster has already been torn down.
        """
        state, report = self._report("RAY_JOB_STATE_ERROR")

        self.assertEqual(state, "FAILED")
        self.assertEqual(report["task_log"], self._LOG_URL)


class TestExecuteRayTaskLogURL(TestCase):
    """execute_ray_task() must never report the dashboard URL as the task log.

    Exercises the real execute_ray_task and report_ray_task_result together
    against a RayCluster CR shaped like the sandbox's: status.logUrl populated
    by the controller, status.jobUrl absent. Before the fix every progress
    report carried the jobUrl fallback string, which is what operators saw in
    the pipeline run's substep logUrl.
    """

    _LOG_URL = "http://localhost:9090/browser/ray-history/log/uf-ray-tp8z5_default/"
    _JOB_URL_FALLBACK = "UAPI did not report RayJob URL"

    def _execute(self, status: dict):
        """Run execute_ray_task against a CR status, returning (result, reports)."""
        reports = []
        cluster = {
            "metadata": {"name": "uf-ray-tp8z5", "namespace": "california-housing"},
            "status": status,
        }

        stubs = {
            "DEFAULT_CREATE_CLUSTER_TIMEOUT_SECONDS": 600,
            "TIME_FOMART": "%Y-%m-%dT%H:%M:%S",
            "TASK_STATE_PENDING": "PENDING",
            "TASK_STATE_RUNNING": "RUNNING",
            "TASK_STATE_SUCCEEDED": "SUCCEEDED",
            "TASK_STATE_KILLED": "KILLED",
            "TASK_STATE_FAILED": "FAILED",
            "CACHE_OPERATION_PUT": "PUT",
            "json": json,
            "time": SimpleNamespace(
                time=lambda: 0.0,
                utc_format_seconds=lambda fmt, seconds: "1970-01-01T00:00:00",
                sleep=lambda seconds: None,
            ),
            "atexit": SimpleNamespace(
                register=lambda *args, **kwargs: None,
                unregister=lambda *args, **kwargs: None,
            ),
            "ray": SimpleNamespace(
                create_cluster=lambda cluster, timeout_seconds: {
                    "rayCluster": cluster,
                    "activityId": "activity-1",
                },
                create_job=lambda entrypoint, ray_job_namespace, ray_job_name: {
                    "status": {"state": "RAY_JOB_STATE_SUCCEEDED"}
                },
                terminate_cluster=lambda *args: None,
            ),
            "ray_job_entrypoint": lambda *args: "python -m run_task",
            "fail": lambda message: self.fail(message),
            "get_cache_keys": lambda *args: [],
            "create_cached_output": lambda **kwargs: {"metadata": {"name": "cached-1"}},
            "report_progress": lambda **kwargs: reports.append(kwargs),
        }
        execute_ray_task, _, _ = _load_star_functions(
            "execute_ray_task",
            "report_ray_task_result",
            "terminate_cluster",
            extra_globals=stubs,
        )
        result = execute_ray_task(
            task_path="examples.demo.train",
            task_name="train",
            cluster=cluster,
            cluster_namespace="california-housing",
            runtime_env={},
            start_time_formated_str="1970-01-01T00:00:00",
            result_url="s3://bucket/result.json",
            args=(),
            kwargs={},
            retry_attempt_id=1,
            total_retry_attempt=1,
            cache_version="v1",
            namespace="california-housing",
        )
        return result, reports

    def test_cr_log_url_replaces_the_job_url_everywhere(self):
        """With logUrl set and jobUrl absent, no report carries the fallback."""
        result, reports = self._execute({"logUrl": self._LOG_URL})
        _, _, cluster_url, cluster_log_url = result

        # The CR has no jobUrl, so cluster_url is the fallback string. That is
        # precisely the value that must not reach any progress report.
        self.assertEqual(cluster_url, self._JOB_URL_FALLBACK)
        self.assertEqual(cluster_log_url, self._LOG_URL)

        logs = [report["task_log"] for report in reports]
        self.assertNotIn(self._JOB_URL_FALLBACK, logs)
        self.assertEqual([log for log in logs if log], [self._LOG_URL] * 2)

    def test_falls_back_to_dashboard_when_log_persistence_disabled(self):
        """Without a CR logUrl the reports carry the dashboard URL."""
        _, reports = self._execute({"jobUrl": "http://dashboard:8265"})

        logs = [report["task_log"] for report in reports]
        self.assertEqual([log for log in logs if log], ["http://dashboard:8265"] * 2)


class TestExecuteRayTaskAnchor(TestCase):
    """Tests that execute_ray_task reports the right retry reset anchor.

    A manual retry resets the workflow to the step's first activity, so the
    anchor must be the cache-decision activity when one ran (so the retried
    task re-decides live) and only fall back to cluster creation otherwise.
    """

    _CLUSTER_ACTIVITY_ID = "create-cluster-7"

    def _run(self, first_activity_id: str, job_state: str = "RAY_JOB_STATE_SUCCEEDED"):
        reports = []
        registered = []
        terminated = []
        cluster = {
            "metadata": {"name": "ray-1", "namespace": "ma-dev-test"},
            "status": {"jobUrl": "http://cluster"},
        }
        job = {"spec": {"jobId": "job-1"}, "status": {"state": job_state}}
        ray = SimpleNamespace(
            create_cluster=lambda spec, timeout_seconds: {
                "rayCluster": cluster,
                "activityId": self._CLUSTER_ACTIVITY_ID,
            },
            create_job=lambda entrypoint, ray_job_namespace, ray_job_name: job,
            terminate_cluster=lambda *args: terminated.append(args),
        )
        atexit = SimpleNamespace(
            register=lambda func, *args: registered.append((func, args)),
            unregister=lambda func: None,
        )
        stubs = {
            "DEFAULT_CREATE_CLUSTER_TIMEOUT_SECONDS": 1,
            "TIME_FOMART": "%Y-%m-%dT%H:%M:%S",
            "TASK_STATE_PENDING": "PENDING",
            "TASK_STATE_RUNNING": "RUNNING",
            "TASK_STATE_SUCCEEDED": "SUCCEEDED",
            "TASK_STATE_FAILED": "FAILED",
            "TASK_STATE_KILLED": "KILLED",
            "CACHE_OPERATION_PUT": "PUT",
            "json": json,
            "ray": ray,
            "atexit": atexit,
            "time": SimpleNamespace(
                time=lambda: 0.0,
                utc_format_seconds=lambda fmt, seconds: "2026-01-01T00:00:00",
            ),
            "get_cache_keys": lambda *args: {"key": "k"},
            "create_cached_output": lambda **kwargs: {"metadata": {"name": "co-1"}},
            "report_progress": lambda **kwargs: reports.append(kwargs),
        }
        execute_ray_task, _, _, _ = _load_star_functions(
            "execute_ray_task",
            "report_ray_task_result",
            "terminate_cluster",
            "ray_job_entrypoint",
            extra_globals=stubs,
        )
        result = execute_ray_task(
            task_path="examples.demo.train",
            task_name="train",
            cluster={},
            cluster_namespace="ma-dev-test",
            runtime_env={},
            start_time_formated_str="2026-01-01T00:00:00",
            result_url="s3://bucket/result.json",
            args=[1],
            kwargs={"a": 2},
            retry_attempt_id=1,
            total_retry_attempt=1,
            cache_version="run-1",
            namespace="ma-dev-test",
            first_activity_id=first_activity_id,
        )
        return result, reports, registered, terminated

    def test_cache_decision_activity_is_the_anchor(self):
        """When a cache decision ran, every report keeps its activity ID."""
        result, reports, registered, terminated = self._run("decide-3")

        self.assertEqual(result[0], "SUCCEEDED")
        # (job_state, job, cluster_url, cluster_log_url): no CR logUrl here.
        self.assertEqual(result[2:], ("http://cluster", ""))
        self.assertEqual({r["first_activity_id"] for r in reports}, {"decide-3"})
        self.assertEqual(
            [r["task_state"] for r in reports], ["PENDING", "RUNNING", "SUCCEEDED"]
        )
        self.assertEqual(reports[-1]["output"], "co-1")
        # The atexit fallback reporter must carry the same anchor.
        before = len(reports)
        registered[-1][0]()
        self.assertEqual(len(reports), before + 1)
        self.assertEqual(reports[-1]["first_activity_id"], "decide-3")
        self.assertEqual(terminated[-1][-1], "TERMINATION_TYPE_SUCCEEDED")

    def test_falls_back_to_cluster_creation_without_decision(self):
        """Explicit cache_enabled=True skips the decision, so creation anchors."""
        _, reports, registered, _ = self._run("")

        self.assertEqual(reports[0]["first_activity_id"], "")
        self.assertEqual(
            {r["first_activity_id"] for r in reports[1:]}, {self._CLUSTER_ACTIVITY_ID}
        )
        before = len(reports)
        registered[-1][0]()
        self.assertEqual(len(reports), before + 1)
        self.assertEqual(reports[-1]["first_activity_id"], self._CLUSTER_ACTIVITY_ID)

    def test_failed_job_reports_failure_with_anchor(self):
        """A failed job still reports with the anchor and terminates as failed."""
        result, reports, _, terminated = self._run("decide-3", "RAY_JOB_STATE_FAILED")

        self.assertEqual(result[0], "FAILED")
        self.assertEqual(reports[-1]["task_state"], "FAILED")
        self.assertEqual(reports[-1]["first_activity_id"], "decide-3")
        self.assertEqual(terminated[-1][-1], "TERMINATION_TYPE_FAILED")


class TestTaskCachedResult(TestCase):
    """A cache hit is only honoured when its stored result can still be read."""

    _CACHED_URL = "s3://bucket/cache/old.json"

    def _run(self, found: bool):
        progress = []
        executed = []

        def execute_ray_task(**kwargs):
            executed.append(kwargs)
            return "SUCCEEDED", None, "http://cluster", ""

        def io_read_json_if_exists(url):
            self.assertEqual(url, self._CACHED_URL)
            return (True, {"cached": True}) if found else (False, None)

        stubs = {
            "DEFAULT_RETRY_ATTEMPTS": 1,
            "RAY_DEFAULT_HEAD_CPU": "8",
            "RAY_DEFAULT_HEAD_MEMORY": "32Gi",
            "RAY_DEFAULT_HEAD_DISK": "512Gi",
            "RAY_DEFAULT_HEAD_GPU": "0",
            "RAY_DEFAULT_WORKER_CPU": "8",
            "RAY_DEFAULT_WORKER_MEMORY": "32Gi",
            "RAY_DEFAULT_WORKER_DISK": "512Gi",
            "RAY_DEFAULT_WORKER_GPU": "0",
            "RAY_DEFAULT_WORKER_INSTANCES": "1",
            "RAY_DEFAULT_GPU_SKU": "",
            "RAY_DEFAULT_ZONE": "",
            "TIME_FOMART": "%Y-%m-%dT%H:%M:%S",
            "TASK_STATE_SKIPPED": "SKIPPED",
            "CACHE_OPERATION_GET": "GET",
            "CACHE_OPERATION_PUT": "PUT",
            "os": SimpleNamespace(environ={}),
            "time": SimpleNamespace(
                time=lambda: 0.0,
                utc_format_seconds=lambda fmt, seconds: "2026-01-01T00:00:00",
            ),
            "get_task_name": lambda task_path, alias: "test-task",
            "get_cache_enabled": lambda *_args: (True, ""),
            "get_cache_keys": lambda *_args: {"k": "v"},
            "get_cached_output": lambda namespace, keys: {
                "metadata": {"name": "uf-vars-old"},
                "spec": {"storageUri": self._CACHED_URL},
            },
            "io_read_json_if_exists": io_read_json_if_exists,
            "create_cached_output": lambda **kwargs: {
                "metadata": {"name": "uf-vars-new"}
            },
            "get_result_url": lambda: "s3://bucket/result.json",
            "get_task_image": lambda task_name: "test-image",
            "execute_ray_task": execute_ray_task,
            "process_terminated_job": lambda **kwargs: False,
            "io_read_json": lambda url: {"ok": True},
            "report_progress": lambda **kwargs: progress.append(kwargs),
            "callable_object": lambda func: func,
        }
        task, _, _, _ = _load_star_functions(
            "task",
            "ray_cluster_spec",
            "container_resources",
            "ray_config",
            extra_globals=stubs,
        )
        result = task(task_path="examples.demo.train")()
        return result, [p.get("task_state") for p in progress], executed

    def test_cached_result_present_skips_the_task(self):
        """A readable cached result is returned and the task is reported SKIPPED."""
        result, states, executed = self._run(found=True)
        self.assertEqual(result, {"cached": True})
        self.assertEqual(states, ["SKIPPED"])
        self.assertEqual(executed, [])

    def test_missing_cached_result_runs_the_task(self):
        """A record whose stored result is gone is a miss: no SKIPPED, the task runs."""
        result, states, executed = self._run(found=False)
        self.assertEqual(result, {"ok": True})
        self.assertNotIn("SKIPPED", states)
        self.assertEqual(len(executed), 1)
