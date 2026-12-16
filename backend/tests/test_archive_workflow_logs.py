"""The archive script skips cleanly and does not write secrets into the upload."""
import json
import os
import stat
import subprocess
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "infra" / "scripts" / "archive_workflow_logs.sh"
SHA = "a" * 40
TOKEN = "gh-token-test-value"
SENTINEL = "smoke-password-value"


def _write(path, body):
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _fakes(tmp, mode):
    bindir = tmp / "bin"
    bindir.mkdir()
    bodies = tmp / "bodies"
    bodies.mkdir()
    _write(
        bindir / "curl",
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "out = sys.argv[sys.argv.index('--output') + 1]\n"
        "open(out, 'wb').write(b'PK\\x03\\x04')\n",
    )
    _write(
        bindir / "aws",
        textwrap.dedent(
            f"""\
            #!/bin/bash
            printf '%s\\n' "$*" >> "{tmp / "aws-args.txt"}"
            if [ "$1" = "sts" ]; then
              printf '123456789012\\n'
              exit 0
            fi
            if [ "{mode}" = "missing" ]; then
              echo "An error occurred (NoSuchBucket) when calling the PutObject operation: The specified bucket does not exist" >&2
              exit 254
            fi
            prev=""
            for arg in "$@"; do
              if [ "$prev" = "--body" ]; then
                cp "$arg" "{bodies}/"
              fi
              prev="$arg"
            done
            printf '{{}}\\n'
            """
        ),
    )
    _write(
        bindir / "gh",
        textwrap.dedent(
            f"""\
            #!/bin/bash
            printf '%s\\n' "$*" >> "{tmp / "gh-args.txt"}"
            if [[ "$*" == *"/zip" ]]; then
              cat "{tmp / "plan.zip"}"
              exit 0
            fi
            printf '99\\n'
            """
        ),
    )
    return bindir, bodies


def _env(extra=None):
    env = {
        "PATH": "",
        "LOG_ARCHIVE_ENABLED": "true",
        "GITHUB_TOKEN": TOKEN,
        "SMOKE_PASSWORD": SENTINEL,
        "ARCHIVE_REPO": "acme/fleetmarshal",
        "ARCHIVE_WORKFLOW_PATH": ".github/workflows/deploy-backend.yml",
        "ARCHIVE_RUN_ID": "42",
        "ARCHIVE_ATTEMPT": "1",
        "ARCHIVE_SHA": SHA,
        "ARCHIVE_ACTOR": "octocat",
        "ARCHIVE_CONCLUSION": "success",
        "ARCHIVE_CREATED_AT": "2026-12-16T00:00:00Z",
        "ARCHIVE_UPDATED_AT": "2026-12-16T00:05:00Z",
        "ARCHIVE_STARTED_AT": "2026-12-16T00:01:00Z",
        "ARCHIVE_ATTEMPTS": "1",
        "ARCHIVE_RETRY_SECONDS": "0",
        "HOME": "/tmp",
    }
    if extra:
        env.update(extra)
    return env


def _run(tmp, mode, extra=None, plan_file=None):
    bindir, bodies = _fakes(tmp, mode)
    env = _env(extra)
    env["PATH"] = f"{bindir}:/usr/bin:/bin"
    if plan_file is not None:
        env["PLAN_FILE"] = str(plan_file)
    completed = subprocess.run(
        ["bash", str(SCRIPT)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed, bodies


def test_disabled_archive_does_not_call_aws(tmp_path):
    completed, _bodies = _run(tmp_path, "ok", {"LOG_ARCHIVE_ENABLED": "false"})
    assert completed.returncode == 0
    assert "disabled" in completed.stdout
    assert not (tmp_path / "aws-args.txt").exists()
    assert TOKEN not in completed.stdout
    assert TOKEN not in completed.stderr
    assert SENTINEL not in completed.stdout


def test_missing_bucket_warns_and_skips(tmp_path):
    plan = tmp_path / "plan.txt"
    plan.write_text("plan line\n")
    completed, _bodies = _run(tmp_path, "missing", plan_file=plan)
    assert completed.returncode == 0
    assert "does not exist yet" in completed.stdout
    assert TOKEN not in completed.stdout + completed.stderr
    assert SENTINEL not in completed.stdout + completed.stderr
    args = (tmp_path / "aws-args.txt").read_text()
    assert "put-object" in args
    assert "s3:GetObject" not in args


def test_upload_includes_metadata_logs_and_plan_without_secrets(tmp_path):
    plan = tmp_path / "plan.txt"
    plan.write_text("No changes.\n")
    completed, bodies = _run(tmp_path, "ok", plan_file=plan)
    assert completed.returncode == 0, completed.stderr
    assert "Archived run 42" in completed.stdout
    metadata = json.loads((bodies / "metadata.json").read_text())
    assert metadata["sha"] == SHA
    assert metadata["actor"] == "octocat"
    assert metadata["workflow"] == "deploy-backend"
    assert metadata["run_id"] == "42"
    assert metadata["attempt"] == "1"
    assert metadata["conclusion"] == "success"
    assert metadata["created_at"] == "2026-12-16T00:00:00Z"
    assert TOKEN not in json.dumps(metadata)
    assert SENTINEL not in json.dumps(metadata)
    assert (bodies / "logs.zip").read_bytes().startswith(b"PK")
    assert (bodies / "plan.txt").read_text() == "No changes.\n"
    args = (tmp_path / "aws-args.txt").read_text()
    assert "aws:kms" in args
    assert "alias/fleetmarshal-workflow-logs" in args
    assert "acme/fleetmarshal/deploy-backend/42-1/logs.zip" in args
    assert TOKEN not in completed.stdout + completed.stderr + args
    assert SENTINEL not in completed.stdout + completed.stderr + args


def test_plan_artifact_is_included_when_github_has_one(tmp_path):
    import zipfile

    archive_path = tmp_path / "plan.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("plan.txt", "reviewed plan\n")
    completed, bodies = _run(tmp_path, "ok")
    assert completed.returncode == 0, completed.stderr
    assert (bodies / "plan.txt").read_text() == "reviewed plan\n"
    assert "tofu-plan" in (tmp_path / "gh-args.txt").read_text()
