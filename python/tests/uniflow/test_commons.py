"""Unit tests for the shared SparkJob-CRD helpers in commons.star.

Uses the same AST-extraction technique as
michelangelo/uniflow/plugins/ray/tests/ray_cluster_spec_test.py to unit test
individual Starlark functions without needing the full Starlark runtime.
"""

import ast
import hashlib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

COMMONS_PATH = (
    Path(__file__).resolve().parents[2] / "michelangelo" / "uniflow" / "commons.star"
)


class StarlarkFailError(Exception):
    """Raised by the stubbed Starlark fail() builtin used in these tests."""


def _fail(*args):
    raise StarlarkFailError(" ".join(str(a) for a in args))


def _starlark_type(value):
    """Mimic Starlark's type(), which returns type names as strings."""
    if value is None:
        return "NoneType"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, dict):
        return "dict"
    if isinstance(value, list):
        return "list"
    if isinstance(value, str):
        return "string"
    if isinstance(value, int):
        return "int"
    return type(value).__name__


def _base_globals():
    """Stub globals for the Starlark builtins commons.star's job functions use."""
    return {
        "fail": _fail,
        "type": _starlark_type,
        "print": lambda *a, **k: None,
        "TASK_STATE_PENDING": "PENDING",
        "TASK_STATE_RUNNING": "RUNNING",
        "TASK_STATE_SUCCEEDED": "SUCCEEDED",
        "TASK_STATE_FAILED": "FAILED",
        "TASK_STATE_KILLED": "KILLED",
        "TIME_FOMART": "%Y-%m-%d %H:%M:%S",
        "time": SimpleNamespace(
            time=lambda: 0,
            utc_format_seconds=lambda fmt, secs: "2024-01-01 00:00:00",
        ),
        "spark": SimpleNamespace(
            succeeded_condition_type="Succeeded",
            killed_condition_type="Killed",
            running_condition_type="Running",
        ),
        "atexit": SimpleNamespace(register=MagicMock(), unregister=MagicMock()),
        "report_progress": MagicMock(),
    }


def _load_commons_functions(*names, globals_=None):
    """Load one or more top-level functions from commons.star by name.

    Functions are compiled together so cross-calls between them (e.g.
    execute_spark_crd_job calling report_spark_crd_job_terminated) resolve
    against the same namespace.
    """
    tree = ast.parse(COMMONS_PATH.read_text(), filename=str(COMMONS_PATH))
    nodes = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    module = ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[]))
    globals_ = dict(globals_ or _base_globals())
    exec(compile(module, str(COMMONS_PATH), "exec"), globals_)
    return globals_


def _load_commons_function(name):
    """Load a single top-level function from commons.star by name."""
    return _load_commons_functions(name)[name]


class TestGetCacheEnabled(unittest.TestCase):
    """Tests for get_cache_enabled()."""

    def _load(self, decision=None, environ=None):
        self.backend = MagicMock(return_value=decision or {})
        globals_ = _base_globals()
        globals_.update(
            {
                "CACHE_ENABLED_ENV": "CACHE_ENABLED",
                "CACHE_ENABLED_TRUE": "true",
                "CACHE_ENABLED_FALSE": "false",
                "os": SimpleNamespace(environ=dict(environ or {})),
                "cachedoutput": SimpleNamespace(
                    should_override_cache_for_retry=self.backend
                ),
            }
        )
        return _load_commons_functions("get_cache_enabled", globals_=globals_)[
            "get_cache_enabled"
        ]

    def _call(self, get_cache_enabled, cache_enabled=False):
        return get_cache_enabled(cache_enabled, "my_task", "ma-dev-test", "pkg.my_task")

    def test_explicit_true_skips_the_backend(self):
        """An explicit True is honored as-is and reports no decision activity."""
        get_cache_enabled = self._load()

        self.assertEqual(self._call(get_cache_enabled, True), (True, ""))
        self.backend.assert_not_called()

    def test_retry_override_wins_and_returns_its_activity(self):
        """A live retry decision overrides the env and anchors on its activity."""
        get_cache_enabled = self._load(
            decision={"has_override": True, "use_cache": True, "activity_id": "7"},
            environ={"CACHE_ENABLED": "false"},
        )

        self.assertEqual(self._call(get_cache_enabled), (True, "7"))
        self.backend.assert_called_once_with(
            namespace="ma-dev-test", task_path="pkg.my_task", task_name="my_task"
        )

    def test_retry_target_keeps_cache_off(self):
        """The retried task itself gets use_cache False despite the env."""
        get_cache_enabled = self._load(
            decision={"has_override": True, "use_cache": False, "activity_id": "7"},
            environ={"CACHE_ENABLED": "true"},
        )

        self.assertEqual(self._call(get_cache_enabled), (False, "7"))

    def test_no_override_falls_back_to_task_env(self):
        """Without a retry the per-task env wins over the global one."""
        get_cache_enabled = self._load(
            decision={"has_override": False, "activity_id": "7"},
            environ={"CACHE_ENABLED": "true", "CACHE_ENABLED_my_task": "false"},
        )

        self.assertEqual(self._call(get_cache_enabled), (False, "7"))

    def test_no_override_falls_back_to_global_env(self):
        """Without a retry or per-task env, the global env decides."""
        get_cache_enabled = self._load(
            decision={"has_override": False, "activity_id": "7"},
            environ={"CACHE_ENABLED": "true"},
        )

        self.assertEqual(self._call(get_cache_enabled), (True, "7"))

    def test_no_override_and_no_env_defaults_off(self):
        """A missing decision and env leave caching disabled."""
        get_cache_enabled = self._load(decision={})

        self.assertEqual(self._call(get_cache_enabled), (False, ""))


