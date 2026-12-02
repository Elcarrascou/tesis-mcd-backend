import httpx

from app.pipeline.healthcheck import (
    FAIL,
    OK,
    SKIP,
    WARN,
    Check,
    _http_error,
    book_vs_broker,
    check_api,
    exit_code,
)


def test_book_vs_broker_cuadra():
    assert book_vs_broker({"AAPL": 40.0, "NVDA": 18.0}, {"NVDA": 18.0, "AAPL": 40.0}) == []


def test_book_vs_broker_descuadre():
    diffs = book_vs_broker({"AAPL": 40.0, "SQM": 35.0}, {"AAPL": 38.0, "TSLA": 1.0})
    assert diffs == ["AAPL libro=40 broker=38", "SQM libro=35 broker=0", "TSLA libro=0 broker=1"]


def test_exit_code():
    ok = [Check("a", OK, ""), Check("b", WARN, "")]
    assert exit_code(ok, strict=True) == 0
    assert exit_code([*ok, Check("c", SKIP, "")], strict=False) == 0
    assert exit_code([*ok, Check("c", SKIP, "")], strict=True) == 1
    assert exit_code([*ok, Check("c", FAIL, "")], strict=False) == 1


def _status_error(status: int, body: dict) -> httpx.HTTPStatusError:
    req = httpx.Request("GET", "https://example.test", headers={"x-api-key": "SECRETO"})
    resp = httpx.Response(status, json=body, request=req)
    return httpx.HTTPStatusError("boom", request=req, response=resp)


def test_http_error_anthropic_sin_filtrar_headers():
    e = _status_error(401, {"type": "error", "error": {"type": "authentication_error"}})
    msg = _http_error(e)
    assert msg == "HTTP 401 authentication_error"
    assert "SECRETO" not in msg


def test_http_error_alpaca():
    assert _http_error(_status_error(403, {"code": 40310000, "message": "forbidden."})) == (
        "HTTP 403 forbidden."
    )


def test_check_api_falla_sin_red(monkeypatch):
    def fake_get(*_a, **_k):
        raise httpx.ConnectError("sin red")

    monkeypatch.setattr(httpx, "get", fake_get)
    assert check_api("https://x.test").status == FAIL
