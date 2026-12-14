"""Tests for the michelangelo.lib.evaluator package exports."""

from __future__ import annotations

import importlib
import subprocess
import sys
from unittest import TestCase

import michelangelo.lib.evaluator as evaluator_pkg


class PackageExportsTest(TestCase):
    """Every public name resolves from the package to the submodule's object."""

    def test_every_export_resolves_to_its_definition(self):
        """Each name in __all__ is the same object its defining module exports."""
        for name, module in evaluator_pkg._EXPORTS.items():
            with self.subTest(name=name):
                self.assertIs(
                    getattr(evaluator_pkg, name),
                    getattr(importlib.import_module(module), name),
                )

    def test_exports_are_listed_by_the_defining_module(self):
        """A name is only re-exported when its module lists it in __all__."""
        for name, module in evaluator_pkg._EXPORTS.items():
            with self.subTest(name=name):
                module_all = getattr(importlib.import_module(module), "__all__", None)
                if module_all is not None:
                    self.assertIn(name, module_all)

    def test_unknown_name_raises_attribute_error(self):
        """An unknown name is an AttributeError, as for any module."""
        with self.assertRaises(AttributeError):
            evaluator_pkg.NotAMetric  # noqa: B018

    def test_all_matches_exports(self):
        """__all__ lists exactly the names the package resolves."""
        self.assertEqual(sorted(evaluator_pkg.__all__), sorted(evaluator_pkg._EXPORTS))

    def test_dir_lists_exports(self):
        """dir() shows the exports, so tab completion finds them."""
        self.assertTrue(set(evaluator_pkg.__all__) <= set(dir(evaluator_pkg)))

    def test_package_import_does_not_import_torch_or_pandas(self):
        """Importing the package alone stays light; heavy deps load on first use."""
        code = (
            "import sys, michelangelo.lib.evaluator; "
            "heavy = ('torch', 'pandas', 'torchmetrics'); "
            "print(sorted(m for m in heavy if m in sys.modules))"
        )
        out = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=True
        )
        self.assertEqual(out.stdout.strip(), "[]")
