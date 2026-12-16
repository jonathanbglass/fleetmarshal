"""GitHub client and publish behavior, using a fake transport."""

import json
import urllib.parse

import pytest

from aws_change_tracker.github_io import GitHubClient, publish_live
from aws_change_tracker.state import STATE_END, STATE_START, empty_state


class Transport:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, body, headers):
        self.calls.append((method, url, body, headers))
        parsed = urllib.parse.urlparse(url)
        if method == "POST" and parsed.path.endswith("/labels"):
            return 422, {"message": "Validation Failed"}
        if method == "GET" and parsed.path == "/search/issues":
            return 200, {"items": [{"number": 9}, {"number": 7, "title": "older"}]}
        if method == "GET" and parsed.path.endswith("/issues"):
            query = urllib.parse.parse_qs(parsed.query)
            if query.get("labels") == ["aws-change-tracker-state"]:
                state = empty_state()
                state["botocore_ref"] = "1.2.0"
                body_text = f"note\n{STATE_START}\n{json.dumps(state)}\n{STATE_END}\n"
                return 200, [{"number": 4, "title": "AWS change tracker state", "body": body_text}]
            return 200, [{"number": 15, "title": "AWS change digest 2026-12-16", "body": "old"}]
        if method == "PATCH":
            return 200, {"number": 15}
        if method == "POST" and parsed.path.endswith("/issues"):
            return 201, {"number": 16}
        return 500, {"message": "unexpected"}


def test_client_loads_state_searches_issues_and_ignores_existing_labels():
    transport = Transport()
    client = GitHubClient("test-token", "example-org/fleetmarshal", transport=transport)
    client.ensure_labels()
    state, number = client.load_state()
    assert number == 4
    assert state["botocore_ref"] == "1.2.0"
    assert client.search_fingerprint("fmct:securityhub:S3.1", {9}) == "#7"
    assert client.find_open_by_title("AWS change digest 2026-12-16", "enhancement-candidate") == 15
    label_calls = [call for call in transport.calls if call[0] == "POST" and call[1].endswith("/labels")]
    assert len(label_calls) == 3
    assert "Bearer test-token" in label_calls[0][3]["Authorization"]
    search_call = next(call for call in transport.calls if "/search/issues" in call[1])
    query = urllib.parse.parse_qs(urllib.parse.urlparse(search_call[1]).query)["q"][0]
    assert 'repo:example-org/fleetmarshal is:issue "fmct:securityhub:S3.1"' == query


def test_dry_run_publish_does_not_write_and_a_failed_file_does_not_save_state():
    class Store:
        def __init__(self):
            self.events = []

        def upsert_digest(self, title, body):
            self.events.append(("upsert", title))
            return "#16"

        def save_state(self, state, number):
            self.events.append(("save", number))

    result = type("Result", (), {"digest": "hello", "next_state": empty_state()})()
    store = Store()
    assert publish_live(dry_run=True, client=store, state_number=4, title="AWS change digest 2026-12-16", result=result) is None
    assert store.events == []

    class FailingStore(Store):
        def upsert_digest(self, title, body):
            self.events.append("upsert")
            raise RuntimeError("issue create failed")

    failing = FailingStore()
    with pytest.raises(RuntimeError):
        publish_live(dry_run=False, client=failing, state_number=None, title="t", result=result)
    assert failing.events == ["upsert"]


def test_live_publish_files_then_saves():
    class Store:
        def __init__(self):
            self.events = []

        def upsert_digest(self, title, body):
            self.events.append("upsert")
            return "#16"

        def save_state(self, state, number):
            self.events.append(("save", number))
            return 4

    result = type("Result", (), {"digest": "hello", "next_state": empty_state()})()
    store = Store()
    ref = publish_live(dry_run=False, client=store, state_number=4, title="AWS change digest 2026-12-16", result=result)
    assert ref == "#16"
    assert store.events == ["upsert", ("save", 4)]
