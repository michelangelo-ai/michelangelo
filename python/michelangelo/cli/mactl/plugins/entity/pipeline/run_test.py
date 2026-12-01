"""Unit tests for pipeline run plugin.

Tests helper functions for pipeline run generation.
"""

from argparse import ArgumentParser
from datetime import datetime, timezone
from inspect import Parameter, Signature
from unittest import TestCase
from unittest.mock import MagicMock, patch

from google.protobuf.json_format import MessageToDict
from grpc import RpcError, StatusCode

from michelangelo.cli.mactl.crd import CRD
from michelangelo.cli.mactl.plugins.entity.pipeline.run import (
    _build_notifications,
    _split_csv,
    add_function_signature,
    convert_crd_metadata_pipeline_run,
    generate_pipeline_run_name,
    generate_pipeline_run_object,
    generate_run,
    parse_params,
    parse_resume_from,
)
from michelangelo.gen.api.v2.pipeline_pb2 import PipelineManifest
from michelangelo.gen.api.v2.pipeline_run_svc_pb2 import (
    CreatePipelineRunRequest,
    CreatePipelineRunResponse,
)
from michelangelo.gen.api.v2.pipeline_svc_pb2 import GetPipelineResponse


class PipelineRunTest(TestCase):
    """Tests for pipeline run plugin."""

    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.uuid")
    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.datetime")
    def test_generate_pipeline_run_name(self, mock_datetime, mock_uuid):
        """Test pipeline run name format: run-YYYYMMDD-HHMMSS-{uuid8}."""
        mock_datetime.now.return_value = datetime(
            2026, 4, 2, 14, 30, 22, tzinfo=timezone.utc
        )
        mock_uuid.uuid4.return_value = MagicMock()
        mock_uuid.uuid4.return_value.__str__ = (
            lambda x: "abc123de-f456-7890-1234-567890abcdef"
        )

        result = generate_pipeline_run_name()

        self.assertEqual(result, "run-20260402-143022-abc123de")
        self.assertEqual(len(result), 28)
        mock_datetime.now.assert_called_once()
        mock_uuid.uuid4.assert_called_once()

    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.get_user_name")
    def test_generate_pipeline_run_object_basic(self, mock_get_user_name):
        """Test basic pipeline run object generation."""
        mock_get_user_name.return_value = "test-user"

        result = generate_pipeline_run_object(
            run_name="run-123-abc",
            pipeline_name="test-pipeline",
            namespace="test-ns",
        )

        # Verify structure
        self.assertIn("typeMeta", result)
        self.assertEqual(result["typeMeta"]["kind"], "PipelineRun")
        self.assertEqual(result["typeMeta"]["apiVersion"], "michelangelo.api/v2")

        self.assertIn("metadata", result)
        self.assertEqual(result["metadata"]["name"], "run-123-abc")
        self.assertEqual(result["metadata"]["namespace"], "test-ns")

        self.assertIn("spec", result)
        self.assertEqual(result["spec"]["pipeline"]["name"], "test-pipeline")
        self.assertEqual(result["spec"]["pipeline"]["namespace"], "test-ns")
        self.assertEqual(result["spec"]["actor"]["name"], "test-user")
        mock_get_user_name.assert_called_once()

        # Verify no resume spec when resume_from not provided
        self.assertNotIn("resume", result["spec"])

    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.parse_resume_from")
    def test_generate_pipeline_run_object_with_resume_from(self, mock_parse):
        """Test pipeline run object generation with resume_from."""
        mock_resume_spec = {
            "pipelineRun": {"name": "previous-run", "namespace": "test-ns"},
            "resumeFrom": ["step-1"],
        }
        mock_parse.return_value = mock_resume_spec

        result = generate_pipeline_run_object(
            run_name="run-123-abc",
            pipeline_name="test-pipeline",
            namespace="test-ns",
            resume_from="previous-run:step-1",
        )

        # Verify parse_resume_from was called with correct args
        mock_parse.assert_called_once_with("previous-run:step-1", "test-ns")

        # Verify the returned resume spec was added to result
        self.assertIn("resume", result["spec"])
        self.assertEqual(result["spec"]["resume"], mock_resume_spec)

    def test_parse_resume_from_with_step_name(self):
        """Test parsing resume_from with step name."""
        result = parse_resume_from("pipeline-run-123:my-step", "test-ns")

        self.assertIsNotNone(result)
        self.assertEqual(result["pipelineRun"]["name"], "pipeline-run-123")
        self.assertEqual(result["pipelineRun"]["namespace"], "test-ns")
        self.assertEqual(result["resumeFrom"], ["my-step"])

    def test_parse_resume_from_without_step_name(self):
        """Test parsing resume_from without step name."""
        result = parse_resume_from("pipeline-run-123", "test-ns")

        self.assertIsNotNone(result)
        self.assertEqual(result["pipelineRun"]["name"], "pipeline-run-123")
        self.assertEqual(result["pipelineRun"]["namespace"], "test-ns")
        self.assertEqual(result["resumeFrom"], [])

    def test_parse_resume_from_empty_string(self):
        """Test parsing empty resume_from returns None."""
        result = parse_resume_from("", "test-ns")

        self.assertIsNone(result)

    def test_parse_resume_from_none(self):
        """Test parsing None resume_from returns None."""
        result = parse_resume_from(None, "test-ns")

        self.assertIsNone(result)

    def test_convert_crd_metadata_pipeline_run_invalid_input(self):
        """Test that invalid input raises ValueError."""
        mock_crd_class = MagicMock()

        with self.assertRaises(ValueError) as context:
            convert_crd_metadata_pipeline_run("not a dict", mock_crd_class, None)

        self.assertIn("Expected a dictionary", str(context.exception))

    def test_convert_crd_metadata_pipeline_run_missing_namespace(self):
        """Test that missing namespace raises ValueError."""
        yaml_dict = {"name": "test-pipeline"}
        mock_crd_class = MagicMock()

        with self.assertRaises(ValueError) as context:
            convert_crd_metadata_pipeline_run(yaml_dict, mock_crd_class, None)

        self.assertIn("--namespace is required", str(context.exception))

    def test_convert_crd_metadata_pipeline_run_missing_name(self):
        """Test that missing name raises ValueError."""
        yaml_dict = {"namespace": "test-ns"}
        mock_crd_class = MagicMock()

        with self.assertRaises(ValueError) as context:
            convert_crd_metadata_pipeline_run(yaml_dict, mock_crd_class, None)

        self.assertIn("--name is required", str(context.exception))

    @patch(
        "michelangelo.cli.mactl.plugins.entity.pipeline.run.generate_pipeline_run_name"
    )
    @patch(
        "michelangelo.cli.mactl.plugins.entity.pipeline.run.generate_pipeline_run_object"
    )
    def test_convert_crd_metadata_pipeline_run_basic(
        self, mock_generate_obj, mock_generate_name
    ):
        """Test basic conversion of CRD metadata for pipeline run."""
        yaml_dict = {
            "namespace": "test-ns",
            "name": "test-pipeline",
        }
        mock_crd_class = MagicMock()

        mock_generate_name.return_value = "run-123-abc"
        mock_pipeline_run = {
            "metadata": {"name": "run-123-abc"},
            "spec": {},
        }
        mock_generate_obj.return_value = mock_pipeline_run

        result = convert_crd_metadata_pipeline_run(yaml_dict, mock_crd_class, None)

        # Verify result wraps pipeline_run
        self.assertIn("pipeline_run", result)
        self.assertIs(result["pipeline_run"], mock_pipeline_run)

        # Verify generate_pipeline_run_name was called
        mock_generate_name.assert_called_once()

        # Verify generate_pipeline_run_object was called correctly
        mock_generate_obj.assert_called_once_with(
            run_name="run-123-abc",
            pipeline_name="test-pipeline",
            namespace="test-ns",
            resume_from=None,
            notify_slack=None,
            notify_email=None,
            notify_on=None,
            parameter_map=None,
        )

    @patch(
        "michelangelo.cli.mactl.plugins.entity.pipeline.run.generate_pipeline_run_name"
    )
    @patch(
        "michelangelo.cli.mactl.plugins.entity.pipeline.run.generate_pipeline_run_object"
    )
    def test_convert_crd_metadata_pipeline_run_with_resume_from(
        self, mock_generate_obj, mock_generate_name
    ):
        """Test conversion with resume_from parameter."""
        yaml_dict = {
            "namespace": "test-ns",
            "name": "test-pipeline",
            "resume_from": "previous-run:step-1",
        }
        mock_crd_class = MagicMock()

        mock_generate_name.return_value = "run-123-abc"
        mock_pipeline_run = {"metadata": {}, "spec": {}}
        mock_generate_obj.return_value = mock_pipeline_run

        convert_crd_metadata_pipeline_run(yaml_dict, mock_crd_class, None)

        # Verify resume_from was passed to generate_pipeline_run_object
        mock_generate_obj.assert_called_once_with(
            run_name="run-123-abc",
            pipeline_name="test-pipeline",
            namespace="test-ns",
            resume_from="previous-run:step-1",
            notify_slack=None,
            notify_email=None,
            notify_on=None,
            parameter_map=None,
        )

    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.get_service_name")
    @patch(
        "michelangelo.cli.mactl.plugins.entity.pipeline.run.get_methods_from_service"
    )
    @patch(
        "michelangelo.cli.mactl.plugins.entity.pipeline.run.get_message_class_by_name"
    )
    def test_generate_run_executes_auto_detection(
        self, mock_get_message_class, mock_get_methods, mock_get_service_name
    ):
        """Test that generate_run() executes get_service_name with fallback."""
        # Create mock CRD
        mock_crd = MagicMock()
        mock_crd.metadata = [("rpc-caller", "test")]

        # Create mock channel
        mock_channel = MagicMock()

        # Mock get_service_name to return a service name
        mock_get_service_name.return_value = "michelangelo.api.v2.PipelineRunService"

        # Create mock method
        mock_method = MagicMock()
        mock_method.input_type = ".michelangelo.api.v2.CreatePipelineRunRequest"
        mock_method.output_type = ".michelangelo.api.v2.CreatePipelineRunResponse"

        # Mock get_methods_from_service
        mock_methods = {"CreatePipelineRun": mock_method}
        mock_pool = MagicMock()
        mock_get_methods.return_value = (mock_methods, mock_pool)

        # Mock get_message_class_by_name
        mock_input_class = MagicMock()
        mock_output_class = MagicMock()
        mock_get_message_class.side_effect = [mock_input_class, mock_output_class]

        # Call generate_run - this will execute line 93
        generate_run(mock_crd, mock_channel)

        # Verify get_service_name was called with correct parameters
        mock_get_service_name.assert_called_once_with(
            mock_channel,
            mock_crd.metadata,
            "PipelineRunService",
            fallback="michelangelo.api.v2.PipelineRunService",
        )

        # Verify get_methods_from_service was called
        mock_get_methods.assert_called_once_with(
            mock_channel, "michelangelo.api.v2.PipelineRunService", mock_crd.metadata
        )

    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.get_service_name")
    @patch(
        "michelangelo.cli.mactl.plugins.entity.pipeline.run.get_methods_from_service"
    )
    @patch(
        "michelangelo.cli.mactl.plugins.entity.pipeline.run.get_message_class_by_name"
    )
    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.ParseDict")
    def test_run_func_prints_and_returns_response(
        self,
        mock_parse_dict,
        mock_get_message_class,
        mock_get_methods,
        mock_get_service_name,
    ):
        """Test that the generated run_func prints and returns the gRPC response."""
        mock_get_service_name.return_value = "michelangelo.api.v2.PipelineRunService"

        mock_method = MagicMock()
        mock_method.input_type = ".michelangelo.api.v2.CreatePipelineRunRequest"
        mock_method.output_type = ".michelangelo.api.v2.CreatePipelineRunResponse"
        mock_pool = MagicMock()
        mock_get_methods.return_value = ({"CreatePipelineRun": mock_method}, mock_pool)

        mock_input_class = MagicMock()
        mock_output_class = MagicMock()
        mock_get_message_class.side_effect = [mock_input_class, mock_output_class]

        mock_response = MagicMock()
        mock_channel = MagicMock()
        mock_channel.unary_unary.return_value.return_value = mock_response

        mock_crd = MagicMock()
        mock_crd.metadata = [("rpc-caller", "test")]
        mock_crd.func_crd_metadata_converter.return_value = {"pipeline_run": {}}
        mock_crd._read_signatures.return_value = Signature(
            [
                Parameter("self", Parameter.POSITIONAL_OR_KEYWORD),
                Parameter("namespace", Parameter.POSITIONAL_OR_KEYWORD),
                Parameter("name", Parameter.POSITIONAL_OR_KEYWORD),
                Parameter("resume_from", Parameter.POSITIONAL_OR_KEYWORD, default=None),
            ]
        )

        generate_run(mock_crd, mock_channel)

        with patch("builtins.print") as mock_print:
            mock_crd.run(namespace="test-ns", name="test-pipeline")
            mock_print.assert_called_once_with(mock_response)

    # ------------------------------------------------------------------
    # Notification tests
    # ------------------------------------------------------------------

    def test_build_notifications_slack(self):
        """Test _build_notifications with Slack destinations."""
        result = _build_notifications(notify_slack=["@sally.lee", "#ml-alerts"])

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["notificationType"], "NOTIFICATION_TYPE_SLACK")
        self.assertEqual(result[0]["slackDestinations"], ["@sally.lee", "#ml-alerts"])
        self.assertEqual(result[0]["resourceType"], "RESOURCE_TYPE_PIPELINE_RUN")
        # All 4 event types by default
        self.assertEqual(len(result[0]["eventTypes"]), 4)

    def test_build_notifications_email(self):
        """Test _build_notifications with email addresses."""
        result = _build_notifications(notify_email=["a@x.com", "b@x.com"])

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["notificationType"], "NOTIFICATION_TYPE_EMAIL")
        self.assertEqual(result[0]["emails"], ["a@x.com", "b@x.com"])

    def test_build_notifications_both(self):
        """Test _build_notifications with both Slack and email."""
        result = _build_notifications(
            notify_slack=["@user"],
            notify_email=["user@example.com"],
        )

        self.assertEqual(len(result), 2)
        types = {n["notificationType"] for n in result}
        self.assertEqual(
            types,
            {"NOTIFICATION_TYPE_SLACK", "NOTIFICATION_TYPE_EMAIL"},
        )

    def test_build_notifications_none(self):
        """Test _build_notifications with no flags returns empty list."""
        result = _build_notifications()
        self.assertEqual(result, [])

    def test_build_notifications_custom_notify_on(self):
        """Test _build_notifications with custom --notify-on event types."""
        result = _build_notifications(
            notify_slack=["#alerts"],
            notify_on=["FAILED", "KILLED"],
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0]["eventTypes"],
            [
                "EVENT_TYPE_PIPELINE_RUN_STATE_FAILED",
                "EVENT_TYPE_PIPELINE_RUN_STATE_KILLED",
            ],
        )

    def test_build_notifications_single_notify_on(self):
        """Test _build_notifications with a single --notify-on value."""
        result = _build_notifications(
            notify_email=["oncall@example.com"],
            notify_on=["FAILED"],
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0]["eventTypes"],
            ["EVENT_TYPE_PIPELINE_RUN_STATE_FAILED"],
        )

    def test_build_notifications_started_event(self):
        """Test _build_notifications with STARTED event type."""
        result = _build_notifications(
            notify_slack=["#alerts"],
            notify_on=["STARTED"],
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0]["eventTypes"],
            ["EVENT_TYPE_PIPELINE_RUN_STATE_STARTED"],
        )

    def test_build_notifications_started_with_terminal_events(self):
        """Test _build_notifications with STARTED combined with terminal events."""
        result = _build_notifications(
            notify_email=["oncall@example.com"],
            notify_on=["STARTED", "FAILED", "SUCCEEDED"],
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0]["eventTypes"],
            [
                "EVENT_TYPE_PIPELINE_RUN_STATE_STARTED",
                "EVENT_TYPE_PIPELINE_RUN_STATE_FAILED",
                "EVENT_TYPE_PIPELINE_RUN_STATE_SUCCEEDED",
            ],
        )

    def test_build_notifications_defaults_exclude_started(self):
        """Test that default event types do not include STARTED."""
        result = _build_notifications(notify_slack=["#alerts"])
        self.assertEqual(len(result), 1)
        self.assertNotIn(
            "EVENT_TYPE_PIPELINE_RUN_STATE_STARTED",
            result[0]["eventTypes"],
        )
        self.assertEqual(len(result[0]["eventTypes"]), 4)

    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.get_user_name")
    def test_generate_pipeline_run_object_with_notifications(self, mock_get_user_name):
        """Test pipeline run object includes notifications."""
        mock_get_user_name.return_value = "test-user"

        result = generate_pipeline_run_object(
            run_name="run-123",
            pipeline_name="test-pipeline",
            namespace="test-ns",
            notify_slack=["@sally.lee", "#ml-team"],
            notify_email=["oncall@example.com"],
            notify_on=["FAILED", "SUCCEEDED"],
        )

        self.assertIn("notifications", result["spec"])
        notifs = result["spec"]["notifications"]
        self.assertEqual(len(notifs), 2)

        slack_notif = next(
            n for n in notifs if n["notificationType"] == "NOTIFICATION_TYPE_SLACK"
        )
        self.assertEqual(slack_notif["slackDestinations"], ["@sally.lee", "#ml-team"])
        self.assertEqual(
            slack_notif["eventTypes"],
            [
                "EVENT_TYPE_PIPELINE_RUN_STATE_FAILED",
                "EVENT_TYPE_PIPELINE_RUN_STATE_SUCCEEDED",
            ],
        )

    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.get_user_name")
    def test_generate_pipeline_run_object_no_notifications(self, mock_get_user_name):
        """Test pipeline run object has no notifications field when flags absent."""
        mock_get_user_name.return_value = "test-user"

        result = generate_pipeline_run_object(
            run_name="run-123",
            pipeline_name="test-pipeline",
            namespace="test-ns",
        )

        self.assertNotIn("notifications", result["spec"])

    def test_build_notifications_empty_string_destinations_filtered(self):
        """Test that empty-string destinations are filtered out."""
        result = _build_notifications(notify_slack=["", " ", "#valid"])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["slackDestinations"], ["#valid"])

    def test_build_notifications_all_empty_destinations(self):
        """Test that all-empty destinations produce no notifications."""
        result = _build_notifications(notify_slack=["", "  "])
        self.assertEqual(result, [])

    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run._LOG")
    def test_build_notifications_notify_on_without_destinations_warns(self, mock_log):
        """Test that --notify-on without destinations logs a warning."""
        result = _build_notifications(notify_on=["FAILED"])
        self.assertEqual(result, [])
        mock_log.warning.assert_called_once()
        self.assertIn("--notify-on", mock_log.warning.call_args[0][0])

    # ------------------------------------------------------------------
    # Comma-separated value tests
    # ------------------------------------------------------------------

    def test_split_csv_basic(self):
        """Test _split_csv splits comma-separated values."""
        self.assertEqual(_split_csv(["a,b,c"]), ["a", "b", "c"])

    def test_split_csv_mixed_repeat_and_csv(self):
        """Test _split_csv handles mix of repeated and comma-separated."""
        self.assertEqual(_split_csv(["a", "b,c"]), ["a", "b", "c"])

    def test_split_csv_strips_whitespace(self):
        """Test _split_csv strips whitespace around values."""
        self.assertEqual(_split_csv(["a , b"]), ["a", "b"])

    def test_split_csv_filters_empty(self):
        """Test _split_csv filters empty segments."""
        self.assertEqual(_split_csv(["a,,b", ""]), ["a", "b"])

    def test_split_csv_none(self):
        """Test _split_csv returns empty list for None."""
        self.assertEqual(_split_csv(None), [])

    def test_build_notifications_csv_email(self):
        """Test _build_notifications with comma-separated emails."""
        result = _build_notifications(notify_email=["a@x.com,b@x.com"])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["emails"], ["a@x.com", "b@x.com"])

    def test_build_notifications_csv_notify_on(self):
        """Test _build_notifications with comma-separated --notify-on."""
        result = _build_notifications(
            notify_slack=["#alerts"],
            notify_on=["SUCCEEDED,FAILED"],
        )
        self.assertEqual(
            result[0]["eventTypes"],
            [
                "EVENT_TYPE_PIPELINE_RUN_STATE_SUCCEEDED",
                "EVENT_TYPE_PIPELINE_RUN_STATE_FAILED",
            ],
        )

    def test_build_notifications_invalid_notify_on_raises(self):
        """Test _build_notifications raises on invalid --notify-on value."""
        with self.assertRaises(ValueError) as ctx:
            _build_notifications(
                notify_slack=["#alerts"],
                notify_on=["INVALID"],
            )
        self.assertIn("INVALID", str(ctx.exception))