def _blake2b_hex(value, digest_size):
    """Mimic the worker's hashlib.blake2b_hex builtin."""
    return hashlib.blake2b(value.encode(), digest_size=digest_size).hexdigest()


class TestGetCacheVersion(unittest.TestCase):
    """Tests for get_cache_version()."""

    IMAGE = "registry/my-workflow:latest"
    TARBALL_URL = "s3://default/uniflow/file-sync-1.tar.gz"

    def _cache_version(self, environ=None, cache_version=None, image=IMAGE):
        globals_ = _base_globals()
        globals_.update(
            {
                "CACHE_VERSION_ENV": "CACHE_VERSION",
                "LABEL_VALUE_SIZE_LIMIT": 60,
                "CACHE_KEY_RANDOM_PREFIX_DIGEST_SIZE": 4,
                "os": SimpleNamespace(
                    environ={"UF_TASK_IMAGE": image, **(environ or {})}
                ),
                "hashlib": SimpleNamespace(blake2b_hex=_blake2b_hex),
            }
        )
        get_cache_version = _load_commons_functions(
            "get_cache_version",
            "get_task_image",
            "get_file_sync_identity",
            "get_label_value",
            globals_=globals_,
        )["get_cache_version"]
        return get_cache_version(cache_version, "my_task", "GET")

    def _synced_cache_version(self, digest, tarball_url=TARBALL_URL, image=IMAGE):
        return self._cache_version(
            environ={
                "UF_FILE_SYNC_TARBALL_URL": tarball_url,
                "UF_FILE_SYNC_DIGEST": digest,
            },
            image=image,
        )

    def test_default_without_file_sync_is_the_image_hash(self):
        """Without file sync the default version is the hash of the image alone."""
        self.assertEqual(self._cache_version(), _blake2b_hex(self.IMAGE, 16))

    def test_file_sync_differs_from_the_bare_image(self):
        """A run with synced files does not share results with the bare image."""
        self.assertNotEqual(
            self._synced_cache_version("digest-1"), self._cache_version()
        )

    def test_different_synced_files_differ(self):
        """Two runs with different synced files do not share results."""
        self.assertNotEqual(
            self._synced_cache_version("digest-1"),
            self._synced_cache_version("digest-2"),
        )

    def test_same_synced_files_in_another_upload_match(self):
        """Uploading the same files again still hits the earlier results."""
        self.assertEqual(
            self._synced_cache_version("digest-1"),
            self._synced_cache_version(
                "digest-1", "s3://default/uniflow/file-sync-2.tar.gz"
            ),
        )

    def test_same_synced_files_on_another_image_differ(self):
        """Synced files are applied on top of an image, so the image still counts."""
        self.assertNotEqual(
            self._synced_cache_version("digest-1", image="registry/my-workflow:1"),
            self._synced_cache_version("digest-1", image="registry/my-workflow:2"),
        )

    def test_image_and_synced_files_cannot_be_confused(self):
        """Characters moved from the image to the digest or url change the version."""
        for name in ("UF_FILE_SYNC_DIGEST", "UF_FILE_SYNC_TARBALL_URL"):
            with self.subTest(identified_by=name):
                url = {"UF_FILE_SYNC_TARBALL_URL": self.TARBALL_URL}

                self.assertNotEqual(
                    self._cache_version({**url, name: "bc"}, image="a"),
                    self._cache_version({**url, name: "c"}, image="ab"),
                )

    def test_file_sync_without_a_digest_never_matches_another_upload(self):
        """A tarball of unknown content is only trusted to match itself."""
        first = self._cache_version(
            environ={"UF_FILE_SYNC_TARBALL_URL": self.TARBALL_URL}
        )
        second = self._cache_version(
            environ={
                "UF_FILE_SYNC_TARBALL_URL": "s3://default/uniflow/file-sync-2.tar.gz"
            }
        )

        self.assertNotEqual(first, self._cache_version())
        self.assertNotEqual(first, second)

    def test_null_digest_counts_as_no_digest(self):
        """A JSON null digest falls back to the tarball url like a missing one."""
        url_only = {"UF_FILE_SYNC_TARBALL_URL": self.TARBALL_URL}

        self.assertEqual(
            self._cache_version({**url_only, "UF_FILE_SYNC_DIGEST": None}),
            self._cache_version(url_only),
        )

    def test_digest_without_a_tarball_is_ignored(self):
        """A run that syncs no files keeps the bare image's cache version."""
        no_tarball = (
            {},
            {"UF_FILE_SYNC_TARBALL_URL": ""},
            {"UF_FILE_SYNC_TARBALL_URL": None},
        )
        for tarball_url in no_tarball:
            with self.subTest(tarball_url=tarball_url):
                environ = {**tarball_url, "UF_FILE_SYNC_DIGEST": "digest-1"}

                self.assertEqual(self._cache_version(environ), self._cache_version())

    def test_explicit_cache_version_ignores_file_sync(self):
        """A version the user set stays under the user's control."""
        environ = {
            "UF_FILE_SYNC_TARBALL_URL": self.TARBALL_URL,
            "UF_FILE_SYNC_DIGEST": "digest-1",
        }

        self.assertEqual(self._cache_version(environ, cache_version="v1"), "v1")
        self.assertEqual(
            self._cache_version({**environ, "CACHE_VERSION": "from-env"}), "from-env"
        )
        self.assertEqual(
            self._cache_version({**environ, "CACHE_VERSION_GET_my_task": "task-env"}),
            "task-env",
        )


