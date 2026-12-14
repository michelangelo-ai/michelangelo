"""Tests for evaluate_dataframe."""

from __future__ import annotations

from unittest import TestCase

import numpy as np
import pandas as pd

from michelangelo.gen.api.v2.evaluation_report_pb2 import EvaluationReport
from michelangelo.lib.evaluator.dataframe import (
    NULL_SEGMENT,
    EvaluationResult,
    evaluate_dataframe,
)
from michelangelo.lib.evaluator.evaluator import TorchMetricEvaluator
from michelangelo.workflow.schema.evaluator import (
    ColumnMapping,
    EvaluatorConfig,
    MetricConfig,
    SanityCheck,
    SanityCheckOperator,
)

_DF = pd.DataFrame(
    {
        "pred": [0.9, 0.8, 0.2, 0.1, 0.7, 0.3, 0.6, 0.4],
        "label": [1, 1, 0, 0, 0, 1, 1, 0],
        "city": ["sf", "sf", "sf", "sf", "nyc", "nyc", "nyc", None],
    }
)


def _config(**kwargs) -> EvaluatorConfig:
    return EvaluatorConfig(
        metrics=[
            MetricConfig(
                name="auroc",
                metric="torchmetrics.classification.BinaryAUROC",
                columns=ColumnMapping(prediction_col="pred", target_col="label"),
            ),
            MetricConfig(
                name="mean_pred",
                metric="torchmetrics.aggregation.MeanMetric",
                columns=ColumnMapping(prediction_col="pred", target_col="label"),
            ),
        ],
        **kwargs,
    )


def _by_scope(result: EvaluationResult, column: str = "city") -> dict:
    return {row[column]: row for row in result.summary_df.to_dict("records")}


class WholeDatasetTest(TestCase):
    """Without segment columns the summary is a single aggregate row."""

    def test_matches_evaluator(self):
        """The one row holds what the evaluator computes over every row."""
        result = evaluate_dataframe(_DF, _config())
        expected = TorchMetricEvaluator(_config()).evaluate(_DF)
        self.assertEqual(len(result.summary_df), 1)
        row = result.summary_df.iloc[0]
        self.assertAlmostEqual(row["auroc"], expected["auroc"])
        self.assertAlmostEqual(row["mean_pred"], expected["mean_pred"])
        self.assertEqual(set(result.chart_df["segment"]), {"GLOBAL"})
        self.assertEqual(result.segment_columns, [])

    def test_accepts_dict_and_evaluator(self):
        """A config dict and a ready evaluator give the same summary."""
        config = {
            "metrics": [
                {
                    "name": "mean_pred",
                    "metric": "torchmetrics.aggregation.MeanMetric",
                    "columns": {"prediction_col": "pred", "target_col": "label"},
                }
            ]
        }
        from_dict = evaluate_dataframe(_DF, config).summary_df
        from_evaluator = evaluate_dataframe(
            _DF, TorchMetricEvaluator(config)
        ).summary_df
        pd.testing.assert_frame_equal(from_dict, from_evaluator)

    def test_no_charts_without_chartable_metrics(self):
        """A config with no binary or regression metric yields no chart data."""
        config = EvaluatorConfig(metrics=_config().metrics[1:])
        self.assertTrue(evaluate_dataframe(_DF, config).chart_df.empty)


