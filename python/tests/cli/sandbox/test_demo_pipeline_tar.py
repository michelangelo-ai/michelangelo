"""Validation tests for the committed demo pipeline tarball."""

import ast
import json
import tarfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
DEMO_PIPELINE_DIR = REPO_ROOT / "python/michelangelo/cli/sandbox/demo/pipeline"
BERT_LOCAL_TAR = DEMO_PIPELINE_DIR / "bert_local.tar"
PIPELINERUN_YAML = DEMO_PIPELINE_DIR / "pipelinerun.yaml"
BERT_COLA_PY = REPO_ROOT / "python/examples/bert_cola/bert_cola.py"


class TestBertLocalTar(unittest.TestCase):
    """Verify bert_local.tar is a valid gzip tar matching bert_cola.py."""

    def test_is_clean_gzip_tar_with_expected_entries(self):
        """Archive is gzipped tar with no macOS junk or home-directory paths."""
        with tarfile.open(BERT_LOCAL_TAR, "r:gz") as tar:
            names = [m.name for m in tar.getmembers()]
            self.assertIn("meta.json", names)
            for name in names:
                self.assertNotIn("__MACOSX", name)
                self.assertNotIn(".DS_Store", name)
                self.assertNotIn("/Users/", name)
                self.assertNotIn(":/", name)

            meta_file = tar.extractfile("meta.json")
            self.assertIsNotNone(meta_file)
            assert meta_file is not None
            meta = json.loads(meta_file.read().decode("utf-8"))
            main_file = meta["main_file"]
            self.assertEqual("/python/examples/bert_cola/bert_cola.py", main_file)
            self.assertEqual("train_workflow", meta["main_function"])
            self.assertIn(main_file, names)
            self.assertIn("/python/michelangelo/uniflow/plugins/ray/task.star", names)
            self.assertIn("/python/michelangelo/uniflow/commons.star", names)

            for member in tar.getmembers():
                if not member.isfile() or member.name == "meta.json":
                    continue
                extracted = tar.extractfile(member)
                self.assertIsNotNone(extracted)
                assert extracted is not None
                src = extracted.read().decode("utf-8")
                tree = ast.parse(src)
                for node in tree.body:
                    if (
                        isinstance(node, ast.Expr)
                        and isinstance(node.value, ast.Call)
                        and isinstance(node.value.func, ast.Name)
                        and node.value.func.id == "load"
                    ):
                        target = node.value.args[0].value
                        if not target.startswith("@"):
                            self.assertIn(target, names)

    def test_train_workflow_accepts_pipelinerun_kwargs(self):
        """Transpiled train_workflow signature matches bert_cola.py and yaml."""
        with tarfile.open(BERT_LOCAL_TAR, "r:gz") as tar:
            meta_file = tar.extractfile("meta.json")
            self.assertIsNotNone(meta_file)
            assert meta_file is not None
            meta = json.loads(meta_file.read().decode("utf-8"))
            packed_file = tar.extractfile(meta["main_file"])
            self.assertIsNotNone(packed_file)
            assert packed_file is not None
            packed_src = packed_file.read().decode("utf-8")

        packed_tree = ast.parse(packed_src)
        packed_fn = next(
            node
            for node in packed_tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "train_workflow"
        )
        packed_args = [arg.arg for arg in packed_fn.args.args]
        packed_defaults = [ast.literal_eval(d) for d in packed_fn.args.defaults]

        src_tree = ast.parse(BERT_COLA_PY.read_text(encoding="utf-8"))
        src_fn = next(
            node
            for node in src_tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "train_workflow"
        )
        src_args = [arg.arg for arg in src_fn.args.args]
        src_defaults = [ast.literal_eval(d) for d in src_fn.args.defaults]

        self.assertEqual(["path", "name", "tokenizer_max_length"], src_args)
        self.assertEqual(["nyu-mll/glue", "cola", 128], src_defaults)
        self.assertEqual(src_args, packed_args)
        self.assertEqual(src_defaults, packed_defaults)

        ray_calls = {
            node.func.args[0].value: {
                kw.arg: kw.value.id
                for kw in node.keywords
                if isinstance(kw.value, ast.Name)
            }
            for node in ast.walk(packed_fn)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Call)
            and isinstance(node.func.func, ast.Name)
            and node.func.func.id == "__ray_task"
            and node.func.args
            and isinstance(node.func.args[0], ast.Constant)
            and isinstance(node.func.args[0].value, str)
        }
        self.assertEqual(
            {
                "path": "path",
                "name": "name",
                "tokenizer_max_length": "tokenizer_max_length",
            },
            ray_calls["examples.bert_cola.data.load_data"],
        )
        self.assertEqual(
            {"tokenizer_max_length": "tokenizer_max_length"},
            ray_calls["examples.bert_cola.assembler.assembler"],
        )

        pipelinerun = yaml.safe_load(PIPELINERUN_YAML.read_text(encoding="utf-8"))
        kw_args = pipelinerun["spec"]["input"]["kw_args"]
        for key in kw_args:
            self.assertIn(key, packed_args)


if __name__ == "__main__":
    unittest.main()