class TestGetPythonpath(unittest.TestCase):
    """Tests for get_pythonpath()."""

    def _pythonpath(self, environ):
        globals_ = _base_globals()
        globals_["os"] = SimpleNamespace(environ=environ)
        get_pythonpath = _load_commons_functions("get_pythonpath", globals_=globals_)[
            "get_pythonpath"
        ]
        return get_pythonpath()

    def test_synced_run_loads_the_file_sync_hook(self):
        """A run with synced files puts sitecustomize.py on the path."""
        environ = {"UF_FILE_SYNC_TARBALL_URL": "s3://default/uniflow/sync.tar.gz"}

        self.assertEqual(
            self._pythonpath(environ), "/app:/app/michelangelo/uniflow/core"
        )

    def test_run_without_a_tarball_url_keeps_the_default_path(self):
        """A missing, empty or JSON null tarball url is a run without synced files."""
        for environ in ({}, {"UF_FILE_SYNC_TARBALL_URL": ""}):
            with self.subTest(environ=environ):
                self.assertEqual(self._pythonpath(environ), "/app")

        self.assertEqual(self._pythonpath({"UF_FILE_SYNC_TARBALL_URL": None}), "/app")


class TestGetJobLogUrl(unittest.TestCase):
    """Tests for get_job_log_url()."""

    def setUp(self):
        """Load the function under test fresh for each test."""
        self.get_job_log_url = _load_commons_function("get_job_log_url")

    def test_builds_url_when_prefix_and_job_name_present(self):
        """A configured prefix and job name produce a full log URL."""
        url = self.get_job_log_url(
            "https://logs.example.com/spark", "uniflow-sp-abc123"
        )

        self.assertEqual(url, "https://logs.example.com/spark/uniflow-sp-abc123.log")

    def test_empty_when_prefix_missing(self):
        """No prefix means no generated log URL."""
        self.assertEqual(self.get_job_log_url("", "uniflow-sp-abc123"), "")
        self.assertEqual(self.get_job_log_url(None, "uniflow-sp-abc123"), "")

    def test_empty_when_job_name_missing(self):
        """No job name means no generated log URL."""
        self.assertEqual(self.get_job_log_url("https://logs.example.com/spark", ""), "")