class SegmentedTest(TestCase):
    """Segment columns split the summary, as in the evaluator task."""

    def test_global_first_then_segments(self):
        """GLOBAL leads; each segment matches evaluating its rows alone."""
        result = evaluate_dataframe(_DF, _config(segment_columns=["city"]))
        self.assertEqual(result.summary_df.iloc[0]["city"], "GLOBAL")
        rows = _by_scope(result)
        self.assertEqual(set(rows), {"GLOBAL", "sf", "nyc", NULL_SEGMENT})
        evaluator = TorchMetricEvaluator(_config())
        for city in ("sf", "nyc"):
            expected = evaluator.evaluate(_DF[_DF["city"] == city])
            self.assertAlmostEqual(rows[city]["auroc"], expected["auroc"])
            self.assertAlmostEqual(rows[city]["mean_pred"], expected["mean_pred"])
        self.assertAlmostEqual(rows[NULL_SEGMENT]["mean_pred"], 0.4)
        self.assertNotIn("_segment_row_count", result.summary_df.columns)

    def test_input_is_not_modified(self):
        """Filling segment nulls works on a copy."""
        df = _DF.copy()
        evaluate_dataframe(df, _config(segment_columns=["city"]))
        pd.testing.assert_frame_equal(df, _DF)

    def test_without_global_row(self):
        """enable_global_segment_evaluation=False leaves only segments."""
        result = evaluate_dataframe(
            _DF,
            _config(segment_columns=["city"], enable_global_segment_evaluation=False),
        )
        self.assertNotIn("GLOBAL", set(result.summary_df["city"]))

    def test_small_segments_dropped(self):
        """Segments under min_segment_row_count leave the summary and charts."""
        result = evaluate_dataframe(
            _DF, _config(segment_columns=["city"], min_segment_row_count=4)
        )
        self.assertEqual(set(_by_scope(result)), {"GLOBAL", "sf"})
        self.assertEqual(set(result.chart_df["segment"]), {"GLOBAL", "sf"})

    def test_missing_segment_column_raises(self):
        """A segment column absent from the data is an error."""
        with self.assertRaisesRegex(ValueError, "region"):
            evaluate_dataframe(_DF, _config(segment_columns=["region"]))

    def test_embedding_scoring_details_left_out(self):
        """Embedding bookkeeping keys never reach the summary."""
        rng = np.random.default_rng(0)
        df = pd.DataFrame(
            {
                "emb": list(rng.normal(size=(20, 3))),
                "label": [0] * 20,
                "city": ["sf", "nyc"] * 10,
            }
        )
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="norm",
                    metric="michelangelo.lib.evaluator.embedding_metrics.EmbeddingNorm",
                    columns=ColumnMapping(prediction_col="emb", target_col="label"),
                )
            ],
            segment_columns=["city"],
        )
        summary = evaluate_dataframe(df, config).summary_df
        self.assertEqual(sorted(summary.columns), ["city", "norm"])


class SanityTest(TestCase):
    """Sanity checks run against every scope."""

    def _checked(self, threshold: float, **kwargs) -> EvaluationResult:
        return evaluate_dataframe(
            _DF,
            _config(
                segment_columns=["city"],
                min_segment_row_count=3,
                sanity_checks=[
                    SanityCheck(
                        metric="auroc",
                        threshold=threshold,
                        operator=SanityCheckOperator.GTE,
                    )
                ],
            ),
            **kwargs,
        )

    def test_all_pass(self):
        """A low bar passes in every scope."""
        result = self._checked(0.0)
        self.assertTrue(result.passed)
        self.assertIsNone(result.failure_message())
        self.assertEqual(
            [r.scope for r in result.sanity_results],
            ["GLOBAL", "city=sf", "city=nyc"],
        )

    def test_breach_names_the_scope(self):
        """A breach fails the result and names its scope."""
        result = self._checked(0.99)
        self.assertFalse(result.passed)
        self.assertIn("test[city=nyc]/auroc", result.failure_message())

    def test_untargeted_dataset_runs_no_checks(self):
        """Checks for another dataset do not run, with a warning."""
        with self.assertLogs("michelangelo.lib.evaluator.dataframe", "WARNING"):
            result = self._checked(0.99, dataset_name="validation")
        self.assertEqual(result.sanity_results, [])
        self.assertTrue(result.passed)


class ReportTest(TestCase):
    """report() renders the result."""

    def test_report_has_table_and_charts(self):
        """The report carries the metrics table and the binary charts."""
        report = evaluate_dataframe(_DF, _config(segment_columns=["city"])).report(
            title="My eval"
        )
        self.assertIsInstance(report, EvaluationReport)
        self.assertGreater(len(report.spec.charts), 1)
