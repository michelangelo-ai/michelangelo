"""Tests for the declarative echo task."""

from unittest import TestCase
from unittest.mock import patch

from examples.declarative import echo


class EchoTest(TestCase):
    """Test cases for `echo`."""

    def test_returns_values_and_type_names(self):
        """Scalars map to their type names."""
        self.assertEqual(
            echo.echo.fn(epochs=5, tag="123", lr=0.5, flag=True, missing=None),
            {
                "values": {
                    "epochs": 5,
                    "tag": "123",
                    "lr": 0.5,
                    "flag": True,
                    "missing": None,
                },
                "types": {
                    "epochs": "int",
                    "tag": "str",
                    "lr": "float",
                    "flag": "bool",
                    "missing": "NoneType",
                },
            },
        )

    def test_type_names_go_inside_lists_and_dicts(self):
        """Each element has its own type name, so 2.0 differs from 2."""
        self.assertEqual(
            echo.echo.fn(
                layers=[64, 2], mixed=[64, 2.0], opts={"depth": 3, "tags": ["a", 1.5]}
            ),
            {
                "values": {
                    "layers": [64, 2],
                    "mixed": [64, 2.0],
                    "opts": {"depth": 3, "tags": ["a", 1.5]},
                },
                "types": {
                    "layers": ["int", "int"],
                    "mixed": ["int", "float"],
                    "opts": {"depth": "int", "tags": ["str", "float"]},
                },
            },
        )

    def test_sleep_seconds_is_not_echoed(self):
        """`sleep_seconds` delays the task and is not part of the output."""
        with patch.object(echo.time, "sleep") as sleep:
            result = echo.echo.fn(sleep_seconds=300, epochs=1)
        sleep.assert_called_once_with(300)
        self.assertEqual(result, {"values": {"epochs": 1}, "types": {"epochs": "int"}})

    def test_entry_point_is_a_task_function(self):
        """`run_task` refuses an entry point that is not a TaskFunction."""
        self.assertEqual(type(echo.echo).__name__, "TaskFunction")
