import base64
import io
import json
import os
import tarfile
import unittest
from unittest.mock import patch

from michelangelo.uniflow.core import workflow
from michelangelo.uniflow.core.file_sync import DefaultFileSync, tarball_content_digest
from michelangelo.uniflow.core.remote_run import RemoteRun, RemoteRunTemporal

_test_env = {
    "UFC_CADENCE_DOMAIN": "default",
    "UFC_CADENCE_TASK_LIST": "default",
    "UFC_CADENCE_WORKFLOW_TYPE": "starlark",
}


@workflow()
def my_workflow(spec: dict):
    """Minimal Uniflow workflow function for testing purposes.
    """
    print(spec)
    return 0


class Test(unittest.TestCase):
    @patch("subprocess.run")
    @patch.dict(os.environ, _test_env)
    def test_main_minimal_command(self, subprocess_run):
        """This test case verifies the remote run command with a minimal set of arguments.
        """
        subprocess_run.return_value.stdout = ""
        subprocess_run.return_value.stderr = ""
        # Provide a minimal set of the arguments required to run the workflow in the remote mode.

        rr = RemoteRun(
            fn=my_workflow,
            image="test-container-registry:8000/test-image:latest",
            storage_url="hdfs://test_storage",
        )
        rr.yes = True
        rr.run()

        subprocess_run.assert_called_once()

        cmd = subprocess_run.call_args.args[0]  # The downstream subprocess command.
        self.assertIsInstance(cmd, list)

        # Assert the command.
        # Ensure the command runs the Cadence CLI with the "workflow start" subcommand.
        self.assertEqual(cmd[0], "cadence")
        self.assertEqual(cmd.index("workflow"), cmd.index("start") - 1)

        # Parse command line arguments
        domain = cmd[cmd.index("--domain") + 1]
        tasklist = cmd[cmd.index("--tasklist") + 1]
        workflow_type = cmd[cmd.index("--workflow_type") + 1]
        execution_timeout = cmd[cmd.index("--execution_timeout") + 1]
        workflow_id = cmd[cmd.index("--workflow_id") + 1]
        workflow_input = cmd[cmd.index("--input") + 1]

        # Assert Cadence Service configuration
        self.assertEqual("default", domain)
        self.assertEqual("default", tasklist)
        self.assertEqual("starlark", workflow_type)
        self.assertTrue(execution_timeout.isdigit())
        self.assertTrue(my_workflow.__name__ in workflow_id)

        # Parse workflow input further
        tarball, entrypoint_file, entrypoint_fn, args, keywords, env, _ = (
            workflow_input.split("\n")
        )

        # Assert input parts. All parts must be JSON serialized.
        # Tarball is a JSON string containing tarball bytes in base64.
        self.assertTrue(tarball.startswith('"'))
        self.assertTrue(tarball.endswith('"'))
        self.assertTrue(base64.b64decode(tarball[1:-1], validate=True))

        # Entrypoint information is not required in the input because the tarball contains the default entrypoint info,
        # such as entrypoint file and function name.
        self.assertEqual('""', entrypoint_file)
        self.assertEqual('""', entrypoint_fn)

        # By default, there are no arguments nor keywords provided for the workflow function execution.
        self.assertEqual("[]", args)  # Empty argument list[Any]
        self.assertEqual("[]", keywords)  # Empty keyword list[tuple[str, Any]]

        # User did not provide any environment variables, however, the task image and storage URL are set by the CLI.
        env_dict = json.loads(env)
        expected_env = {
            "UF_TASK_IMAGE": "test-container-registry:8000/test-image:latest",
            "UF_STORAGE_URL": "hdfs://test_storage",
        }
        self.assertDictEqual(expected_env, env_dict)

    @patch("subprocess.run")
    @patch.dict(os.environ, _test_env)
    def test_main_workflow_args(self, subprocess_run):
        """This test case verifies that user-provided arguments and environment variables are properly encoded
        and passed to the Cadence workflow execution input.
        """
        subprocess_run.return_value.stdout = ""
        subprocess_run.return_value.stderr = ""
        # Run my_workflow with arguments and environment variables.
        # Users may provide multiple arguments encoded in JSON. Example:
        #
        #       --args '[1, 2, 3]' '{"key": "value"}' '3.14' 'true' '"test"' 'null'
        #
        # Users may provide multiple environment variables encoded as KEY=VALUE. Example:
        #
        #       --env 'FOO=BAR' 'FIZ=BAZ'

        rr = RemoteRun(
            fn=my_workflow,
            image="test-container-registry:8000/test-image:latest",
            storage_url="hdfs://test_storage",
        )
        rr.args = [{"key": "value"}, "test"]
        rr.environ.update(
            {
                "FOO": "BAR",
                "FIZ": "BAZ",
            }
        )
        rr.yes = True
        rr.run()

        subprocess_run.assert_called_once()

        cmd = subprocess_run.call_args.args[0]  # The downstream subprocess command.
        self.assertIsInstance(cmd, list)

        # Parse Cadence workflow execution input
        workflow_input = cmd[cmd.index("--input") + 1]
        _, _, _, args, _, env, _ = workflow_input.split("\n")

        # Assert that user-provided arguments are passed to the workflow input.
        args_list = json.loads(args)
        expected_args = [
            {"key": "value"},
            "test",
        ]
        self.assertEqual(expected_args, args_list)

        # Assert that user-provided environment variables are passed to the workflow input.
        # Expected environment variables: CLI-provided + user-provided.
        env_dict = json.loads(env)
        expected_env = {
            "UF_TASK_IMAGE": "test-container-registry:8000/test-image:latest",
            "UF_STORAGE_URL": "hdfs://test_storage",
            "FOO": "BAR",
            "FIZ": "BAZ",
        }
        self.assertEqual(expected_env, env_dict)


