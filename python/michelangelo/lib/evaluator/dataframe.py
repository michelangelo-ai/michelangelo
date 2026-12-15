"""One-call evaluation of an in-memory pandas DataFrame, segments included.

`evaluate_dataframe` is the library counterpart of the evaluator workflow task,
for notebooks and plain Python: it computes the configured metrics overall and
per segment, gates them against the configured sanity checks, and returns
everything a report needs. It runs on pandas alone -- no Ray -- so it suits data
that fits in memory; for larger datasets use the workflow task, which shards the
same computation across a Ray cluster.

The output matches the task's: segment nulls become an explicit ``UNKNOWN``
segment, segments under ``min_segment_row_count`` rows are dropped, and the
aggregate row (segment columns set to ``GLOBAL``) comes first when
``enable_global_segment_evaluation`` is set.

Example:
    ```python
    from michelangelo.lib.evaluator.dataframe import evaluate_dataframe

    result = evaluate_dataframe(df, config)
    result.summary_df            # one row per scope, one column per metric
    result.passed                # False if any sanity check breached
    report = result.report()     # EvaluationReport proto
    ```
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pandas as pd

from michelangelo.lib.evaluator.chart_data import (
    chart_columns,
    compute_chart_data_for_group,
    filter_small_segments,
)
from michelangelo.lib.evaluator.evaluator import (
    SCORED_DIM_PREFIX,
    SCORED_ROWS_PREFIX,
    TorchMetricEvaluator,
)
from michelangelo.lib.evaluator.report_generator import (
    DEFAULT_REPORT_TITLE,
    generate_evaluation_report,
)
from michelangelo.lib.evaluator.sanity import (
    GLOBAL_SCOPE,
    SanityCheckResult,
    format_failures,
    run_sanity_checks,
    segment_scope_label,
)

if TYPE_CHECKING:
    from pathlib import Path

    from michelangelo.gen.api.v2.evaluation_report_pb2 import EvaluationReport
    from michelangelo.workflow.schema.evaluator import EvaluatorConfig

__all__ = ["EvaluationResult", "evaluate_dataframe"]

_logger = logging.getLogger(__name__)

# Same labels and helper column as the evaluator task, so results from the two
# paths read alike.
NULL_SEGMENT = "UNKNOWN"
_ROW_COUNT_COLUMN = "_segment_row_count"


@dataclass
class EvaluationResult:
    """Everything `evaluate_dataframe` computed for one DataFrame.

    Attributes:
        summary_df: One row per scope -- the aggregate first when computed, then
            each surviving segment -- with one column per metric plus the
            segment columns.
        chart_df: Long-format ROC/PR curve and regression-error points, with a
            ``segment`` column. Empty when no metric gets a chart.
        sanity_results: One result per sanity check per scope, in scope order.
            Empty when the config has no sanity checks for this dataset.
        segment_columns: The segment columns the summary is split by.
    """

    summary_df: pd.DataFrame
    chart_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    sanity_results: list[SanityCheckResult] = field(default_factory=list)
    segment_columns: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        """Whether every sanity check held; ``True`` when there were none."""
        return all(result.passed for result in self.sanity_results)

    def failure_message(self) -> str | None:
        """Render the breached checks, or ``None`` when all passed."""
        if self.passed:
            return None
        return format_failures(self.sanity_results)

    def report(self, title: str = DEFAULT_REPORT_TITLE) -> EvaluationReport:
        """Render the metrics table and charts into an ``EvaluationReport``.

        Args:
            title: Title for the report.

        Returns:
            The populated report.
        """
        return generate_evaluation_report(
            summary_df=self.summary_df,
            segment_columns=self.segment_columns or None,
            title=title,
            chart_df=self.chart_df if not self.chart_df.empty else None,
        )


def _drop_scoring_details(results: dict[str, Any]) -> dict[str, Any]:
    """Keep metric values only, without the embedding bookkeeping keys."""
    return {
        key: value
        for key, value in results.items()
        if not key.startswith((SCORED_ROWS_PREFIX, SCORED_DIM_PREFIX))
    }


def _evaluate_segments(
    df: pd.DataFrame,
    evaluator: TorchMetricEvaluator,
    segment_columns: list[str],
    min_row_count: int,
) -> pd.DataFrame:
    """Compute one result row per segment, dropping segments that are too small."""
    rows = []
    for _, group_df in df.groupby(segment_columns, sort=False):
        row = _drop_scoring_details(evaluator.evaluate(group_df))
        for column in segment_columns:
            row[column] = group_df[column].iloc[0]
        row[_ROW_COUNT_COLUMN] = len(group_df)
        rows.append(row)
    _logger.info("Computed %d segment(s)", len(rows))
    segment_df = pd.DataFrame(rows, columns=None if rows else [_ROW_COUNT_COLUMN])
    return filter_small_segments(segment_df, min_row_count).reset_index(drop=True)


def _segment_chart_data(
    df: pd.DataFrame,
    segment_df: pd.DataFrame,
    config: EvaluatorConfig,
    segment_columns: list[str],
) -> list[pd.DataFrame]:
    """Compute curve data for each segment that survived the size filter."""
    if segment_df.empty:
        return []
    surviving = set(map(tuple, segment_df[segment_columns].to_numpy().tolist()))
    frames = []
    for key, group_df in df.groupby(segment_columns, sort=False):
        key = key if isinstance(key, tuple) else (key,)
        if key in surviving:
            frames.append(
                compute_chart_data_for_group(group_df, config, segment_columns)
            )
    return frames


def evaluate_dataframe(
    df: pd.DataFrame,
    config: TorchMetricEvaluator | EvaluatorConfig | dict[str, Any] | str | Path,
    *,
    dataset_name: str = "test",
) -> EvaluationResult:
    """Evaluate a DataFrame overall and per segment, and gate the results.

    Args:
        df: The rows to evaluate. It is not modified.
        config: A ready `TorchMetricEvaluator`, or anything it accepts: an
            ``EvaluatorConfig``, a dict in the same shape, or a YAML path. Its
            ``segment_columns``, ``min_segment_row_count``,
            ``enable_global_segment_evaluation`` and ``sanity_checks`` are
            honored as the evaluator task honors them.
        dataset_name: Name the sanity checks know this data by; only checks
            whose ``datasets`` include it run. Defaults to ``"test"``, the
            default target of a ``SanityCheck``.

    Returns:
        The summary, chart data and sanity-check results.

    Raises:
        ValueError: If ``df`` lacks a column the metrics or segments need.
    """
    evaluator = (
        config
        if isinstance(config, TorchMetricEvaluator)
        else TorchMetricEvaluator(config)
    )
    cfg = evaluator.config
    segment_columns = list(cfg.segment_columns or [])

    missing = sorted(set(segment_columns) - set(df.columns))
    if missing:
        raise ValueError(f"Missing segment columns: {missing}")
    evaluator.validate_dataset(df)

    want_charts = bool(chart_columns(cfg, df.columns))
    scopes: list[tuple[str, dict[str, Any]]] = []

    if not segment_columns:
        results = _drop_scoring_details(evaluator.evaluate(df))
        scopes.append((GLOBAL_SCOPE, dict(results)))
        summary_df = pd.DataFrame([results])
        chart_frames = []
        if want_charts:
            chart_df = compute_chart_data_for_group(df, cfg)
            chart_df["segment"] = "GLOBAL"
            chart_frames.append(chart_df)
    else:
        df = df.copy()
        for column in segment_columns:
            df[column] = df[column].fillna(NULL_SEGMENT)

        segment_df = _evaluate_segments(
            df, evaluator, segment_columns, cfg.min_segment_row_count
        )
        segment_column_set = set(segment_columns)
        for row in segment_df.to_dict(orient="records"):
            scopes.append(
                (
                    segment_scope_label(row, segment_columns),
                    {k: v for k, v in row.items() if k not in segment_column_set},
                )
            )
        chart_frames = (
            _segment_chart_data(df, segment_df, cfg, segment_columns)
            if want_charts
            else []
        )

        if cfg.enable_global_segment_evaluation:
            global_results = _drop_scoring_details(evaluator.evaluate(df))
            scopes.insert(0, (GLOBAL_SCOPE, dict(global_results)))
            if want_charts:
                global_chart_df = compute_chart_data_for_group(df, cfg)
                global_chart_df["segment"] = "GLOBAL"
                chart_frames.insert(0, global_chart_df)
            for column in segment_columns:
                global_results[column] = "GLOBAL"
            summary_df = pd.concat(
                [pd.DataFrame([global_results]), segment_df], ignore_index=True
            )
        else:
            summary_df = segment_df

    chart_frames = [frame for frame in chart_frames if not frame.empty]
    chart_df = (
        pd.concat(chart_frames, ignore_index=True) if chart_frames else pd.DataFrame()
    )

    sanity_results: list[SanityCheckResult] = []
    if cfg.sanity_checks and not any(
        dataset_name in check.datasets for check in cfg.sanity_checks
    ):
        _logger.warning(
            "No sanity check targets dataset %r, so none ran; pass the name your "
            "checks list in 'datasets' as dataset_name.",
            dataset_name,
        )
    elif cfg.sanity_checks:
        for scope, metrics in scopes:
            sanity_results.extend(
                run_sanity_checks(dataset_name, scope, metrics, cfg.sanity_checks)
            )

    return EvaluationResult(
        summary_df=summary_df,
        chart_df=chart_df,
        sanity_results=sanity_results,
        segment_columns=segment_columns,
    )
