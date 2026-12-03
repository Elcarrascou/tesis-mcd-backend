"""Tests de la API del agente conversacional (OpenClaw / Alfred): datos de
mercado (Alpaca mockeado), vistas/reporte puros y auth de /agent/*.
Sin red ni Supabase."""

from __future__ import annotations

import logging
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent import briefing
from app.agent.report_pdf import report_pdf
from app.api import agent as agent_api
from app.data import market
from app.main import RedactQueryToken, app

TOKEN = "t0k3n-de-prueba"
client = TestClient(app)


def _snap(price, prev, day="2026-12-03"):
    return {
        "dailyBar": {"c": price, "h": price, "l": prev, "v": 1000, "t": f"{day}T05:00:00Z"},
        "prevDailyBar": {"c": prev, "t": "2026-12-02T05:00:00Z"},
    }


def _order(oid, sym, side, qty, price, filled_at="2026-12-03T14:31:00Z", coid=None):
    return {
        "id": oid,
        "symbol": sym,
        "side": side,
        "filled_qty": str(qty),
        "filled_avg_price": str(price),
        "filled_at": filled_at,
        "client_order_id": coid or f"tesis-2026-12-03-{sym}",
    }


# ── Market data ────────────────────────────────────────────────────────────


def test_snapshots_chunks_and_cache():
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        syms = req.url.params["symbols"].split(",")
        calls.append(len(syms))
        assert req.url.params["feed"] == "iex"
        return httpx.Response(200, json={s: _snap(10, 9) for s in syms if s != "ZZZZ"})

    md = market.AlpacaMarketData("k", "s", transport=httpx.MockTransport(handler))
    syms = [f"S{i}" for i in range(150)] + ["ZZZZ", "s0"]
    out = md.snapshots(syms)
    assert calls == [100, 51]  # duplicados normalizados, en lotes de 100
    assert len(out) == 150 and "ZZZZ" not in out
    md.snapshots(["S1", "S2"])
    assert calls == [100, 51]  # caché: sin nuevas requests


def test_market_data_requires_keys():
    from app.agent.broker import BrokerNotConfigured

    with pytest.raises(BrokerNotConfigured):
        market.AlpacaMarketData("", "")


def test_quote_from_snapshot():
    q = market.quote_from_snapshot("AAA", _snap(110, 100))
    assert q["change_pct"] == 10.0 and q["session"] == "2026-12-03"
    assert market.quote_from_snapshot("AAA", {"dailyBar": {"c": 1}}) is None


def test_sp500_constituents():
    rows = market.sp500_constituents()
    assert 495 <= len(rows) <= 510
    assert {"symbol", "name", "sector"} <= set(rows[0])
    assert len({r["sector"] for r in rows}) == 11


def test_sp500_summary():
    cons = [
        {"symbol": "A", "name": "Alfa", "sector": "Information Technology"},
        {"symbol": "B", "name": "Beta", "sector": "Energy"},
        {"symbol": "C", "name": "Gama", "sector": "Energy"},
        {"symbol": "D", "name": "Delta", "sector": "Utilities"},
    ]
    q = {
        "A": {"symbol": "A", "price": 1, "change_pct": 3.0, "session": "2026-12-03"},
        "B": {"symbol": "B", "price": 1, "change_pct": -2.0, "session": "2026-12-03"},
        "C": {"symbol": "C", "price": 1, "change_pct": 0.0, "session": "2026-12-03"},
    }
    s = market.sp500_summary(q, cons, top=1)
    assert (s["covered"], s["advancers"], s["decliners"], s["unchanged"]) == (3, 1, 1, 1)
    assert s["top_gainers"][0]["symbol"] == "A"
    assert s["top_losers"][0]["symbol"] == "B"
    assert s["sectors"][0]["sector"] == "Information Technology"
    energy = market.sp500_summary(q, cons, top=5, sector="energy")
    assert energy["covered"] == 2 and energy["top_losers"][0]["symbol"] == "B"


# ── Briefing (puro) ────────────────────────────────────────────────────────


def test_format_helpers():
    assert briefing.money(12345.6) == "US$ 12.345,60"
    assert briefing.signed_money(-5) == "-US$ 5,00"
    assert briefing.pct(1.234) == "+1,23%" and briefing.pct(None) == "s/d"
    assert briefing.date_es("2026-12-03") == "jue 03-12-2026"


