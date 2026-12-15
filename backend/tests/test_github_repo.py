"""GitHub reads and pull requests stay off the base branch."""

import base64
import subprocess

import pytest

from github_repo import (
    GitHubError,
    app_jwt,
    fetch_files,
    is_interesting,
    open_pull_request,
)
from terraform_ci import PipelineError


def test_interesting_paths_skip_dependencies_and_state():
    assert is_interesting("infra/network/main.tf")
    assert is_interesting(".github/workflows/plan.yml")
    assert is_interesting("Jenkinsfile")
    assert is_interesting(".spacelift/config.yml")
    assert not is_interesting("infra/network/.terraform/providers/main.tf")
    assert not is_interesting("node_modules/pkg/main.tf")
    assert not is_interesting("README.md")
    assert not is_interesting("infra/network/terraform.tfstate")


def test_fetch_files_reads_only_relevant_blobs():
    blobs = {
        "sha-tf": base64.b64encode(b'terraform { backend "s3" {} }\n').decode(),
        "sha-skip": base64.b64encode(b"nope").decode(),
    }

    def request(method, path, token, body=None):
        assert token == "pat"
        if path.startswith("/repos/example-org/infra/git/trees/"):
            return {"tree": [
                {"path": "main.tf", "type": "blob", "sha": "sha-tf", "size": 20},
                {"path": "README.md", "type": "blob", "sha": "sha-skip", "size": 4},
                {"path": "mod/.terraform/hidden.tf", "type": "blob", "sha": "sha-skip", "size": 4},
                {"path": "dir", "type": "tree", "sha": "sha-dir"},
            ]}
        sha = path.rsplit("/", 1)[-1]
        return {"encoding": "base64", "content": blobs[sha]}

    found = fetch_files("example-org/infra", "main", "pat", request)
    assert list(found["files"]) == ["main.tf"]
    assert 'backend "s3"' in found["files"]["main.tf"]


def test_pull_request_is_opened_only_on_a_proposal_branch():
    calls = []

    def request(method, path, token, body=None):
        calls.append((method, path, body))
        if method == "GET" and "/git/ref/" in path:
            return {"object": {"sha": "head"}}
        if method == "GET" and "/git/commits/" in path:
            return {"tree": {"sha": "base-tree"}}
        if method == "POST" and path.endswith("/git/blobs"):
            return {"sha": "blob"}
        if method == "POST" and path.endswith("/git/trees"):
            return {"sha": "new-tree"}
        if method == "POST" and path.endswith("/git/commits"):
            return {"sha": "commit"}
        if method == "POST" and path.endswith("/git/refs"):
            return {}
        if method == "PATCH":
            return {}
        if method == "POST" and path.endswith("/pulls"):
            return {"html_url": "https://github.com/example-org/infra/pull/9", "number": 9}
        raise AssertionError((method, path))

    result = open_pull_request(
        "example-org/infra",
        "main",
        {"fleetmarshal/README.md": "hello\n"},
        "Proposal",
        "Body",
        "pat",
        request=request,
    )
    assert result["branch"].startswith("fleetmarshal/")
    assert result["prNumber"] == 9
    methods = [(method, path) for method, path, _body in calls]
    assert not any(method == "PATCH" and path.endswith("/heads/main") for method, path in methods)
    pull = next(body for method, path, body in calls if path.endswith("/pulls"))
    assert pull["base"] == "main"
    assert pull["head"].startswith("fleetmarshal/")
    assert pull["head"] != "main"

    with pytest.raises(PipelineError, match="base branch"):
        open_pull_request(
            "example-org/infra", "main", {"a.txt": "a"}, "t", "b", "pat",
            branch="main", request=request,
        )


def test_existing_proposal_branch_is_a_conflict():
    def request(method, path, token, body=None):
        if method == "GET" and "/git/ref/" in path:
            return {"object": {"sha": "head"}}
        raise GitHubError(422, "exists")

    with pytest.raises(GitHubError) as caught:
        open_pull_request(
            "example-org/infra", "main", {"a.txt": "a"}, "t", "b", "pat", request=request,
        )
    assert caught.value.status == 409


def test_app_jwt_verifies_with_openssl():
    key = subprocess.run(
        ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
        check=True, capture_output=True,
    ).stdout.decode()
    public = subprocess.run(
        ["openssl", "pkey", "-pubout"],
        input=key.encode(), check=True, capture_output=True,
    ).stdout
    token = app_jwt("12345", key, now=1_700_000_000)
    header, payload, signature = token.split(".")
    assert header
    signed = f"{header}.{payload}".encode()
    pad = "=" * (-len(signature) % 4)
    import base64
    import tempfile
    sig = base64.urlsafe_b64decode(signature + pad)
    with tempfile.NamedTemporaryFile() as sig_file, tempfile.NamedTemporaryFile() as pub_file:
        sig_file.write(sig)
        sig_file.flush()
        pub_file.write(public)
        pub_file.flush()
        verified = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", pub_file.name, "-signature", sig_file.name],
            input=signed, capture_output=True,
        )
    assert verified.returncode == 0
