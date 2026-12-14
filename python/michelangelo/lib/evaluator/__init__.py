"""Evaluator library: config-driven metrics, gating, and report rendering.

Computes TorchMetrics metrics over a pandas DataFrame, gates the results
against configured thresholds, and renders them into an ``EvaluationReport``.
Usable on its own, without a Michelangelo AI pipeline; the evaluator workflow task
is one caller.

The public API is importable from this package:

```python
from michelangelo.lib.evaluator import EmbeddingEffectiveRank, create_evaluator

metric = EmbeddingEffectiveRank()
metric.update(embeddings)
metric.compute()

evaluator = create_evaluator({"metrics": [...]})
evaluator.evaluate(df)
```

Names resolve on first use, so importing this package does not import torch,
pandas, or protobuf until a name that needs them is accessed.

Submodules:
    ``evaluator``: the ``TorchMetricEvaluator`` entry point.
    ``embedding_metrics``: intrinsic embedding metrics (TorchMetrics ``Metric``s).
    ``dataframe``: ``evaluate_dataframe``, one call that evaluates a pandas
        DataFrame overall and per segment and gates it, without Ray.
    ``metrics``: metric instantiation, dtype resolution, tensor extraction.
    ``config``: loading an ``EvaluatorConfig`` from a dict or YAML.
    ``chart_data``: ROC/PR curves, regression errors, segment filtering.
    ``sanity``: threshold gating that fails a run on a breached metric.
    ``report`` / ``report_generator``: ``EvaluationReport`` construction.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from michelangelo.lib.evaluator.config import (
        load_config_from_dict,
        load_config_from_yaml,
    )
    from michelangelo.lib.evaluator.dataframe import (
        EvaluationResult,
        evaluate_dataframe,
    )
    from michelangelo.lib.evaluator.embedding_metrics import (
        EmbeddingCosineSimilarity,
        EmbeddingDeadDimensions,
        EmbeddingEffectiveRank,
        EmbeddingHubness,
        EmbeddingNorm,
        EmbeddingNullRate,
        EmbeddingSilhouette,
        EmbeddingUniformity,
        EmbeddingZeroRate,
    )
    from michelangelo.lib.evaluator.evaluator import (
        TorchMetricEvaluator,
        create_evaluator,
    )
    from michelangelo.lib.evaluator.report_generator import (
        build_combined_report,
        generate_evaluation_report,
    )
    from michelangelo.lib.evaluator.sanity import (
        GLOBAL_SCOPE,
        SanityCheckResult,
        format_failures,
        run_sanity_checks,
    )
    from michelangelo.workflow.schema.evaluator import (
        ColumnMapping,
        EvaluatorConfig,
        MetricConfig,
        SanityCheck,
        SanityCheckOperator,
    )

_EVALUATOR = "michelangelo.lib.evaluator.evaluator"
_EMBEDDING = "michelangelo.lib.evaluator.embedding_metrics"
_DATAFRAME = "michelangelo.lib.evaluator.dataframe"
_CONFIG = "michelangelo.lib.evaluator.config"
_SANITY = "michelangelo.lib.evaluator.sanity"
_REPORT = "michelangelo.lib.evaluator.report_generator"
_SCHEMA = "michelangelo.workflow.schema.evaluator"

# Public name -> module that defines it.
_EXPORTS = {
    "TorchMetricEvaluator": _EVALUATOR,
    "create_evaluator": _EVALUATOR,
    "EvaluationResult": _DATAFRAME,
    "evaluate_dataframe": _DATAFRAME,
    "EmbeddingCosineSimilarity": _EMBEDDING,
    "EmbeddingDeadDimensions": _EMBEDDING,
    "EmbeddingEffectiveRank": _EMBEDDING,
    "EmbeddingHubness": _EMBEDDING,
    "EmbeddingNorm": _EMBEDDING,
    "EmbeddingNullRate": _EMBEDDING,
    "EmbeddingSilhouette": _EMBEDDING,
    "EmbeddingUniformity": _EMBEDDING,
    "EmbeddingZeroRate": _EMBEDDING,
    "load_config_from_dict": _CONFIG,
    "load_config_from_yaml": _CONFIG,
    "GLOBAL_SCOPE": _SANITY,
    "SanityCheckResult": _SANITY,
    "format_failures": _SANITY,
    "run_sanity_checks": _SANITY,
    "build_combined_report": _REPORT,
    "generate_evaluation_report": _REPORT,
    "ColumnMapping": _SCHEMA,
    "EvaluatorConfig": _SCHEMA,
    "MetricConfig": _SCHEMA,
    "SanityCheck": _SCHEMA,
    "SanityCheckOperator": _SCHEMA,
}

__all__ = [
    "GLOBAL_SCOPE",
    "ColumnMapping",
    "EmbeddingCosineSimilarity",
    "EmbeddingDeadDimensions",
    "EmbeddingEffectiveRank",
    "EmbeddingHubness",
    "EmbeddingNorm",
    "EmbeddingNullRate",
    "EmbeddingSilhouette",
    "EmbeddingUniformity",
    "EmbeddingZeroRate",
    "EvaluationResult",
    "EvaluatorConfig",
    "MetricConfig",
    "SanityCheck",
    "SanityCheckOperator",
    "SanityCheckResult",
    "TorchMetricEvaluator",
    "build_combined_report",
    "create_evaluator",
    "evaluate_dataframe",
    "format_failures",
    "generate_evaluation_report",
    "load_config_from_dict",
    "load_config_from_yaml",
    "run_sanity_checks",
]


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module), name)
    # Cache it so the next access skips __getattr__.
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
