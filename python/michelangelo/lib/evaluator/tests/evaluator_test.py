"""Tests for michelangelo.lib.evaluator.evaluator."""

from __future__ import annotations

import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import pandas as pd
import torch
from pandas.errors import UndefinedVariableError
from torchmetrics import Metric

from michelangelo.lib.evaluator.embedding_metrics import (
    EmbeddingCosineSimilarity,
    EmbeddingEffectiveRank,
    EmbeddingNullRate,
    EmbeddingZeroRate,
)
from michelangelo.lib.evaluator.evaluator import (
    TorchMetricEvaluator,
    create_evaluator,
)
from michelangelo.lib.exceptions import ConfigurationError
from michelangelo.workflow.schema.evaluator import (
    ColumnMapping,
    EvaluatorConfig,
    MetricConfig,
)


class _SumOfCosts(Metric):
    """Custom metric that consumes an extra column through **kwargs."""

    _metric_type = "classification"

    def __init__(self) -> None:
        super().__init__()
        self.add_state("total", default=torch.tensor(0.0))

    def update(self, preds: torch.Tensor, target: torch.Tensor, **kwargs) -> None:
        self.total += kwargs["cost"].sum()

    def compute(self) -> torch.Tensor:
        return self.total


class _IgnoresExtras(Metric):
    """Custom metric whose update() takes no **kwargs."""

    _metric_type = "classification"

    def __init__(self) -> None:
        super().__init__()
        self.add_state("count", default=torch.tensor(0.0))

    def update(self, preds: torch.Tensor, target: torch.Tensor) -> None:
        self.count += preds.numel()

    def compute(self) -> torch.Tensor:
        return self.count


_DF = pd.DataFrame(
    {
        "pred": [0.9, 0.8, 0.3, 0.1],
        "label": [1, 1, 0, 0],
        "cost": [1.0, 2.0, 3.0, 4.0],
        "city": ["SF", "SF", "LA", "LA"],
    }
)


def _config(**kwargs) -> EvaluatorConfig:
    """Config with a single binary AUROC over (pred, label)."""
    return EvaluatorConfig(
        metrics=[
            MetricConfig(
                name="auroc",
                metric="torchmetrics.classification.BinaryAUROC",
                columns=ColumnMapping(prediction_col="pred", target_col="label"),
            )
        ],
        **kwargs,
    )


