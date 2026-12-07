from datetime import UTC, datetime

import httpx2
import pytest

from comprobar_http import check_url

URL = "https://example.test/"


@pytest.mark.parametrize(
    ("status_code", "error"),
    [(200, None), (204, None), (503, "http_status")],
)
def test_classifies_the_final_http_status(status_code, error):
    transport = httpx2.MockTransport(lambda request: httpx2.Response(status_code))

    result = check_url(URL, transport=transport)

    assert result.status_code == status_code
    assert result.error == error
    assert result.duration_ms >= 0
    assert datetime.fromisoformat(result.checked_at_utc).tzinfo == UTC


@pytest.mark.parametrize(
    ("exception", "error"),
    [(httpx2.ReadTimeout, "timeout"), (httpx2.ConnectError, "connection_error")],
)
def test_classifies_failures_without_http_response(exception, error):
    def fail(request):
        assert request.extensions["timeout"]["read"] == 2.0
        raise exception("Fallo simulado", request=request)

    result = check_url(URL, timeout_seconds=2.0, transport=httpx2.MockTransport(fail))

    assert result.status_code is None
    assert result.error == error


def test_follows_a_redirect_and_reports_the_final_status():
    def redirect(request):
        if request.url.path == "/":
            return httpx2.Response(302, headers={"Location": "/ready"})
        return httpx2.Response(204)

    result = check_url(URL, transport=httpx2.MockTransport(redirect))

    assert result.status_code == 204
    assert result.error is None


def test_stops_a_redirect_loop():
    def redirect(request):
        return httpx2.Response(302, headers={"Location": "/"})

    result = check_url(URL, transport=httpx2.MockTransport(redirect))

    assert result.status_code is None
    assert result.error == "too_many_redirects"


@pytest.mark.parametrize("url", ["example.test", "ftp://example.test/", "https://"])
def test_requires_an_absolute_http_url(url):
    def unexpected_request(request):
        pytest.fail("Una URL inválida no debe generar una petición")

    result = check_url(url, transport=httpx2.MockTransport(unexpected_request))

    assert result.status_code is None
    assert result.error == "invalid_url"


@pytest.mark.parametrize("timeout", [0.0, -1.0, float("inf"), float("nan")])
def test_requires_a_positive_finite_timeout(timeout):
    with pytest.raises(ValueError, match="mayor que cero"):
        check_url(URL, timeout_seconds=timeout)