def test_live_book_adds_unsynced_agent_fills():
    portfolio = [{"symbol": "AAA", "quantity": 10, "avg_price": 100}]
    movements = [
        {"symbol": "AAA", "side": "buy", "quantity": 10, "price": 100, "amount": 1000,
         "alpaca_order_id": None},
    ]
    fills = [
        _order("o1", "AAA", "buy", 10, 120),
        _order("o2", "BBB", "buy", 5, 50, coid="manual-1"),  # no es del agente
    ]
    book = briefing.live_book(portfolio, movements, fills)
    pos = {p["symbol"]: p for p in book["positions"]}
    assert pos["AAA"]["quantity"] == 20 and pos["AAA"]["avg_price"] == 110
    assert "BBB" not in pos
    assert book["initial_capital"] == 6000 and book["cash"] == 3800
    assert [f["alpaca_order_id"] for f in book["unsynced_fills"]] == ["o1"]


def test_portfolio_view_day_pnl_with_session_buy():
    positions = [{"symbol": "AAA", "quantity": 20, "avg_price": 110}]
    quotes = {"AAA": {"price": 130, "prev_close": 100, "change_pct": 30.0,
                      "session": "2026-12-03"}}
    fills = [briefing.fill_to_movement(_order("o1", "AAA", "buy", 10, 120))]
    v = briefing.portfolio_view(
        positions, quotes, cash=3800, initial_capital=6000, session_fills=fills
    )
    # Antes: 10×100 + 5000 = 6000. Ahora: 20×130 + 3800 = 6400.
    assert v["total_value"] == 6400 and v["day_pnl"] == 400
    assert v["day_pct"] == pytest.approx(6.67)
    assert v["cumulative_pct"] == pytest.approx(6.67)
    assert v["positions"][0]["unrealized_pnl"] == 400
    assert v["session"] == "2026-12-03"


def test_portfolio_view_closed_position_and_stale_quote():
    positions = [{"symbol": "CCC", "quantity": 1, "avg_price": 50}]  # sin cotización
    quotes = {"AAA": {"price": 90, "prev_close": 100, "change_pct": -10.0, "session": "x"}}
    fills = [briefing.fill_to_movement(_order("o1", "AAA", "sell", 10, 95))]
    v = briefing.portfolio_view(positions, quotes, cash=5950, initial_capital=None,
                                session_fills=fills)
    # Antes: 10×100 + 1×50 + 5000 = 6050. Ahora: 1×50 + 5950 = 6000.
    assert v["day_pnl"] == -50 and v["positions"][0]["stale"] is True
    assert v["cumulative_pct"] is None


def test_latest_decisions_only_latest_run():
    ds = [
        {"symbol": "B", "action": "buy", "created_at": "2026-12-03T12:00:00Z"},
        {"symbol": "A", "action": "hold", "created_at": "2026-12-03T11:59:00Z"},
        {"symbol": "B", "action": "sell", "created_at": "2026-12-03T10:00:00Z"},
        {"symbol": "C", "action": "sell", "created_at": "2026-12-02T12:00:00Z"},
    ]
    out = briefing.latest_decisions(ds)
    assert [(d["symbol"], d["action"]) for d in out] == [("A", "hold"), ("B", "buy")]


def test_report_text():
    view = briefing.portfolio_view(
        [{"symbol": "AAA", "quantity": 10, "avg_price": 100}],
        {"AAA": {"price": 110, "prev_close": 100, "change_pct": 10.0, "session": "2026-12-03"}},
        cash=5000,
        initial_capital=6000,
    )
    market_summary = {
        "advancers": 300, "decliners": 200,
        "top_gainers": [{"symbol": "X", "change_pct": 5.0}],
        "top_losers": [{"symbol": "Y", "change_pct": -4.0}],
    }
    txt = briefing.report_text(
        view,
        inception="2026-12-02",
        benchmark_pct=1.5,
        spy={"change_pct": 0.8},
        decisions=[{"symbol": "AAA", "action": "buy", "confidence": 72.4,
                    "created_at": "2026-12-03T12:00:00Z"}],
        fills=[{"symbol": "AAA", "side": "buy", "quantity": 2, "price": 105.5}],
        open_orders=[],
        market=market_summary,
    )
    assert "jue 03-12-2026" in txt
    assert "US$ 6.100,00" in txt and "+US$ 100,00" in txt
    assert "AAA COMPRAR 72%" in txt and "COMPRA 2 AAA @ US$ 105,50" in txt
    assert "SPY +0,80%" in txt and "▲ 300 suben" in txt and "X +5,0%" in txt


