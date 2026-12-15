"""Publish the committed declarative interpreter release to the sandbox."""

import base64
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

import yaml

RELEASE_VERSION = "core-v0.1.0"

# The sandbox publishes the committed pair as is: an assembled tar has the same
# bytes only on the same Python and zlib, so its digest would depend on the host.
_RELEASE_DIR = (
    Path(__file__).parents[4] / "go" / "worker" / "declarative" / "testdata" / "release"
)

# The chart's default for apiserver.declarative.releasesDir. `--reuse-values`
# never merges a chart default added after the release was installed, so a
# long-lived cluster would render this value empty and the chart would refuse it.
_RELEASES_DIR = "/etc/michelangelo/declarative/releases"

_CONFIGMAP = "declarative-release"
_JOB = "declarative-release-upload"
_JOB_TIMEOUT_SECONDS = 300
_CHANGED_MARKER = "RELEASE_CHANGED"

# Same image, endpoint, and credentials secret as sandbox-bucket-setup.yaml.
_AWS_CLI_IMAGE = "amazon/aws-cli:latest"
_OBJECT_STORE_ENDPOINT = "http://objectstore:9091"
_CREDENTIALS_SECRET = "aws-credentials"

# Only a 404 counts as absent: a transient S3 error must not overwrite an
# object that holds other bytes.
_UPLOAD_SCRIPT = f"""\
set -euo pipefail
aws=(aws --endpoint-url "$AWS_ENDPOINT_URL")
uri="s3://$BUCKET/$KEY"
if head=$("${{aws[@]}}" s3api head-object --bucket "$BUCKET" --key "$KEY" 2>&1); then
  "${{aws[@]}}" s3 cp "$uri" /tmp/published
  actual=$(sha256sum /tmp/published | cut -d' ' -f1)
  if [ "$actual" != "$SHA256" ]; then
    echo "{_CHANGED_MARKER} $uri has sha256 $actual, want $SHA256"
    exit 3
  fi
  echo "$uri is unchanged"
elif grep -q '(404)' <<<"$head"; then
  "${{aws[@]}}" s3 cp "$FILE" "$uri"
  echo "$uri written"
else
  echo "$head"
  exit 1
fi
"""


def declarative_helm_args(enabled: bool, workdir: Path) -> list[str]:
    """Publish the release and return the helm arguments for it.

    Off is explicit because `helm upgrade --reuse-values` keeps an earlier on.
    The caller keeps `workdir` until its last helm call, which reads the
    `--set-file` path.
    """
    if not enabled:
        return ["--set", "apiserver.declarative.enabled=false"]

    tar_name = f"{RELEASE_VERSION}.tar.gz"
    yaml_name = f"{RELEASE_VERSION}.yaml"
    tar = (_RELEASE_DIR / tar_name).read_bytes()
    release = yaml.safe_load((_RELEASE_DIR / yaml_name).read_text())
    sha256 = release["digest"].removeprefix("sha256:")
    if hashlib.sha256(tar).hexdigest() != sha256:
        _fail(f"{tar_name} does not match the digest in {yaml_name}.")
    bucket, _, key = release["artifact"].removeprefix("s3://").partition("/")

    _publish(tar_name, tar, bucket, key, sha256, release["artifact"])

    shutil.copyfile(_RELEASE_DIR / yaml_name, workdir / yaml_name)
    escaped = RELEASE_VERSION.replace(".", "\\.")
    return [
        "--set",
        "apiserver.declarative.enabled=true",
        "--set",
        f"apiserver.declarative.defaultInterpreter={RELEASE_VERSION}",
        "--set",
        f"apiserver.declarative.releasesDir={_RELEASES_DIR}",
        "--set-file",
        f"apiserver.declarative.releases.{escaped}={workdir / yaml_name}",
    ]


def _publish(
    tar_name: str, tar: bytes, bucket: str, key: str, sha256: str, artifact: str
):
    configmap = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": _CONFIGMAP},
        "binaryData": {tar_name: base64.b64encode(tar).decode()},
    }
    env = {
        "AWS_ENDPOINT_URL": _OBJECT_STORE_ENDPOINT,
        "BUCKET": bucket,
        "KEY": key,
        "FILE": f"/release/{tar_name}",
        "SHA256": sha256,
    }
    job = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": _JOB},
        "spec": {
            "backoffLimit": 0,
            "template": {
                "spec": {
                    "restartPolicy": "Never",
                    "containers": [
                        {
                            "name": "upload",
                            "image": _AWS_CLI_IMAGE,
                            "imagePullPolicy": "IfNotPresent",
                            "command": ["/bin/bash", "-c", _UPLOAD_SCRIPT],
                            "env": [{"name": k, "value": v} for k, v in env.items()],
                            "volumeMounts": [
                                {"name": "aws-credentials", "mountPath": "/root/.aws"},
                                {"name": "release", "mountPath": "/release"},
                            ],
                        }
                    ],
                    "volumes": [
                        {
                            "name": "aws-credentials",
                            "secret": {"secretName": _CREDENTIALS_SECRET},
                        },
                        {"name": "release", "configMap": {"name": _CONFIGMAP}},
                    ],
                }
            },
        },
    }

    # A finished Job is immutable, so each command replaces it to run it again.
    _kubectl("delete", "job", _JOB, "--ignore-not-found=true", "--wait=true")
    _kubectl(
        "apply",
        "-f",
        "-",
        stdin=json.dumps(
            {"apiVersion": "v1", "kind": "List", "items": [configmap, job]}
        ),
    )

    if not _wait_for_job():
        logs = _kubectl("logs", f"job/{_JOB}", check=False).strip()
        if _CHANGED_MARKER in logs:
            _fail(
                f"the published release changed. {artifact} holds other bytes "
                f"than the committed {tar_name}. Publish a new release version "
                f"instead of editing {RELEASE_VERSION}."
            )
        _fail(f"job/{_JOB} failed:\n{logs}")
    print(f"Published declarative release {RELEASE_VERSION} to {artifact}")


def _wait_for_job() -> bool:
    deadline = time.monotonic() + _JOB_TIMEOUT_SECONDS
    while True:
        succeeded, _, failed = _kubectl(
            "get",
            "job",
            _JOB,
            "-o",
            "jsonpath={.status.succeeded}|{.status.failed}",
        ).partition("|")
        if succeeded.strip():
            return True
        if failed.strip():
            return False
        if time.monotonic() > deadline:
            _fail(f"job/{_JOB} did not finish in {_JOB_TIMEOUT_SECONDS}s.")
        time.sleep(2)


def _kubectl(*args: str, stdin: Optional[str] = None, check: bool = True) -> str:
    result = subprocess.run(
        ["kubectl", *args], input=stdin, capture_output=True, text=True
    )
    if check and result.returncode != 0:
        _fail(f"kubectl {' '.join(args)} failed:\n{result.stderr.strip()}")
    return result.stdout


def _fail(message: str):
    sys.exit(f"ERROR: {message}")
