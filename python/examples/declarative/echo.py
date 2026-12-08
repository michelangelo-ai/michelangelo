"""A task that returns its keyword arguments and their type names.

Declarative pipeline tests use it as the `core/ray` entry point
`examples.declarative.echo.echo`. The run status holds the task output, so a
test reads the values that the task received without reading logs.
"""

import time

import michelangelo.uniflow.core as uniflow
from michelangelo.uniflow.plugins.ray import RayTask


@uniflow.task(config=RayTask(head_cpu=1, head_memory="1Gi", worker_instances=0))
def echo(sleep_seconds: int = 0, **values):
    """Return the values and their type names, recursively.

    A top-level type name alone does not show `2.0` in place of `2` inside a
    list, so the type tree holds the type name of each element.
    `sleep_seconds` keeps the task running for a kill test.
    """
    if sleep_seconds:
        time.sleep(sleep_seconds)
    return {"values": values, "types": _type_names(values)}


def _type_names(value):
    if isinstance(value, dict):
        return {k: _type_names(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_type_names(v) for v in value]
    return type(value).__name__
