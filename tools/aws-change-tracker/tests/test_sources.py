"""Guards on the network and git helpers."""

from pathlib import Path

import pytest

from aws_change_tracker.sources import clone_botocore_data, http_get


def test_http_get_refuses_a_non_https_url():
    with pytest.raises(ValueError, match="https"):
        http_get("http://example.com/feed")


def test_clone_refuses_a_tag_that_is_not_a_name(tmp_path: Path):
    with pytest.raises(RuntimeError, match="tag"):
        clone_botocore_data("--upload-pack=x", tmp_path)
