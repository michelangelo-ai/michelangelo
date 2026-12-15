"""Tests for local workflow failure callbacks and remote packaging."""

import json
import os
import unittest
from inspect import signature
from unittest.mock import patch

from michelangelo.uniflow.core.build import build
from michelangelo.uniflow.core.context import _local_run
from michelangelo.uniflow.core.decorator import workflow
from michelangelo.uniflow.core.failure import (
    FailureEntrypoint,
    WorkflowFailure,
    bind_workflow_failure_backend,
)


def report_workflow_failure(failure: WorkflowFailure) -> str:
    """Read a field supported by both local and remote failure values."""
    return failure.reason


@workflow(on_failure=report_workflow_failure)
def handled_workflow():
    """Provide a workflow whose failure handler can be packaged."""
    return "ok"


@workflow(on_failure=report_workflow_failure)
def failing_local_workflow():
    """Exercise local execution without a remote failure backend."""
    return 1 / 0


def lower_failure(workflow_file, workflow_function, handler_file, handler_function):
    """Generate a minimal backend entrypoint for builder tests."""
    return FailureEntrypoint(
        main_file="__failure_entrypoint.star",
        main_function="__failure_entrypoint",
        source=(
            f'load("{workflow_file}", original = "{workflow_function}")\n'
            f'load("{handler_file}", handler = "{handler_function}")\n'
            "def __failure_entrypoint():\n"
            "    return original()\n"
        ),
    )


@workflow(on_failure=report_workflow_failure)
def handled_workflow_with_backend():
    """Exercise a workflow with a bound backend."""
    return "ok"


bind_workflow_failure_backend(handled_workflow_with_backend, lower_failure)


class TestWorkflowFailure(unittest.TestCase):
    """Verify local reporting and backend packaging behavior."""

    def test_handled_workflow_requires_backend(self):
        """Remote builds must reject handlers without a backend."""
        with self.assertRaisesRegex(RuntimeError, "on_failure requires a remote"):
            build(handled_workflow)

    def test_handled_workflow_packages_callback_and_entrypoint(self):
        """The callback and chosen entrypoint must both be packaged."""
        package = build(handled_workflow, failure_lowering=lower_failure)

        self.assertEqual(package.main_file, "__failure_entrypoint.star")
        self.assertEqual(package.main_function, "__failure_entrypoint")
        self.assertIn(
            b"def report_workflow_failure(failure):", b"".join(package.files.values())
        )
        self.assertNotIn(b"WorkflowFailure", b"".join(package.files.values()))
        self.assertIn(b"return failure.reason", b"".join(package.files.values()))
        self.assertIn(b"return original()", package.files[package.main_file])
        self.assertEqual(
            json.loads(package.files["meta.json"]),
            {"main_file": package.main_file, "main_function": package.main_function},
        )

    def test_handled_workflow_uses_bound_backend(self):
        """A bound backend also reaches direct build calls."""
        package = build(handled_workflow_with_backend)
        self.assertEqual(package.main_function, "__failure_entrypoint")

    def test_backend_binding_preserves_workflow_identity(self):
        """Backend integration must not wrap or replace the typed workflow."""
        self.assertIs(
            bind_workflow_failure_backend(handled_workflow_with_backend, lower_failure),
            handled_workflow_with_backend,
        )

    def test_backend_binding_requires_handled_workflow(self):
        """Backend integration requires a workflow with an on_failure handler."""

        @workflow()
        def unhandled_workflow():
            return "ok"

        for workflow_fn in (lambda: None, unhandled_workflow):
            with self.assertRaisesRegex(ValueError, "requires @workflow"):
                bind_workflow_failure_backend(workflow_fn, lower_failure)

    def test_workflow_decorator_exposes_only_user_options(self):
        """Backend wiring must not appear in the public decorator signature."""
        self.assertEqual(list(signature(workflow).parameters), ["on_failure"])

    def test_local_run_uses_python_handler_without_remote_backend(self):
        """Local execution should not require a Starlark failure backend."""
        with patch.dict(os.environ):
            _local_run(failing_local_workflow)
        self.assertEqual(failing_local_workflow(), "ZeroDivisionError")

    def test_on_failure_returns_fallback_and_classified_failure(self) -> None:
        """A handler can recover with a result matching the workflow return type."""
        failures: list[WorkflowFailure] = []
        source_error = ValueError("source failed")

        def handle_failure(failure: WorkflowFailure) -> str:
            failures.append(failure)
            return "fallback"

        @workflow(on_failure=handle_failure)
        def failing_workflow() -> str:
            raise source_error

        self.assertEqual(failing_workflow(), "fallback")
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0].reason, "ValueError")
        self.assertEqual(failures[0].details, {"exception_type": "ValueError"})
        self.assertIn("source failed", failures[0].backtrace)

    def test_on_failure_can_rethrow_original_error(self) -> None:
        """The handler alone decides whether to propagate the original error."""
        source_error = ValueError("source failed")

        def rethrow_failure(failure: WorkflowFailure) -> str:
            failure.rethrow()

        @workflow(on_failure=rethrow_failure)
        def failing_workflow() -> str:
            raise source_error

        with self.assertRaisesRegex(ValueError, "source failed") as caught:
            failing_workflow()

        self.assertIs(caught.exception, source_error)

    def test_on_failure_propagates_handler_errors(self) -> None:
        """A handler can raise a different error just like a catch block."""
        source_error = ValueError("source failed")

        def failing_handler(_failure: WorkflowFailure) -> None:
            raise RuntimeError("handler failed")

        @workflow(on_failure=failing_handler)
        def failing_workflow() -> None:
            raise source_error

        with self.assertRaisesRegex(RuntimeError, "handler failed") as caught:
            failing_workflow()

        self.assertIs(caught.exception.__context__, source_error)

    def test_on_failure_without_fallback_returns_none(self) -> None:
        """A notification-only callback handles the error with a None result."""
        failures: list[WorkflowFailure] = []

        @workflow(on_failure=failures.append)
        def failing_workflow() -> None:
            raise ValueError("source failed")

        self.assertIsNone(failing_workflow())
        self.assertEqual(len(failures), 1)

    def test_workflows_without_handler_still_propagate_errors(self) -> None:
        """Workflows without an on_failure handler keep their original behavior."""
        source_error = ValueError("source failed")

        @workflow()
        def failing_workflow() -> None:
            raise source_error

        with self.assertRaisesRegex(ValueError, "source failed") as caught:
            failing_workflow()

        self.assertIs(caught.exception, source_error)

    def test_rethrow_requires_original_exception(self) -> None:
        """Manually created failure values cannot rethrow an unknown error."""
        failure = WorkflowFailure("failed", "unknown", {}, "")

        with self.assertRaisesRegex(RuntimeError, "no original exception"):
            failure.rethrow()

    def test_on_failure_is_not_called_after_success(self):
        """Successful workflows do not invoke the failure handler."""
        failures = []

        @workflow(on_failure=failures.append)
        def successful_workflow():
            return "ok"

        self.assertEqual(successful_workflow(), "ok")
        self.assertEqual(failures, [])