def test_report_pdf_renders_full_and_empty():
    view = briefing.portfolio_view(
        [{"symbol": "AAA", "quantity": 10, "avg_price": 100}],
        {"AAA": {"price": 110, "prev_close": 100, "change_pct": 10.0, "session": "2026-12-03"}},
        cash=5000,
        initial_capital=6000,
    )
    market_summary = {
        "covered": 2, "advancers": 1, "decliners": 1, "unchanged": 0,
        "top_gainers": [{"symbol": "X", "name": "Equis Corp", "change_pct": 5.0}],
        "top_losers": [{"symbol": "Y", "name": "Ye Inc", "change_pct": -4.0}],
        "sectors": [{"sector": "Energy", "avg_change_pct": 1.2, "count": 1},
                    {"sector": "Utilities", "avg_change_pct": -0.7, "count": 1}],
    }
    pdf = report_pdf(
        view,
        inception="2026-12-02",
        benchmark_pct=1.5,
        spy={"change_pct": 0.8},
        # Fundamento con emoji y caracteres fuera de cp1252: no debe romper.
        decisions=[{"symbol": "AAA", "action": "buy", "confidence": 72.4,
                    "rationale": "Momentum ▲ fuerte 🚀 " * 40,
                    "created_at": "2026-12-03T12:00:00Z"}],
        fills=[{"symbol": "AAA", "side": "buy", "quantity": 2, "price": 105.5,
                "amount": 211.0, "executed_at": "2026-12-03T14:31:00Z"}],
        open_orders=[{"side": "sell", "qty": "1", "symbol": "AAA"}],
        market=market_summary,
        performance=[
            {"snapshot_date": "2026-12-02", "cumulative_return_pct": 0.0,
             "benchmark_return_pct": 0.0},
            {"snapshot_date": "2026-12-03", "cumulative_return_pct": 1.67,
             "benchmark_return_pct": None},
        ],
        as_of="03-12-2026 18:30",
    )
    assert pdf.startswith(b"%PDF") and len(pdf) > 2000

    empty = briefing.portfolio_view([], {}, cash=1000, initial_capital=1000)
    pdf = report_pdf(
        empty, inception="2026-12-02", benchmark_pct=None, spy=None, decisions=[],
        fills=[], open_orders=[], market=None,
    )
    assert pdf.startswith(b"%PDF")


# ── Endpoints /agent/* ─────────────────────────────────────────────────────


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setattr(
        agent_api, "get_settings",
        lambda: SimpleNamespace(agent_api_token=TOKEN, alpaca_data_feed="iex"),
    )


def test_agent_disabled_without_token(monkeypatch):
    monkeypatch.setattr(agent_api, "get_settings", lambda: SimpleNamespace(agent_api_token=""))
    assert client.get("/agent/portfolio", params={"key": "x"}).status_code == 503


def test_agent_rejects_bad_token(token):
    assert client.get("/agent/market/quotes?symbols=AAA").status_code == 401
    assert client.get("/agent/market/quotes?symbols=AAA&key=malo").status_code == 401


def test_agent_quotes_accepts_query_header_and_bearer(token, monkeypatch):
    monkeypatch.setattr(
        market, "quotes",
        lambda syms, md=None: {"AAPL": {"symbol": "AAPL", "price": 1.0, "change_pct": 2.0}},
    )
    for kwargs in (
        {"params": {"symbols": "aapl, zzzz", "key": TOKEN}},
        {"params": {"symbols": "aapl,zzzz"}, "headers": {"X-Agent-Token": TOKEN}},
        {"params": {"symbols": "aapl,zzzz"}, "headers": {"Authorization": f"Bearer {TOKEN}"}},
    ):
        r = client.get("/agent/market/quotes", **kwargs)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["quotes"][0]["name"] == "Apple Inc."
        assert body["missing"] == ["ZZZZ"] and body["quotes"][0]["stale"] is False


