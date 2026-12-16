"""Source URL checks. The opener is fake, so these tests do no network."""

from aws_change_tracker.verify import verify_url

DOCS = "https://docs.aws.amazon.com/securityhub/latest/userguide/s3-controls.html#s3-1"


class _Response:
    def __init__(self, status: int, final_url: str):
        self.status = status
        self._final_url = final_url

    def geturl(self):
        return self._final_url

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _opener_factory(status: int, final_url: str):
    def opener(_request, timeout=20):
        return _Response(status, final_url)

    return opener


def test_verify_accepts_an_allowlisted_item_url():
    assert verify_url(DOCS, allowed_for_item=[DOCS], opener=_opener_factory(200, DOCS))


def test_verify_rejects_a_url_the_item_did_not_cite():
    other = "https://docs.aws.amazon.com/securityhub/latest/userguide/account-controls.html#account-1"
    assert not verify_url(other, allowed_for_item=[DOCS], opener=_opener_factory(200, other))


def test_verify_rejects_non_https_and_other_hosts():
    http_url = "http://docs.aws.amazon.com/securityhub/latest/userguide/s3-controls.html"
    example = "https://example.com/s3"
    assert not verify_url(http_url, allowed_for_item=[http_url], opener=_opener_factory(200, http_url))
    assert not verify_url(example, allowed_for_item=[example], opener=_opener_factory(200, example))


def test_verify_rejects_a_redirect_off_the_allowlist():
    assert not verify_url(
        DOCS,
        allowed_for_item=[DOCS],
        opener=_opener_factory(200, "https://example.com/phish"),
    )


def test_verify_rejects_an_http_error():
    def opener(_request, timeout=20):
        raise OSError("down")

    assert not verify_url(DOCS, allowed_for_item=[DOCS], opener=opener)
