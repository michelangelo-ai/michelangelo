"""Tests for the declarative release that `ma sandbox` publishes."""

import base64
import json
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import yaml

from michelangelo.cli.sandbox import declarative

_RELEASE_DIR = (
    Path(__file__).parents[4] / "go" / "worker" / "declarative" / "testdata" / "release"
)
_VALUES_YAML = Path(__file__).parents[4] / "helm" / "michelangelo" / "values.yaml"
_DIGEST = "67972f66f48d0844ae64e77ff19aa38b3a051374fa6fd43f48436ec0ad251174"


class _FakeKubectl:
    """Records kubectl calls and answers the upload Job status."""

    def __init__(self, job_status="1|", logs=""):
        self.calls = []
        self.job_status = job_status
        self.logs = logs

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs.get("input")))
        if args[:3] == ["kubectl", "get", "job"]:
            return Mock(returncode=0, stdout=self.job_status, stderr="")
        if args[:2] == ["kubectl", "logs"]:
            return Mock(returncode=0, stdout=self.logs, stderr="")
        return Mock(returncode=0, stdout="", stderr="")

    def applied(self):
        """Return the objects sent to `kubectl apply -f -`."""
        [stdin] = [i for a, i in self.calls if a[:2] == ["kubectl", "apply"]]
        return {o["kind"]: o for o in json.loads(stdin)["items"]}


class DeclarativeHelmArgsTest(TestCase):
    """Test cases for `declarative_helm_args`."""

    def _run(self, enabled, fake):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workdir = Path(tmp.name)
        with patch.object(declarative.subprocess, "run", side_effect=fake):
            args = declarative.declarative_helm_args(enabled, workdir)
        return args, workdir

    def test_off_sets_enabled_false_and_touches_no_cluster(self):
        """Off turns the feature off explicitly and runs no kubectl."""
        fake = _FakeKubectl()
        args, _ = self._run(False, fake)
        self.assertEqual(args, ["--set", "apiserver.declarative.enabled=false"])
        self.assertEqual(fake.calls, [])

    def test_on_returns_release_args_with_escaped_dots(self):
        """On returns the release args and copies the release file."""
        args, workdir = self._run(True, _FakeKubectl())
        self.assertEqual(
            args,
            [
                "--set",
                "apiserver.declarative.enabled=true",
                "--set",
                "apiserver.declarative.defaultInterpreter=core-v0.1.0",
                "--set",
                "apiserver.declarative.releasesDir=/etc/michelangelo/declarative/releases",
                "--set-file",
                "apiserver.declarative.releases.core-v0\\.1\\.0="
                f"{workdir}/core-v0.1.0.yaml",
            ],
        )
        self.assertEqual(
            (workdir / "core-v0.1.0.yaml").read_bytes(),
            (_RELEASE_DIR / "core-v0.1.0.yaml").read_bytes(),
        )

    def test_releases_dir_matches_the_chart_default(self):
        """The CLI's releasesDir is the chart default it stands in for."""
        values = yaml.safe_load(_VALUES_YAML.read_text())
        self.assertEqual(
            declarative._RELEASES_DIR,
            values["apiserver"]["declarative"]["releasesDir"],
        )

    def test_on_replaces_the_upload_job_then_waits_for_it(self):
        """The finished Job is deleted before it is applied again."""
        fake = _FakeKubectl()
        self._run(True, fake)
        self.assertEqual(
            [args for args, _ in fake.calls],
            [
                [
                    "kubectl",
                    "delete",
                    "job",
                    "declarative-release-upload",
                    "--ignore-not-found=true",
                    "--wait=true",
                ],
                ["kubectl", "apply", "-f", "-"],
                [
                    "kubectl",
                    "get",
                    "job",
                    "declarative-release-upload",
                    "-o",
                    "jsonpath={.status.succeeded}|{.status.failed}",
                ],
            ],
        )

    def test_configmap_holds_the_committed_tar(self):
        """The ConfigMap carries the committed tar bytes."""
        fake = _FakeKubectl()
        self._run(True, fake)
        configmap = fake.applied()["ConfigMap"]
        self.assertEqual(configmap["metadata"]["name"], "declarative-release")
        self.assertEqual(
            base64.b64decode(configmap["binaryData"]["core-v0.1.0.tar.gz"]),
            (_RELEASE_DIR / "core-v0.1.0.tar.gz").read_bytes(),
        )

    def test_job_uses_the_bucket_setup_image_endpoint_and_secret(self):
        """The Job reuses the bucket setup image, endpoint, and secret."""
        fake = _FakeKubectl()
        self._run(True, fake)
        job = fake.applied()["Job"]
        self.assertEqual(job["metadata"]["name"], "declarative-release-upload")
        self.assertEqual(job["spec"]["backoffLimit"], 0)
        pod = job["spec"]["template"]["spec"]
        self.assertEqual(pod["restartPolicy"], "Never")
        [container] = pod["containers"]
        self.assertEqual(container["image"], "amazon/aws-cli:latest")
        self.assertEqual(
            {e["name"]: e["value"] for e in container["env"]},
            {
                "AWS_ENDPOINT_URL": "http://objectstore:9091",
                "BUCKET": "default",
                "KEY": "interpreters/core-v0.1.0.tar.gz",
                "FILE": "/release/core-v0.1.0.tar.gz",
                "SHA256": _DIGEST,
            },
        )
        self.assertEqual(
            {m["mountPath"]: m["name"] for m in container["volumeMounts"]},
            {"/root/.aws": "aws-credentials", "/release": "release"},
        )
        self.assertEqual(
            pod["volumes"],
            [
                {
                    "name": "aws-credentials",
                    "secret": {"secretName": "aws-credentials"},
                },
                {"name": "release", "configMap": {"name": "declarative-release"}},
            ],
        )

    def test_other_published_bytes_stop_the_command(self):
        """Other bytes at the artifact URI stop the command."""
        fake = _FakeKubectl(
            job_status="|1",
            logs=f"RELEASE_CHANGED s3://default/interpreters/core-v0.1.0.tar.gz "
            f"has sha256 abc, want {_DIGEST}\n",
        )
        with self.assertRaises(SystemExit) as raised:
            self._run(True, fake)
        self.assertEqual(
            str(raised.exception.code),
            "ERROR: the published release changed. "
            "s3://default/interpreters/core-v0.1.0.tar.gz holds other bytes than "
            "the committed core-v0.1.0.tar.gz. Publish a new release version "
            "instead of editing core-v0.1.0.",
        )

    def test_other_job_failure_reports_the_job_log(self):
        """Any other Job failure shows the Job log."""
        fake = _FakeKubectl(job_status="|1", logs="Could not connect to endpoint\n")
        with self.assertRaises(SystemExit) as raised:
            self._run(True, fake)
        self.assertEqual(
            str(raised.exception.code),
            "ERROR: job/declarative-release-upload failed:\n"
            "Could not connect to endpoint",
        )

    def test_job_that_never_finishes_times_out(self):
        """A Job that never finishes stops the command."""
        fake = _FakeKubectl(job_status="|")
        with (
            patch.object(declarative.time, "monotonic", side_effect=[0, 0, 301]),
            patch.object(declarative.time, "sleep") as sleep,
            self.assertRaises(SystemExit) as raised,
        ):
            self._run(True, fake)
        sleep.assert_called_once_with(2)
        self.assertEqual(
            str(raised.exception.code),
            "ERROR: job/declarative-release-upload did not finish in 300s.",
        )
