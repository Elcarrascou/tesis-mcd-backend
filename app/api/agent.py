"""API de solo lectura para el agente conversacional (OpenClaw / Alfred).

El bot de Telegram consulta estos endpoints con `web_fetch` (GET sin headers
custom), por eso el token se acepta también como query `?key=`. Alternativas:
header `X-Agent-Token` o `Authorization: Bearer`. Sin `AGENT_API_TOKEN`
configurado los endpoints responden 503 (deshabilitados).

Ningún endpoint escribe ni envía órdenes: el bot solo informa.

- GET /agent/portfolio            cartera valuada en vivo (libro de la tesis)
- GET /agent/movements            últimos movimientos + fills sin conciliar + órdenes abiertas
- GET /agent/decisions            última decisión IA por símbolo (o historial de uno)
- GET /agent/report               reporte diario (JSON o `formato=texto`)
- GET /agent/market/quotes        precio y variación de símbolos puntuales
- GET /agent/market/sp500         alzas/bajas, amplitud y sectores del S&P 500
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import lru_cache

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import PlainTextResponse

from app.agent import briefing
from app.agent.broker import AlpacaPaperBroker, BrokerNotConfigured
from app.config import get_settings
from app.data import market
from app.db import supabase_client as db
from app.pipeline.alpaca_sync import _since
from app.pipeline.snapshot import BENCHMARK_SYMBOL, INCEPTION_DATE, benchmark_return


def require_token(
    key: str | None = Query(None, description="Token del agente (alternativa a headers)"),
    x_agent_token: str | None = Header(None),
    authorization: str | None = Header(None),
) -> None:
    expected = get_settings().agent_api_token
    if not expected:
        raise HTTPException(503, "API del agente deshabilitada (falta AGENT_API_TOKEN)")
    bearer = None
    if authorization and authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()
    supplied = x_agent_token or bearer or key or ""
    if not secrets.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(401, "Token inválido")


router = APIRouter(prefix="/agent", tags=["agent"], dependencies=[Depends(require_token)])


@lru_cache
def broker() -> AlpacaPaperBroker:
    return AlpacaPaperBroker.from_settings()


@contextmanager
def upstream() -> Iterator[None]:
    """Traduce fallas de Alpaca a 503/502 (sin filtrar detalles de la request)."""
    try:
        yield
    except BrokerNotConfigured as e:
        raise HTTPException(503, str(e)) from e
    except httpx.HTTPStatusError as e:
        raise HTTPException(502, f"Alpaca respondió {e.response.status_code}") from e
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Error de red con Alpaca: {type(e).__name__}") from e


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _benchmark() -> float | None:
    """Retorno del SPY desde el inicio (Yahoo). Opcional: si falla, None."""
    try:
        return round(benchmark_return(BENCHMARK_SYMBOL, INCEPTION_DATE), 2)
    except Exception:  # noqa: BLE001
        return None


def _slim_order(o: dict) -> dict:
    return {
        k: o.get(k)
        for k in ("symbol", "side", "qty", "type", "status", "submitted_at", "client_order_id")
    }


def _portfolio() -> tuple[dict, list[dict], dict[str, dict]]:
    """(vista de cartera, fills del broker, cotizaciones) — base de varios endpoints."""
    movements = db.get_movements()
    with upstream():
        fills = broker().filled_orders(after=_since(movements))
        book = briefing.live_book(db.get_portfolio(), movements, fills)
        syms = [p["symbol"] for p in book["positions"]]
        quotes = market.quotes([*syms, BENCHMARK_SYMBOL])
    session = briefing.latest_session(quotes)
    view = briefing.portfolio_view(
        book["positions"],
        quotes,
        cash=book["cash"],
        initial_capital=book["initial_capital"],
        session_fills=briefing.session_fills(fills, session),
    )
    view["inception_date"] = INCEPTION_DATE
    view["unsynced_fills"] = book["unsynced_fills"]
    return view, fills, quotes


@router.get("/portfolio")
def portfolio() -> dict:
    """Cartera de la tesis valuada con precios en vivo (feed IEX)."""
    view, _, quotes = _portfolio()
    view["benchmark_symbol"] = BENCHMARK_SYMBOL
    view["benchmark_since_inception_pct"] = _benchmark()
    view["benchmark_today"] = quotes.get(BENCHMARK_SYMBOL)
    view["as_of"] = _now()
    return view


@router.get("/movements")
def movements(limit: int = Query(20, ge=1, le=200)) -> dict:
    """Últimos movimientos del libro (más recientes primero) + lo aún no conciliado."""
    moves = db.get_movements()
    with upstream():
        fills = broker().filled_orders(after=_since(moves))
        open_orders = broker().open_orders()
    book = briefing.live_book([], moves, fills)
    recent = [
        {**m, "origen": "agente" if m.get("alpaca_order_id") else "seed"}
        for m in reversed(moves)
    ][:limit]
    return {
        "movements": recent,
        "unsynced_fills": book["unsynced_fills"],
        "open_orders": [_slim_order(o) for o in open_orders],
        "note": (
            "unsynced_fills = ejecutadas en Alpaca y aún no registradas en el libro "
            "(el cron las concilia al día siguiente). open_orders = enviadas, sin ejecutar."
        ),
        "as_of": _now(),
    }


@router.get("/decisions")
def decisions(
    symbol: str | None = Query(None, description="Ticker; sin él, última decisión por símbolo"),
    limit: int = Query(10, ge=1, le=60),
) -> dict:
    """Decisiones del agente IA (y predicciones ML recientes si se pide un símbolo)."""
    if not symbol:
        return {"latest": briefing.latest_decisions(db.get_recent_decisions(60))}
    sym = symbol.upper().strip()
    return {
        "symbol": sym,
        "decisions": db.get_recent_decisions(limit, symbol=sym),
        "predictions": db.get_recent_predictions(sym),
    }


@router.get("/report", response_model=None)
def report(
    formato: str = Query("json", pattern="^(json|texto)$"),
    movers: int = Query(5, ge=1, le=10),
) -> dict | PlainTextResponse:
    """Reporte diario: cartera, decisiones, ejecuciones y resumen del S&P 500."""
    view, fills, quotes = _portfolio()
    session = view["session"]
    with upstream():
        open_orders = broker().open_orders()
        constituents = market.sp500_constituents()
        sp_quotes = market.quotes([c["symbol"] for c in constituents])
    sp = market.sp500_summary(sp_quotes, constituents, top=movers)
    latest = briefing.latest_decisions(db.get_recent_decisions(60))
    today_fills = briefing.session_fills(fills, session)
    bench = _benchmark()
    text = briefing.report_text(
        view,
        inception=INCEPTION_DATE,
        benchmark_pct=bench,
        spy=quotes.get(BENCHMARK_SYMBOL),
        decisions=latest,
        fills=today_fills,
        open_orders=open_orders,
        market=sp,
        movers=movers,
    )
    if formato == "texto":
        return PlainTextResponse(text)
    return {
        "texto": text,
        "session": session,
        "portfolio": view,
        "benchmark_since_inception_pct": bench,
        "decisions": latest,
        "session_fills": today_fills,
        "open_orders": [_slim_order(o) for o in open_orders],
        "sp500": {k: v for k, v in sp.items() if k != "sectors"},
        "as_of": _now(),
    }


@router.get("/market/quotes")
def market_quotes(
    symbols: str = Query(..., description="Tickers separados por coma (máx. 50)"),
) -> dict:
    """Precio y variación de la última sesión para tickers puntuales."""
    syms = list(dict.fromkeys(s.strip().upper() for s in symbols.split(",") if s.strip()))
    if not syms or len(syms) > 50:
        raise HTTPException(422, "Entre 1 y 50 tickers separados por coma")
    with upstream():
        q = market.quotes(syms)
    names = {c["symbol"]: c for c in market.sp500_constituents()}
    # Un ticker deslistado devuelve su última barra (p.ej. de hace años): se marca.
    latest = briefing.latest_session(q)
    out = []
    for s in syms:
        if s in q:
            c = names.get(s)
            out.append(
                {
                    **q[s],
                    "name": c["name"] if c else None,
                    "sector": c["sector"] if c else None,
                    "stale": q[s].get("session") != latest,
                }
            )
    return {
        "quotes": out,
        "missing": [s for s in syms if s not in q],
        "note": "stale=true: la última barra no es de la sesión actual (ticker inactivo o "
        "sin operaciones en IEX); no informar como precio vigente.",
        "feed": get_settings().alpaca_data_feed,
        "as_of": _now(),
    }


@router.get("/market/sp500")
def market_sp500(
    top: int = Query(10, ge=1, le=50),
    sector: str | None = Query(None, description="Filtra por sector GICS (en inglés)"),
) -> dict:
    """Mayores alzas/bajas, amplitud y variación por sector del S&P 500."""
    constituents = market.sp500_constituents()
    with upstream():
        q = market.quotes([c["symbol"] for c in constituents])
    out = market.sp500_summary(q, constituents, top=top, sector=sector)
    out["feed"] = get_settings().alpaca_data_feed
    out["as_of"] = _now()
    return out
