"""TriggerRun `create` function plugin module."""

import uuid
from argparse import ArgumentParser
from inspect import Parameter, Signature
from logging import getLogger
from types import MethodType
from typing import Optional

from google.protobuf.json_format import MessageToDict, ParseDict
from google.protobuf.message import Message
from grpc import Channel, RpcError, StatusCode

import michelangelo.cli.mactl.crd as crd_module
from michelangelo.cli.mactl.crd import apply_dry_run_to_request
from michelangelo.cli.mactl.grpc_tools import (
    get_message_class_by_name,
    get_methods_from_service,
)
from michelangelo.cli.mactl.utils import get_user_name

_LOG = getLogger(__name__)


def _trigger_map_field(manifest: Message, trigger_type: str) -> Optional[str]:
    """Return the name of the manifest field that maps trigger names to triggers.

    The field is found by its type, a map whose values are ``trigger_type``
    messages, because its name is not the same in every API version.
    """
    for field in manifest.DESCRIPTOR.fields:
        entry = field.message_type
        if entry is None or not entry.GetOptions().map_entry:
            continue
        value_type = entry.fields_by_name["value"].message_type
        if value_type is not None and value_type.full_name == trigger_type:
            return field.name
    return None


def add_function_signature(crd: crd_module.CRD) -> None:
    """Add function signature for trigger_run create command."""
    crd_module.inject_func_signature(
        crd,
        "create",
        {
            "help": "Create a TriggerRun from a pipeline's trigger configuration.",
            "args": [
                {
                    "func_signature": Parameter(
                        "namespace",
                        Parameter.POSITIONAL_OR_KEYWORD,
                    ),
                    "args": ["-n", "--namespace"],
                    "kwargs": {
                        "type": str,
                        "required": True,
                        "help": "Namespace of the pipeline and trigger run",
                    },
                },
                {
                    "func_signature": Parameter(
                        "pipeline",
                        Parameter.POSITIONAL_OR_KEYWORD,
                    ),
                    "args": ["-p", "--pipeline"],
                    "kwargs": {
                        "type": str,
                        "required": True,
                        "help": "Name of the pipeline to create a trigger run for",
                    },
                },
                {
                    "func_signature": Parameter(
                        "trigger_name",
                        Parameter.POSITIONAL_OR_KEYWORD,
                    ),
                    "args": ["-t", "--trigger-name"],
                    "kwargs": {
                        "type": str,
                        "required": True,
                        "help": (
                            "Name of the trigger from the pipeline's "
                            "registered triggerMap"
                        ),
                    },
                },
                {
                    "func_signature": Parameter(
                        "dry_run",
                        Parameter.POSITIONAL_OR_KEYWORD,
                        default=False,
                    ),
                    "args": ["--dry-run"],
                    "kwargs": {
                        "dest": "dry_run",
                        "action": "store_true",
                        "default": False,
                        "help": (
                            "Send the request with server-side dry-run "
                            "(k8s.io CreateOptions.dryRun=['All']); server "
                            "validates trigger config and rolls back without "
                            "creating a TriggerRun."
                        ),
                    },
                },
            ],
        },
    )