class TestBuildSparkCrdJob(unittest.TestCase):
    """Tests for build_spark_crd_job(), shared by spark_task and scala_task."""

    def setUp(self):
        """Load the function under test fresh for each test."""
        self.build_spark_crd_job = _load_commons_function("build_spark_crd_job")

    def _build(self, **overrides):
        kwargs = {
            "image": "test-image:latest",
            "main_file": "/app/run_task.py",
            "main_class": "com.uber.Main",
            "main_args": [],
            "driver_resource": {"cpu": 1, "memory": "1Gi"},
            "executor_resource": {"cpu": 1, "memory": "1Gi"},
            "executor_instances": 2,
            "generate_name_prefix": "uniflow-sp-",
            "env": [{"name": "FOO", "value": "bar"}],
        }
        kwargs.update(overrides)
        return self.build_spark_crd_job(**kwargs)

    def test_spark_job_shape(self):
        """spark_task's parameterization produces the expected SparkJob CRD."""
        job = self._build(
            generate_name_prefix="uniflow-sp-",
            main_args=["--result-url", "s3://default/result.json"],
        )

        self.assertEqual(job["kind"], "SparkJob")
        self.assertEqual(job["metadata"]["generateName"], "uniflow-sp-")
        self.assertEqual(job["spec"]["mainApplicationFile"], "/app/run_task.py")
        expected_args = ["--result-url", "s3://default/result.json"]
        self.assertEqual(job["spec"]["mainArgs"], expected_args)
        self.assertEqual(job["spec"]["driver"]["pod"]["image"], "test-image:latest")
        self.assertEqual(job["spec"]["executor"]["pod"]["image"], "test-image:latest")
        self.assertEqual(job["spec"]["executor"]["instances"], 2)

    def test_scala_job_has_no_main_args(self):
        """scala_task's parameterization submits no mainArgs (JAR-only)."""
        job = self._build(generate_name_prefix="uniflow-sc-", main_args=[])

        self.assertEqual(job["metadata"]["generateName"], "uniflow-sc-")
        self.assertEqual(job["spec"]["mainArgs"], [])

    def test_env_and_resources_propagate_to_driver_and_executor(self):
        """Caller-supplied env and resources reach both driver and executor pods."""
        env = [{"name": "FOO", "value": "bar"}]
        driver_resource = {"cpu": 2, "memory": "2Gi"}
        executor_resource = {"cpu": 4, "memory": "4Gi"}

        job = self._build(
            env=env,
            driver_resource=driver_resource,
            executor_resource=executor_resource,
        )

        self.assertEqual(job["spec"]["driver"]["pod"]["env"], env)
        self.assertEqual(job["spec"]["executor"]["pod"]["env"], env)
        self.assertEqual(job["spec"]["driver"]["pod"]["resource"], driver_resource)
        self.assertEqual(job["spec"]["executor"]["pod"]["resource"], executor_resource)

    def test_uses_michelangelo_config_configmap(self):
        """Driver and executor pods both pull env from michelangelo-config."""
        job = self._build()

        driver_pod = job["spec"]["driver"]["pod"]
        executor_pod = job["spec"]["executor"]["pod"]
        driver_ref = driver_pod["envFrom"][0]["configMapRef"]
        executor_ref = executor_pod["envFrom"][0]["configMapRef"]
        driver_ref = driver_ref["localObjectReference"]
        executor_ref = executor_ref["localObjectReference"]

        self.assertEqual(driver_ref["name"], "michelangelo-config")
        self.assertEqual(executor_ref["name"], "michelangelo-config")


def _condition(condition_type, status, message="", reason=""):
    return {
        "type": condition_type,
        "status": status,
        "message": message,
        "reason": reason,
    }