class PipelineRunParamTest(TestCase):
    """Tests for `ma pipeline run --param`."""

    def test_parse_params(self):
        """Split each flag on the first equals sign."""
        self.assertEqual(
            parse_params(["epochs=5", "layers=[64,32]", "expr=a=b", "tag="]),
            {"epochs": "5", "layers": "[64,32]", "expr": "a=b", "tag": ""},
        )

    def test_param_flag_parses_repeated_values(self):
        """The run parser collects each --param into params."""
        crd = CRD("pipeline", "michelangelo.api.v2.PipelineService", [])
        add_function_signature(crd)
        parser = ArgumentParser()
        crd.configure_parser("run", parser)
        args = parser.parse_args(
            ["-n", "ns", "--name", "p", "--param", "a=1", "--param", "b=x=y"]
        )
        self.assertEqual(args.params, ["a=1", "b=x=y"])
        self.assertIsNone(parser.parse_args(["-n", "ns", "--name", "p"]).params)
        self.assertIn("params", crd._read_signatures("run").parameters)

    def test_parse_params_none(self):
        """No flag gives no parameters."""
        self.assertEqual(parse_params(None), {})

    def test_parse_params_rejects_missing_equals(self):
        """A flag with no equals sign is an error."""
        with self.assertRaises(ValueError) as ctx:
            parse_params(["epochs"])
        self.assertEqual(str(ctx.exception), "--param 'epochs' must be NAME=VALUE")

    def test_parse_params_rejects_empty_name(self):
        """A flag with no name is an error."""
        with self.assertRaises(ValueError) as ctx:
            parse_params(["=5"])
        self.assertEqual(str(ctx.exception), "--param '=5' has an empty name")

    def test_parse_params_rejects_duplicate(self):
        """The same name two times is an error."""
        with self.assertRaises(ValueError) as ctx:
            parse_params(["epochs=5", "epochs=6"])
        self.assertEqual(str(ctx.exception), "--param 'epochs' is set more than once")

    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.get_user_name")
    def test_generate_pipeline_run_object_with_parameter_map(self, mock_user):
        """Parameters go to spec.input.parameter_map."""
        mock_user.return_value = "u"
        result = generate_pipeline_run_object(
            run_name="r",
            pipeline_name="p",
            namespace="ns",
            parameter_map={"epochs": "5"},
        )
        self.assertEqual(result["spec"]["input"], {"parameter_map": {"epochs": "5"}})

    @patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.get_user_name")
    def test_generate_pipeline_run_object_without_parameter_map(self, mock_user):
        """No parameters give no spec.input."""
        mock_user.return_value = "u"
        result = generate_pipeline_run_object(
            run_name="r", pipeline_name="p", namespace="ns"
        )
        self.assertNotIn("input", result["spec"])


@patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.get_user_name")
@patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.get_service_name")
@patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.get_methods_from_service")
@patch("michelangelo.cli.mactl.plugins.entity.pipeline.run.get_message_class_by_name")
class PipelineRunParamCallTest(TestCase):
    """Runs the generated run function against a fake channel."""

    def _run(self, mock_get_class, mock_get_methods, mock_service, mock_user, **kwargs):
        mock_user.return_value = "u"
        mock_service.return_value = "michelangelo.api.v2.PipelineRunService"
        method = MagicMock()
        method.input_type = ".michelangelo.api.v2.CreatePipelineRunRequest"
        method.output_type = ".michelangelo.api.v2.CreatePipelineRunResponse"
        mock_get_methods.return_value = ({"CreatePipelineRun": method}, MagicMock())
        mock_get_class.side_effect = [
            CreatePipelineRunRequest,
            CreatePipelineRunResponse,
        ]
        channel = MagicMock()
        create = channel.unary_unary.return_value
        create.return_value = CreatePipelineRunResponse()
        create.side_effect = kwargs.pop("create_error", None)
        crd = MagicMock()
        crd.metadata = []
        crd.func_crd_metadata_converter = convert_crd_metadata_pipeline_run
        crd._read_signatures.return_value = Signature(
            [
                Parameter("self", Parameter.POSITIONAL_OR_KEYWORD),
                Parameter("namespace", Parameter.POSITIONAL_OR_KEYWORD),
                Parameter("name", Parameter.POSITIONAL_OR_KEYWORD),
                Parameter("params", Parameter.POSITIONAL_OR_KEYWORD, default=None),
                Parameter("dry_run", Parameter.POSITIONAL_OR_KEYWORD, default=False),
            ]
        )
        crd._get.return_value = kwargs.pop("pipeline", None)
        if "get_error" in kwargs:
            crd._get.side_effect = kwargs.pop("get_error")
        generate_run(crd, channel)
        self.create = create
        with patch("builtins.print"):
            crd.run(namespace="ns", name="p", **kwargs)
        return crd, create

    @staticmethod
    def _pipeline(manifest_type):
        response = GetPipelineResponse()
        response.pipeline.spec.manifest.type = manifest_type
        return response

    def test_param_sends_parameter_map(self, *mocks):
        """A declarative pipeline gets the parameters as text."""
        crd, create = self._run(
            *mocks,
            pipeline=self._pipeline(
                PipelineManifest.PIPELINE_MANIFEST_TYPE_DECLARATIVE
            ),
            params=["epochs=5", "layers=[64,32]"],
        )
        crd._get.assert_called_once_with(namespace="ns", name="p")
        request = create.call_args.args[0]
        self.assertEqual(
            MessageToDict(request.pipeline_run.spec.input),
            {"parameter_map": {"epochs": "5", "layers": "[64,32]"}},
        )
        self.assertEqual(list(request.create_options.dryRun), [])

    def test_dry_run_with_param(self, *mocks):
        """A dry run sends the parameters for the server check."""
        _, create = self._run(
            *mocks,
            pipeline=self._pipeline(
                PipelineManifest.PIPELINE_MANIFEST_TYPE_DECLARATIVE
            ),
            params=["epochs=2.0"],
            dry_run=True,
        )
        request = create.call_args.args[0]
        self.assertEqual(list(request.create_options.dryRun), ["All"])
        self.assertEqual(
            MessageToDict(request.pipeline_run.spec.input),
            {"parameter_map": {"epochs": "2.0"}},
        )

    def test_no_param_does_not_get_the_pipeline(self, *mocks):
        """A run without --param does not read the pipeline."""
        crd, create = self._run(*mocks)
        crd._get.assert_not_called()
        request = create.call_args.args[0]
        self.assertFalse(request.pipeline_run.spec.HasField("input"))

    def test_param_rejects_non_declarative_pipeline(self, *mocks):
        """--param on another pipeline type creates no run."""
        with self.assertRaises(SystemExit) as ctx:
            self._run(
                *mocks,
                pipeline=self._pipeline(
                    PipelineManifest.PIPELINE_MANIFEST_TYPE_UNIFLOW
                ),
                params=["epochs=5"],
            )
        self.assertEqual(
            str(ctx.exception), "Error: --param works only for declarative pipelines"
        )
        self.create.assert_not_called()

    def test_param_fails_on_get_error(self, *mocks):
        """A failed pipeline read creates no run."""
        err = RpcError()
        err.code = lambda: StatusCode.NOT_FOUND
        err.details = lambda: "pipeline p not found"
        with self.assertRaises(SystemExit) as ctx:
            self._run(*mocks, get_error=err, params=["epochs=5"])
        self.assertEqual(str(ctx.exception), "Error: NOT_FOUND: pipeline p not found")
        self.create.assert_not_called()

    def test_param_rejects_bad_flag_before_get(self, *mocks):
        """A bad flag exits with one line before any call."""
        with self.assertRaises(SystemExit) as ctx:
            self._run(*mocks, params=["epochs"])
        self.assertEqual(
            str(ctx.exception), "Error: --param 'epochs' must be NAME=VALUE"
        )
        self.create.assert_not_called()

    def test_server_rejection_exits_with_one_line(self, *mocks):
        """A rejected create exits with the code and the server message."""
        err = RpcError()
        err.code = lambda: StatusCode.INVALID_ARGUMENT
        err.details = lambda: 'parameter "epochs": override "2.0" is not an integer'
        with self.assertRaises(SystemExit) as ctx:
            self._run(
                *mocks,
                pipeline=self._pipeline(
                    PipelineManifest.PIPELINE_MANIFEST_TYPE_DECLARATIVE
                ),
                params=["epochs=2.0"],
                create_error=err,
            )
        self.assertEqual(
            str(ctx.exception),
            'Error: INVALID_ARGUMENT: parameter "epochs": override "2.0" '
            "is not an integer",
        )