class ConstructionTest(TestCase):
    """The evaluator accepts every documented config form."""

    def test_from_config_object(self):
        """From config object."""
        evaluator = TorchMetricEvaluator(_config())
        self.assertEqual(evaluator.get_metric_names(), ["auroc"])

    def test_from_dict(self):
        """From dict."""
        evaluator = TorchMetricEvaluator(
            {
                "metrics": [
                    {
                        "name": "auroc",
                        "metric": "torchmetrics.classification.BinaryAUROC",
                        "columns": {"prediction_col": "pred", "target_col": "label"},
                    }
                ]
            }
        )
        self.assertEqual(evaluator.get_metric_names(), ["auroc"])

    def test_from_yaml_path(self):
        """From yaml path."""
        yaml_text = (
            "metrics:\n"
            "  - name: auroc\n"
            "    metric: torchmetrics.classification.BinaryAUROC\n"
            "    columns:\n"
            "      prediction_col: pred\n"
            "      target_col: label\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "evaluator.yaml"
            path.write_text(yaml_text)
            self.assertEqual(TorchMetricEvaluator(path).get_metric_names(), ["auroc"])

    def test_invalid_config_type_raises(self):
        """Invalid config type raises."""
        with self.assertRaises(TypeError):
            TorchMetricEvaluator(42)

    def test_metric_without_columns_raises(self):
        """A metric with no columns fails construction instead of being skipped."""
        config = {
            "metrics": [
                {
                    "name": "auroc",
                    "metric": "torchmetrics.classification.BinaryAUROC",
                    "columns": {"prediction_col": "pred", "target_col": "label"},
                },
                {"name": "erank", "metric": "torchmetrics.aggregation.MeanMetric"},
                {"name": "norm", "metric": "torchmetrics.aggregation.MeanMetric"},
            ]
        }
        with self.assertRaisesRegex(
            ConfigurationError, r"\['erank', 'norm'\].*columns\.prediction_col"
        ):
            TorchMetricEvaluator(config)

    def test_create_evaluator_helper(self):
        """Create evaluator helper."""
        self.assertIsInstance(create_evaluator(_config()), TorchMetricEvaluator)

    def test_repr_reports_counts(self):
        """Repr reports counts."""
        self.assertEqual(
            repr(TorchMetricEvaluator(_config())),
            "TorchMetricEvaluator(metrics=1, collections=1)",
        )


class EvaluateTest(TestCase):
    """evaluate() computes every configured metric over a DataFrame."""

    def test_computes_a_scalar_metric(self):
        """Computes a scalar metric."""
        results = TorchMetricEvaluator(_config()).evaluate(_DF)
        self.assertEqual(set(results), {"auroc"})
        self.assertAlmostEqual(results["auroc"], 1.0)

    def test_filter_expr_restricts_the_rows(self):
        """Filter expr restricts the rows."""
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="count",
                    metric=f"{__name__}._IgnoresExtras",
                    columns=ColumnMapping(prediction_col="pred", target_col="label"),
                    filter_expr="pred > 0.5",
                )
            ]
        )
        results = TorchMetricEvaluator(config).evaluate(_DF)
        self.assertEqual(results["count"], 2.0)

    def test_aggregation_metric_needs_no_target(self):
        """Aggregation metric needs no target."""
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="mean_pred",
                    metric="torchmetrics.aggregation.MeanMetric",
                    columns=ColumnMapping(prediction_col="pred", target_col="label"),
                )
            ]
        )
        results = TorchMetricEvaluator(config).evaluate(_DF)
        self.assertAlmostEqual(results["mean_pred"], 0.525, places=5)

    def test_prediction_only_metrics_need_no_target_col(self):
        """Aggregation and embedding metrics run without a target_col."""
        df = pd.DataFrame(
            {"pred": [0.1, 0.4, 0.6, 1.0], "emb": [[1.0, 0.0], [0.0, 1.0]] * 2}
        )
        evaluator = TorchMetricEvaluator(
            {
                "metrics": [
                    {
                        "name": "mean_pred",
                        "metric": "torchmetrics.aggregation.MeanMetric",
                        "columns": {"prediction_col": "pred"},
                    },
                    {
                        "name": "norm",
                        "metric": "michelangelo.lib.evaluator.embedding_metrics."
                        "EmbeddingNorm",
                        "columns": {"prediction_col": "emb"},
                    },
                ]
            }
        )
        self.assertEqual(evaluator.get_required_columns(), {"pred", "emb"})
        evaluator.validate_dataset(df)
        results = evaluator.evaluate(df)
        self.assertAlmostEqual(results["mean_pred"], 0.525, places=5)
        self.assertAlmostEqual(results["norm"], 1.0, places=5)

    def test_label_metric_without_target_col_raises(self):
        """A metric that compares against a label still needs target_col."""
        with self.assertRaisesRegex(ConfigurationError, r"\['auroc'\].*target_col"):
            TorchMetricEvaluator(
                {
                    "metrics": [
                        {
                            "name": "auroc",
                            "metric": "torchmetrics.classification.BinaryAUROC",
                            "columns": {"prediction_col": "pred"},
                        }
                    ]
                }
            )

    def test_embedding_metric_gets_predictions_only(self):
        """An embedding metric is updated without a target.

        No targets are extracted for it, so passing one would KeyError.
        """
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="emb_cosine_mean",
                    metric=f"{EmbeddingCosineSimilarity.__module__}.{EmbeddingCosineSimilarity.__name__}",
                    params={"stat": "mean"},
                    columns=ColumnMapping(
                        prediction_col="embedding", target_col="user_id"
                    ),
                ),
            ]
        )

        # Every row points the same way, so all pairwise cosines are 1.
        data = pd.DataFrame(
            {
                "embedding": [[1.0, 1.0], [2.0, 2.0], [3.0, 3.0]],
                "user_id": ["a", "b", "c"],
            }
        )

        results = TorchMetricEvaluator(config).evaluate(data)

        self.assertAlmostEqual(results["emb_cosine_mean"], 1.0, places=5)

    def test_embedding_metrics_report_rows_scored_and_dim(self):
        """Scored rows and dimension are returned only when asked for."""
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name=name,
                    metric=f"{EmbeddingCosineSimilarity.__module__}.{EmbeddingCosineSimilarity.__name__}",
                    params=params,
                    columns=ColumnMapping(
                        prediction_col="embedding", target_col="user_id"
                    ),
                )
                for name, params in (
                    ("emb_cosine_mean", {"stat": "mean"}),
                    ("emb_cosine_p50", {"stat": "p50", "max_samples": 20}),
                )
            ]
        )
        rng = np.random.default_rng(0)
        embeddings = [*rng.normal(size=(50, 4)), None]
        data = pd.DataFrame(
            {"embedding": embeddings, "user_id": [f"u{i}" for i in range(51)]}
        )

        evaluator = TorchMetricEvaluator(config)
        self.assertEqual(
            sorted(evaluator.evaluate(data)), ["emb_cosine_mean", "emb_cosine_p50"]
        )
        results = evaluator.evaluate(data, include_scoring_details=True)

        self.assertEqual(results["_scored_rows/emb_cosine_mean"], 50)
        self.assertEqual(results["_scored_rows/emb_cosine_p50"], 20)
        self.assertEqual(results["_scored_dim/emb_cosine_mean"], 4)
        self.assertEqual(results["_scored_dim/emb_cosine_p50"], 4)

    def test_sampled_embedding_metric_samples_by_index_col(self):
        """The sample is drawn by the IDs in index_col.

        Shuffling the rows therefore leaves the result unchanged.
        """
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="emb_cosine_p50",
                    metric=f"{EmbeddingCosineSimilarity.__module__}.{EmbeddingCosineSimilarity.__name__}",
                    params={"stat": "p50", "max_samples": 20},
                    columns=ColumnMapping(
                        prediction_col="embedding",
                        target_col="user_id",
                        index_col="user_id",
                    ),
                ),
            ]
        )
        rng = np.random.default_rng(0)
        data = pd.DataFrame(
            {
                "embedding": list(rng.normal(size=(200, 4))),
                "user_id": [f"u{i}" for i in range(200)],
            }
        )

        first = TorchMetricEvaluator(config).evaluate(data)["emb_cosine_p50"]
        shuffled = TorchMetricEvaluator(config).evaluate(
            data.sample(frac=1, random_state=1)
        )["emb_cosine_p50"]

        self.assertAlmostEqual(first, shuffled, places=6)

    def test_embedding_row_rates_see_missing_rows(self):
        """Null and zero rates get the raw column, so a missing vector is counted.

        Stacking the column into a tensor would crash on the missing row.
        """
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name=name,
                    metric=f"{cls.__module__}.{cls.__name__}",
                    params={},
                    columns=ColumnMapping(
                        prediction_col="embedding", target_col="user_id"
                    ),
                )
                for name, cls in (
                    ("emb_null_rate", EmbeddingNullRate),
                    ("emb_zero_rate", EmbeddingZeroRate),
                )
            ]
        )
        data = pd.DataFrame(
            {
                "embedding": [[1.0, 2.0], None, [0.0, 0.0], [3.0, 4.0]],
                "user_id": ["a", "b", "c", "d"],
            }
        )

        results = TorchMetricEvaluator(config).evaluate(data)

        self.assertAlmostEqual(results["emb_null_rate"], 0.25, places=5)
        self.assertAlmostEqual(results["emb_zero_rate"], 0.25, places=5)

    def test_embedding_metrics_skip_null_rows_next_to_regular_metrics(self):
        """Geometry metrics skip the null rows that the row rates count.

        They run next to a regular metric on other columns, with no filter_expr.
        """

        def metric(name, cls, params=None):
            return MetricConfig(
                name=name,
                metric=f"{cls.__module__}.{cls.__name__}",
                params=params or {},
                columns=ColumnMapping(prediction_col="embedding", target_col="user_id"),
            )

        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="auroc",
                    metric="torchmetrics.classification.BinaryAUROC",
                    params={},
                    columns=ColumnMapping(prediction_col="score", target_col="label"),
                ),
                metric("emb_cosine_mean", EmbeddingCosineSimilarity),
                metric("emb_cosine_p50", EmbeddingCosineSimilarity, {"stat": "p50"}),
                metric("emb_rank", EmbeddingEffectiveRank, {"spectrum": "singular"}),
                metric("emb_null_rate", EmbeddingNullRate),
                metric("emb_zero_rate", EmbeddingZeroRate),
            ]
        )
        data = pd.DataFrame(
            {
                "embedding": [[1.0, 0.0], None, [0.0, 1.0], [2.0, 0.0], None],
                "user_id": ["a", "b", "c", "d", "e"],
                "score": [0.9, 0.1, 0.8, 0.3, 0.2],
                "label": [1, 0, 1, 0, 0],
            }
        )

        results = TorchMetricEvaluator(config).evaluate(data)

        self.assertAlmostEqual(results["auroc"], 1.0, places=5)
        # Pairs of the 3 present rows: 0, 1, 0.
        self.assertAlmostEqual(results["emb_cosine_mean"], 1 / 3, places=5)
        self.assertAlmostEqual(results["emb_cosine_p50"], 0.0, places=5)
        # Singular values of [[1, 0], [0, 1], [2, 0]]: sqrt(5) and 1.
        p = torch.tensor([5**0.5, 1.0]) / (5**0.5 + 1)
        self.assertAlmostEqual(
            results["emb_rank"], torch.exp(-(p * p.log()).sum()).item(), places=4
        )
        self.assertAlmostEqual(results["emb_null_rate"], 0.4, places=5)
        self.assertEqual(results["emb_zero_rate"], 0.0)

    def test_aggregation_subclass_outside_torchmetrics_ignores_target(self):
        """A MeanMetric subclass outside torchmetrics still gets predictions only.

        Its path does not resolve to aggregation; otherwise the target would
        become MeanMetric's ``weight``.
        """
        from torchmetrics.aggregation import MeanMetric

        class TeamMean(MeanMetric):
            pass

        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="team_mean",
                    metric="team.custom_metrics.TeamMean",
                    params={},
                    columns=ColumnMapping(prediction_col="values", target_col="label"),
                ),
            ]
        )
        data = pd.DataFrame({"values": [1.0, 2.0, 3.0], "label": [0, 0, 1]})

        mock_module = type("MockModule", (), {"TeamMean": TeamMean})()
        with patch("importlib.import_module", return_value=mock_module):
            results = TorchMetricEvaluator(config).evaluate(data)

        # Unweighted mean is 2.0; treating `label` as weights would give 3.0.
        self.assertAlmostEqual(results["team_mean"], 2.0, places=5)

    def test_extra_columns_reach_a_custom_metric(self):
        """Extra columns reach a custom metric."""
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="cost",
                    metric=f"{__name__}._SumOfCosts",
                    columns=ColumnMapping(
                        prediction_col="pred",
                        target_col="label",
                        extra_cols={"cost": "cost"},
                    ),
                )
            ]
        )
        results = TorchMetricEvaluator(config).evaluate(_DF)
        self.assertAlmostEqual(results["cost"], 10.0)

    def test_extra_columns_are_withheld_from_metrics_that_reject_them(self):
        """Extra columns are withheld from metrics that reject them."""
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="count",
                    metric=f"{__name__}._IgnoresExtras",
                    columns=ColumnMapping(
                        prediction_col="pred",
                        target_col="label",
                        extra_cols={"cost": "cost"},
                    ),
                )
            ]
        )
        results = TorchMetricEvaluator(config).evaluate(_DF)
        self.assertEqual(results["count"], 4.0)

    def test_multi_element_results_are_not_scalarized(self):
        """Multi element results are not scalarized."""
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="per_class",
                    metric="torchmetrics.classification.MulticlassAUROC",
                    params={"num_classes": 2, "average": None},
                    columns=ColumnMapping(prediction_col="probs", target_col="label"),
                )
            ]
        )
        df = pd.DataFrame(
            {"probs": [[0.9, 0.1], [0.2, 0.8], [0.7, 0.3]], "label": [0, 1, 0]}
        )
        results = TorchMetricEvaluator(config).evaluate(df)
        self.assertIsInstance(results["per_class"], torch.Tensor)
        self.assertEqual(results["per_class"].numel(), 2)

    def test_evaluating_twice_does_not_accumulate_state(self):
        """Evaluating twice does not accumulate state."""
        evaluator = TorchMetricEvaluator(_config())
        first = evaluator.evaluate(_DF)
        second = evaluator.evaluate(_DF)
        self.assertAlmostEqual(first["auroc"], second["auroc"])

    def test_unusable_filter_expression_raises(self):
        """Unusable filter expression raises."""
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="auroc",
                    metric="torchmetrics.classification.BinaryAUROC",
                    columns=ColumnMapping(prediction_col="pred", target_col="label"),
                    filter_expr="no_such_column > 1",
                )
            ]
        )
        with self.assertRaises(UndefinedVariableError):
            TorchMetricEvaluator(config).evaluate(_DF)