class TestReportSparkCrdJobTerminated(unittest.TestCase):
    """Tests for report_spark_crd_job_terminated()."""

    def setUp(self):
        """Load the function under test fresh for each test."""
        ns = _load_commons_functions(
            "get_job_log_url", "report_spark_crd_job_terminated"
        )
        self.report_terminated = ns["report_spark_crd_job_terminated"]

    def _call(self, job, unexpected_exit=False, job_name=""):
        return self.report_terminated(
            job,
            task_name="my_task",
            task_path="pkg.my_task",
            start_time_formatted_str="2024-01-01 00:00:00",
            retry_attempt_id=0,
            first_activity_id="act-1",
            job_label="Spark",
            log_url_prefix="",
            unexpected_exit=unexpected_exit,
            job_name=job_name,
        )

    def test_not_a_dict_returns_failed(self):
        """A non-dict job (e.g. None) is treated as failed."""
        self.assertEqual(self._call(None), "FAILED")

    def test_no_matching_conditions_returns_empty(self):
        """A job with no succeeded/killed conditions reports no terminal state."""
        job = {"status": {"statusConditions": []}}

        self.assertEqual(self._call(job), "")

    def test_killed_condition_true_returns_killed(self):
        """A true killed condition reports and returns TASK_STATE_KILLED."""
        job = {
            "status": {
                "statusConditions": [_condition("Killed", "CONDITION_STATUS_TRUE")]
            }
        }

        self.assertEqual(self._call(job), "KILLED")

    def test_succeeded_condition_true_returns_succeeded(self):
        """A true succeeded condition reports and returns TASK_STATE_SUCCEEDED."""
        job = {
            "status": {
                "statusConditions": [_condition("Succeeded", "CONDITION_STATUS_TRUE")]
            }
        }

        self.assertEqual(self._call(job), "SUCCEEDED")

    def test_succeeded_condition_false_returns_failed(self):
        """A false succeeded condition reports and returns TASK_STATE_FAILED."""
        job = {
            "status": {
                "statusConditions": [
                    _condition(
                        "Succeeded",
                        "CONDITION_STATUS_FALSE",
                        message="boom",
                        reason="OOM",
                    )
                ]
            }
        }

        self.assertEqual(self._call(job), "FAILED")

    def test_unexpected_exit_on_failure_raises(self):
        """unexpected_exit=True on a failed job raises via the fail() builtin."""
        job = {
            "status": {
                "statusConditions": [_condition("Succeeded", "CONDITION_STATUS_FALSE")]
            }
        }

        with self.assertRaises(StarlarkFailError):
            self._call(job, unexpected_exit=True)


class TestCheckSparkCrdJobFinalStateAtWorkflowExit(unittest.TestCase):
    """Tests for check_spark_crd_job_final_state_at_workflow_exit()."""

    def setUp(self):
        """Load the function under test, with a controllable spark.sensor_job."""
        self.globals_ = _base_globals()
        ns = _load_commons_functions(
            "get_job_log_url",
            "report_spark_crd_job_terminated",
            "check_spark_crd_job_final_state_at_workflow_exit",
            globals_=self.globals_,
        )
        self.check_final_state = ns["check_spark_crd_job_final_state_at_workflow_exit"]

    def _call(self, final_job):
        self.globals_["spark"].sensor_job = MagicMock(return_value=final_job)
        return self.check_final_state(
            {"metadata": {"name": "uniflow-sp-abc"}},
            task_name="my_task",
            task_path="pkg.my_task",
            start_time_formatted_str="2024-01-01 00:00:00",
            retry_attempt_id=0,
            first_activity_id="act-1",
            job_label="Spark",
            log_url_prefix="",
        )

    def test_senses_job_then_reports_success_without_raising(self):
        """A succeeded final state is reported without raising."""
        job = {
            "status": {
                "statusConditions": [_condition("Succeeded", "CONDITION_STATUS_TRUE")]
            }
        }

        self._call(job)

        self.globals_["spark"].sensor_job.assert_called_once()

    def test_senses_job_then_raises_on_unexpected_failure(self):
        """A failed final state raises, since this runs at workflow exit."""
        job = {
            "status": {
                "statusConditions": [_condition("Succeeded", "CONDITION_STATUS_FALSE")]
            }
        }

        with self.assertRaises(StarlarkFailError):
            self._call(job)