def generate_create(crd: crd_module.CRD, channel: Channel, parser: ArgumentParser):
    """Generate create function for trigger_run.

    Creates a TriggerRun CR by fetching the pipeline and extracting
    the trigger configuration from its triggerMap.

    The pipeline is read from the API version that serves this TriggerRun
    service. A server can serve more than one version, and the trigger of one
    version does not always parse as the trigger of another.
    """
    _LOG.info("Generating create function for TriggerRun")

    method_name, input_class, output_class = crd._extract_method_info(
        channel, crd.full_name, "Create"
    )
    crd.configure_parser("create", parser)
    func_signature = crd._read_signatures("create")

    @crd_module.bind_signature(func_signature)
    def create_func(bound_args: Signature):
        """Implementation of trigger_run create command."""
        _LOG.info("Bound arguments: %r", bound_args.arguments)
        _self: crd_module.CRD = bound_args.arguments["self"]
        namespace = crd_module.get_single_arg(bound_args.arguments, "namespace")
        pipeline_name = crd_module.get_single_arg(bound_args.arguments, "pipeline")
        trigger_name = crd_module.get_single_arg(bound_args.arguments, "trigger_name")

        _LOG.info(
            f"Creating TriggerRun for pipeline={pipeline_name}, "
            f"trigger={trigger_name}, namespace={namespace}"
        )

        # Get pipeline using gRPC directly, from the same API version as the
        # TriggerRun service, so that the trigger copied into the request is
        # the message type the request expects.
        api_package = crd.full_name.rpartition(".")[0]
        pipeline_service = f"{api_package}.PipelineService"
        _LOG.info("Fetching pipeline via gRPC from %s", pipeline_service)
        pipeline_methods, pipeline_pool = get_methods_from_service(
            channel, pipeline_service, _self.metadata
        )
        pipeline_method = pipeline_methods["GetPipeline"]
        pipeline_input_class = get_message_class_by_name(
            pipeline_pool, pipeline_method.input_type[1:]
        )
        pipeline_output_class = get_message_class_by_name(
            pipeline_pool, pipeline_method.output_type[1:]
        )

        get_pipeline_dict = {
            "name": pipeline_name,
            "namespace": namespace,
        }
        get_pipeline_request = pipeline_input_class()
        ParseDict(get_pipeline_dict, get_pipeline_request)
        pipeline_method_fullname = f"/{pipeline_service}/GetPipeline"
        pipeline_stub_method = channel.unary_unary(
            pipeline_method_fullname,
            request_serializer=pipeline_input_class.SerializeToString,
            response_deserializer=pipeline_output_class.FromString,
        )

        try:
            pipeline_response = pipeline_stub_method(
                get_pipeline_request,
                metadata=crd_module.METADATA_STUB,
                timeout=30,
            )
            pipeline = pipeline_response.pipeline
            _LOG.info(f"Retrieved pipeline: {pipeline.metadata.name}")
        except RpcError as err:
            _LOG.error(f"gRPC error getting pipeline {pipeline_name}: {err}")
            if err.code() == StatusCode.NOT_FOUND:
                raise ValueError(
                    f"Pipeline '{pipeline_name}' not found in namespace '{namespace}'"
                ) from err
            else:
                raise RuntimeError(
                    f"Failed to get pipeline '{pipeline_name}': {err.details()}"
                ) from err

        if not hasattr(pipeline.spec, "manifest"):
            raise ValueError(
                f"Pipeline '{pipeline_name}' does not have any triggers configured"
            )
        manifest = pipeline.spec.manifest
        trigger_map_field = _trigger_map_field(manifest, f"{api_package}.Trigger")
        manifest_dict = MessageToDict(manifest, preserving_proto_field_name=True)
        trigger_map = (
            manifest_dict.get(trigger_map_field, {}) if trigger_map_field else {}
        )
        if not trigger_map:
            raise ValueError(
                f"Pipeline '{pipeline_name}' does not have any triggers configured"
            )

        if trigger_name not in trigger_map:
            available_triggers = ", ".join(trigger_map.keys())
            raise ValueError(
                f"Trigger '{trigger_name}' not found in pipeline '{pipeline_name}'. "
                f"Available triggers: {available_triggers}"
            )

        _LOG.info(f"Found trigger configuration for: {trigger_name}")

        # Generate trigger run dict with configurations
        trigger_config = trigger_map[trigger_name]
        random_hex = uuid.uuid4().hex[:8]
        trigger_run_name = f"{trigger_name}-{random_hex}"
        trigger_run_dict = {
            "triggerRun": {
                "metadata": {
                    "name": trigger_run_name,
                    "namespace": namespace,
                },
                "spec": {
                    "pipeline": {"name": pipeline_name, "namespace": namespace},
                    "sourceTriggerName": trigger_name,
                    "actor": {"name": get_user_name()},
                    "trigger": trigger_config,
                },
            }
        }

        request_input = input_class()
        ParseDict(trigger_run_dict, request_input)
        apply_dry_run_to_request(request_input, "create_options", bound_args.arguments)

        _LOG.info(
            "Create request input (%r) ready: %r",
            type(request_input),
            request_input,
        )

        method_fullname = f"/{crd.full_name}/{method_name}"
        _LOG.info("Method fullname for gRPC call: %s", method_fullname)

        stub_method = channel.unary_unary(
            method_fullname,
            request_serializer=input_class.SerializeToString,
            response_deserializer=output_class.FromString,
        )

        try:
            response = stub_method(
                request_input,
                metadata=crd_module.METADATA_STUB,
                timeout=30,
            )
        except RpcError as err:
            _LOG.error(f"gRPC error creating TriggerRun: {err}")
            raise RuntimeError(f"Failed to create TriggerRun: {err.details()}") from err

        _LOG.info(
            f"Successfully created TriggerRun: {response.trigger_run.metadata.name}"
        )
        return response

    create_func.__signature__ = func_signature
    crd.create = MethodType(create_func, crd)