class ComputeTest(TestCase):
    """compute() reads whatever state the collections currently hold."""

    def test_computes_from_accumulated_state(self):
        """Computes from accumulated state."""
        evaluator = TorchMetricEvaluator(_config())
        collection = next(iter(evaluator.collections.values()))
        collection.update(
            torch.tensor([0.9, 0.1]), torch.tensor([1, 0], dtype=torch.long)
        )
        self.assertAlmostEqual(evaluator.compute()["auroc"], 1.0)


class ColumnIntrospectionTest(TestCase):
    """The evaluator reports which columns its metrics need."""

    def test_required_columns(self):
        """Required columns."""
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="auroc",
                    metric="torchmetrics.classification.BinaryAUROC",
                    columns=ColumnMapping(
                        prediction_col="pred",
                        target_col="label",
                        index_col="query",
                        sample_weight_col="weight",
                        extra_cols={"cost": "cost_col"},
                    ),
                )
            ]
        )
        self.assertEqual(
            TorchMetricEvaluator(config).get_required_columns(),
            {"pred", "label", "query", "weight", "cost_col"},
        )

    def test_segment_columns_are_required_too(self):
        """Segment columns are required too."""
        config = _config(segment_columns=["city"])
        self.assertIn("city", TorchMetricEvaluator(config).get_required_columns())

    def test_column_mappings_are_listed(self):
        """Column mappings are listed."""
        mappings = TorchMetricEvaluator(_config()).get_column_mappings()
        self.assertEqual(len(mappings), 1)
        self.assertEqual(mappings[0].prediction_col, "pred")

    def test_validate_dataset_accepts_a_complete_frame(self):
        """Validate dataset accepts a complete frame."""
        TorchMetricEvaluator(_config()).validate_dataset(_DF)

    def test_validate_dataset_names_every_missing_column(self):
        """Validate dataset names every missing column."""
        config = EvaluatorConfig(
            metrics=[
                MetricConfig(
                    name="auroc",
                    metric="torchmetrics.classification.BinaryAUROC",
                    columns=ColumnMapping(
                        prediction_col="missing_pred",
                        target_col="missing_label",
                        index_col="missing_index",
                        sample_weight_col="missing_weight",
                    ),
                )
            ]
        )
        with self.assertRaises(ValueError) as ctx:
            TorchMetricEvaluator(config).validate_dataset(_DF)
        message = str(ctx.exception)
        for expected in (
            "prediction_col:missing_pred",
            "target_col:missing_label",
            "index_col:missing_index",
            "sample_weight_col:missing_weight",
        ):
            self.assertIn(expected, message)

    def test_scoring_details_only_when_asked(self):
        """compute() returns an embedding metric's scored rows only on request."""
        evaluator = TorchMetricEvaluator(
            {
                "metrics": [
                    {
                        "name": "norm",
                        "metric": "michelangelo.lib.evaluator.embedding_metrics."
                        "EmbeddingNorm",
                        "columns": {"prediction_col": "emb", "target_col": "label"},
                    }
                ]
            }
        )
        collection = next(iter(evaluator.collections.values()))
        collection["norm"].update(torch.ones(3, 2))
        self.assertEqual(sorted(evaluator.compute()), ["norm"])
        details = evaluator.compute(include_scoring_details=True)
        self.assertEqual(details["_scored_rows/norm"], 3)
        self.assertEqual(details["_scored_dim/norm"], 2)