def test_agent_report_text(token, monkeypatch):
    view = briefing.portfolio_view(
        [{"symbol": "AAA", "quantity": 1, "avg_price": 1}],
        {"AAA": {"price": 2, "prev_close": 1, "change_pct": 100.0, "session": "2026-12-03"}},
        cash=10, initial_capital=11,
    )
    monkeypatch.setattr(agent_api, "_portfolio", lambda: (view, [], {}))
    monkeypatch.setattr(agent_api, "broker", lambda: SimpleNamespace(open_orders=lambda: []))
    monkeypatch.setattr(market, "quotes", lambda syms, md=None: {})
    monkeypatch.setattr(agent_api.db, "get_recent_decisions", lambda n, symbol=None: [])
    monkeypatch.setattr(agent_api, "_benchmark", lambda: 0.5)
    r = client.get("/agent/report", params={"formato": "texto", "key": TOKEN})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert "Reporte diario" in r.text and "Cartera: US$ 12,00" in r.text
    assert client.get("/agent/report", params={"key": TOKEN}).json()["session"] == "2026-12-03"


@pytest.fixture
def report_mocks(monkeypatch):
    view = briefing.portfolio_view(
        [{"symbol": "AAA", "quantity": 1, "avg_price": 1}],
        {"AAA": {"price": 2, "prev_close": 1, "change_pct": 100.0, "session": "2026-12-03"}},
        cash=10, initial_capital=11,
    )
    monkeypatch.setattr(agent_api, "_portfolio", lambda: (dict(view), [], {}))
    monkeypatch.setattr(agent_api, "broker", lambda: SimpleNamespace(open_orders=lambda: []))
    monkeypatch.setattr(market, "quotes", lambda syms, md=None: {})
    monkeypatch.setattr(agent_api.db, "get_recent_decisions", lambda n, symbol=None: [])
    monkeypatch.setattr(
        agent_api.db, "get_performance_tail",
        lambda n=10: [{"snapshot_date": "2026-12-02", "cumulative_return_pct": 0.0,
                       "benchmark_return_pct": 0.0}],
    )
    monkeypatch.setattr(agent_api, "_benchmark", lambda: 0.5)


def test_agent_report_pdf(token, report_mocks):
    r = client.get("/agent/report.pdf", params={"key": TOKEN})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert 'filename="reporte-2026-12-03.pdf"' in r.headers["content-disposition"]
    assert r.content.startswith(b"%PDF")
    assert client.get("/agent/report.pdf").status_code == 401


def test_agent_pdf_signed_link(token, report_mocks):
    r = client.get(
        "/agent/report/pdf-link",
        params={"key": TOKEN, "ttl": 600},
        headers={"x-forwarded-proto": "https", "host": "api.example.test"},
    )
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert url.startswith("https://api.example.test/files/reporte-") and TOKEN not in url
    parts = urlsplit(url)
    pdf = client.get(f"{parts.path}?{parts.query}")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["content-type"] == "application/pdf"

    # Firma alterada, enlace vencido, nombre inválido, vigencia excesiva.
    bad = parts.query[:-4] + "0000"
    assert client.get(f"{parts.path}?{bad}").status_code == 403
    name = "reporte-2026-12-03.pdf"
    past = int(time.time()) - 5
    q = f"exp={past}&sig={agent_api._sign(name, past)}"
    assert client.get(f"/files/{name}?{q}").status_code == 410
    far = int(time.time()) + 10 * 24 * 3600
    q = f"exp={far}&sig={agent_api._sign(name, far)}"
    assert client.get(f"/files/{name}?{q}").status_code == 403
    q = f"exp={far}&sig={agent_api._sign('x.pdf', far)}"
    assert client.get(f"/files/x.pdf?{q}").status_code == 404


def test_signed_link_disabled_without_token(monkeypatch):
    monkeypatch.setattr(agent_api, "get_settings", lambda: SimpleNamespace(agent_api_token=""))
    r = client.get(f"/files/reporte-2026-12-03.pdf?exp={int(time.time()) + 60}&sig={'0' * 64}")
    assert r.status_code == 503


def test_agent_maps_broker_errors(token, monkeypatch):
    def boom(syms, md=None):
        raise httpx.ConnectError("sin red")

    monkeypatch.setattr(market, "quotes", boom)
    r = client.get("/agent/market/sp500", params={"key": TOKEN})
    assert r.status_code == 502 and "ConnectError" in r.json()["detail"]


def test_access_log_redacts_token():
    rec = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s"',
        ("1.2.3.4", "GET", f"/agent/report?formato=texto&key={TOKEN}"), None,
    )
    RedactQueryToken().filter(rec)
    assert TOKEN not in rec.getMessage() and "key=***" in rec.getMessage()