_IMAGE = "test-container-registry:8000/test-image:latest"


def _tarball() -> bytes:
    """Build a gzipped tarball holding one changed file."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("a.py")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"a"))
    return buffer.getvalue()


_TARBALL = _tarball()


def _cadence_environ(cmd):
    """Decode the environment from a Cadence CLI command."""
    workflow_input = cmd[cmd.index("--input") + 1]
    _, _, _, _, _, env, _ = workflow_input.split("\n")
    return json.loads(env)


def _temporal_environ(cmd):
    """Decode the environment, the last input, from a Temporal CLI command."""
    inputs = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "--input"]
    return json.loads(inputs[-1])


@patch("subprocess.run")
@patch.object(DefaultFileSync, "upload_tarball")
@patch.object(DefaultFileSync, "create_diff_tarball_bytes")
class TestFileSyncEnviron(unittest.TestCase):
    """The workflow environment tells the worker which synced code a run uses."""

    def _submitted_cmd(self, remote_run_class, subprocess_run, file_sync=True):
        subprocess_run.return_value.stdout = ""
        subprocess_run.return_value.stderr = ""
        rr = remote_run_class(
            fn=my_workflow, image=_IMAGE, storage_url="hdfs://test_storage"
        )
        rr.file_sync = file_sync
        rr.yes = True
        rr.run()
        return subprocess_run.call_args.args[0]

    def _assert_points_at_uploaded_tarball(self, environ, upload_tarball):
        uploaded_to = upload_tarball.call_args.args[1]
        self.assertEqual(environ["UF_FILE_SYNC_TARBALL_URL"], uploaded_to)
        self.assertEqual(
            environ["UF_FILE_SYNC_DIGEST"], tarball_content_digest(_TARBALL)
        )

    @patch.dict(os.environ, _test_env)
    def test_cadence_run_carries_tarball_url_and_digest(
        self, create_tarball, upload_tarball, subprocess_run
    ):
        """A Cadence run sends the worker the synced code's URL and digest."""
        create_tarball.return_value = _TARBALL

        environ = _cadence_environ(self._submitted_cmd(RemoteRun, subprocess_run))

        self._assert_points_at_uploaded_tarball(environ, upload_tarball)

    def test_temporal_run_carries_tarball_url_and_digest(
        self, create_tarball, upload_tarball, subprocess_run
    ):
        """A Temporal run sends the worker the synced code's URL and digest."""
        create_tarball.return_value = _TARBALL

        environ = _temporal_environ(
            self._submitted_cmd(RemoteRunTemporal, subprocess_run)
        )

        self._assert_points_at_uploaded_tarball(environ, upload_tarball)

    def _assert_no_file_sync(self, environ, upload_tarball):
        upload_tarball.assert_not_called()
        self.assertNotIn("UF_FILE_SYNC_TARBALL_URL", environ)
        self.assertNotIn("UF_FILE_SYNC_DIGEST", environ)

    @patch.dict(os.environ, _test_env)
    def test_cadence_run_without_local_changes_sets_no_file_sync_environ(
        self, create_tarball, upload_tarball, subprocess_run
    ):
        """With nothing to sync, a Cadence run looks like one without file sync."""
        create_tarball.return_value = None

        environ = _cadence_environ(self._submitted_cmd(RemoteRun, subprocess_run))

        self._assert_no_file_sync(environ, upload_tarball)

    def test_temporal_run_without_local_changes_sets_no_file_sync_environ(
        self, create_tarball, upload_tarball, subprocess_run
    ):
        """With nothing to sync, a Temporal run looks like one without file sync."""
        create_tarball.return_value = None

        environ = _temporal_environ(
            self._submitted_cmd(RemoteRunTemporal, subprocess_run)
        )

        self._assert_no_file_sync(environ, upload_tarball)

    @patch.dict(os.environ, _test_env)
    def test_cadence_run_with_file_sync_off_uploads_nothing(
        self, create_tarball, upload_tarball, subprocess_run
    ):
        """Local changes stay local when a Cadence run does not ask for file sync."""
        create_tarball.return_value = _TARBALL

        cmd = self._submitted_cmd(RemoteRun, subprocess_run, file_sync=False)

        self._assert_no_file_sync(_cadence_environ(cmd), upload_tarball)

    def test_temporal_run_with_file_sync_off_uploads_nothing(
        self, create_tarball, upload_tarball, subprocess_run
    ):
        """Local changes stay local when a Temporal run does not ask for file sync."""
        create_tarball.return_value = _TARBALL

        cmd = self._submitted_cmd(RemoteRunTemporal, subprocess_run, file_sync=False)

        self._assert_no_file_sync(_temporal_environ(cmd), upload_tarball)

    @patch.dict(os.environ, _test_env)
    def test_file_sync_compares_local_code_with_the_run_image(
        self, create_tarball, upload_tarball, subprocess_run
    ):
        """Local changes are found by comparing with the image the run uses."""
        create_tarball.return_value = _TARBALL

        for remote_run_class in (RemoteRun, RemoteRunTemporal):
            with (
                self.subTest(remote_run_class=remote_run_class.__name__),
                patch(
                    "michelangelo.uniflow.core.remote_run.DefaultFileSync",
                    wraps=DefaultFileSync,
                ) as file_sync_class,
            ):
                self._submitted_cmd(remote_run_class, subprocess_run)

                file_sync_class.assert_called_once_with(docker_image=_IMAGE)