class TestExecuteSparkCrdJob(unittest.TestCase):
    """Tests for execute_spark_crd_job()."""

    def setUp(self):
        """Load the function under test, with controllable spark.* mocks."""
        self.globals_ = _base_globals()
        ns = _load_commons_functions(
            "get_job_log_url",
            "report_spark_crd_job_terminated",
            "check_spark_crd_job_final_state_at_workflow_exit",
            "execute_spark_crd_job",
            globals_=self.globals_,
        )
        self.execute = ns["execute_spark_crd_job"]

    def _call(self, spark_crd_job, retry_attempt_id=1, **kwargs):
        return self.execute(
            namespace="ma-dev-test",
            task_name="my_task",
            task_path="pkg.my_task",
            spark_crd_job=spark_crd_job,
            start_time_formatted_str="2024-01-01 00:00:00",
            retry_attempt_id=retry_attempt_id,
            total_retry_attempt=3,
            job_label="Spark",
            log_url_prefix="",
            **kwargs,
        )

    def _reported_first_activity_ids(self):
        # Reports pass the anchor as first_activity_id (job created) or as
        # activity_id (running / terminated); both must carry the same value.
        return {
            call.kwargs.get("first_activity_id") or call.kwargs.get("activity_id")
            for call in self.globals_["report_progress"].call_args_list
        }

    def test_job_creation_failure_raises(self):
        """A None sparkJob from create_job reports failure and raises."""
        spark = self.globals_["spark"]
        spark.create_job = MagicMock(
            return_value={"sparkJob": None, "activityId": "act-1"}
        )

        with self.assertRaises(StarlarkFailError):
            self._call({"kind": "SparkJob"})

    def test_happy_path_submits_senses_and_reports_success(self):
        """A job that runs to completion returns SUCCEEDED and the terminal job."""
        spark = self.globals_["spark"]
        created_job = {"metadata": {"name": "uniflow-sp-abc"}, "status": {}}
        running_job = {"status": {"jobUrl": "https://driver.example.com"}}
        terminated_job = {
            "status": {
                "statusConditions": [_condition("Succeeded", "CONDITION_STATUS_TRUE")]
            }
        }

        spark.create_job = MagicMock(
            return_value={"sparkJob": created_job, "activityId": "act-1"}
        )
        spark.sensor_job = MagicMock(side_effect=[running_job, terminated_job])

        job_state, final_job = self._call({"kind": "SparkJob"})

        self.assertEqual(job_state, "SUCCEEDED")
        self.assertEqual(final_job, terminated_job)
        self.assertEqual(spark.sensor_job.call_count, 2)
        self.globals_["atexit"].register.assert_called_once()
        self.globals_["atexit"].unregister.assert_called_once()

    def test_cache_decision_activity_is_the_retry_anchor(self):
        """When a cache decision ran, its activity id anchors every report."""
        spark = self.globals_["spark"]
        created_job = {"metadata": {"name": "uniflow-sp-abc"}, "status": {}}
        terminated_job = {
            "status": {
                "statusConditions": [_condition("Succeeded", "CONDITION_STATUS_TRUE")]
            }
        }
        spark.create_job = MagicMock(
            return_value={"sparkJob": created_job, "activityId": "act-1"}
        )
        running_job = {"status": {"jobUrl": "https://driver.example.com"}}
        spark.sensor_job = MagicMock(
            side_effect=[running_job, terminated_job, terminated_job]
        )

        self._call({"kind": "SparkJob"}, first_activity_id="decide-1")

        self.assertEqual(self._reported_first_activity_ids(), {"decide-1"})
        # The exit hook must report with the same anchor.
        reports = self.globals_["report_progress"].call_args_list
        before = len(reports)
        self.globals_["atexit"].register.call_args.args[0]()
        self.assertEqual(len(reports), before + 1)
        self.assertEqual(reports[-1].kwargs["activity_id"], "decide-1")

    def test_job_creation_anchors_without_cache_decision(self):
        """Without a cache decision the job creation activity is the anchor."""
        spark = self.globals_["spark"]
        created_job = {"metadata": {"name": "uniflow-sp-abc"}, "status": {}}
        terminated_job = {
            "status": {
                "statusConditions": [_condition("Succeeded", "CONDITION_STATUS_TRUE")]
            }
        }
        spark.create_job = MagicMock(
            return_value={"sparkJob": created_job, "activityId": "act-1"}
        )
        running_job = {"status": {"jobUrl": "https://driver.example.com"}}
        spark.sensor_job = MagicMock(side_effect=[running_job, terminated_job])

        self._call({"kind": "SparkJob"})

        self.assertEqual(self._reported_first_activity_ids(), {"act-1"})

    def _run_failed_attempt(self, retry_attempt_id):
        spark = self.globals_["spark"]
        created_job = {"metadata": {"name": "uniflow-sp-abc"}, "status": {}}
        running_job = {"status": {"jobUrl": "https://driver.example.com"}}
        terminated_job = {
            "status": {
                "statusConditions": [_condition("Succeeded", "CONDITION_STATUS_FALSE")]
            }
        }
        spark.create_job = MagicMock(
            return_value={"sparkJob": created_job, "activityId": "act-1"}
        )
        spark.sensor_job = MagicMock(side_effect=[running_job, terminated_job])

        job_state, final_job = self._call(
            {"kind": "SparkJob"}, retry_attempt_id=retry_attempt_id
        )

        self.assertEqual(job_state, "FAILED")
        self.assertEqual(final_job, terminated_job)

    def test_failed_attempt_before_a_retry_unregisters_its_atexit_hook(self):
        """A failed attempt that a retry follows removes its own exit hook.

        A hook that stays fails the workflow at exit, also when the retry
        succeeded.
        """
        self._run_failed_attempt(retry_attempt_id=2)

        atexit = self.globals_["atexit"]
        atexit.unregister.assert_called_once_with(atexit.register.call_args.args[0])

    def test_last_failed_attempt_keeps_its_atexit_hook(self):
        """The last failed attempt keeps its hook, which reports the reason."""
        self._run_failed_attempt(retry_attempt_id=3)

        atexit = self.globals_["atexit"]
        atexit.register.assert_called_once()
        atexit.unregister.assert_not_called()

        self.globals_["spark"].sensor_job = MagicMock(
            return_value={
                "status": {
                    "statusConditions": [
                        _condition(
                            "Succeeded",
                            "CONDITION_STATUS_FALSE",
                            message="driver exited 1",
                            reason="JobFailed",
                        )
                    ]
                }
            }
        )
        with self.assertRaisesRegex(StarlarkFailError, "JobFailed driver exited 1"):
            atexit.register.call_args.args[0]()

    def test_unknown_final_state_keeps_its_atexit_hook(self):
        """A job whose terminal state the sensor never read keeps its hook.

        The sensor gives no job when each of its calls fails. The job can
        still run, so the hook must check it at workflow exit.
        """
        spark = self.globals_["spark"]
        created_job = {"metadata": {"name": "uniflow-sp-abc"}, "status": {}}
        spark.create_job = MagicMock(
            return_value={"sparkJob": created_job, "activityId": "act-1"}
        )
        spark.sensor_job = MagicMock(side_effect=[{"status": {}}, None])

        job_state, _ = self._call({"kind": "SparkJob"}, retry_attempt_id=2)

        self.assertEqual(job_state, "FAILED")
        atexit = self.globals_["atexit"]
        atexit.register.assert_called_once()
        atexit.unregister.assert_not_called()

    def test_killed_job_unregisters_its_atexit_hook(self):
        """A killed job is reported, so its exit hook has no more work."""
        spark = self.globals_["spark"]
        created_job = {"metadata": {"name": "uniflow-sp-abc"}, "status": {}}
        terminated_job = {
            "status": {
                "statusConditions": [_condition("Killed", "CONDITION_STATUS_TRUE")]
            }
        }
        spark.create_job = MagicMock(
            return_value={"sparkJob": created_job, "activityId": "act-1"}
        )
        spark.sensor_job = MagicMock(side_effect=[{"status": {}}, terminated_job])

        job_state, _ = self._call({"kind": "SparkJob"}, retry_attempt_id=3)

        self.assertEqual(job_state, "KILLED")
        atexit = self.globals_["atexit"]
        atexit.unregister.assert_called_once_with(atexit.register.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
