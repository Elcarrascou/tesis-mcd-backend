"""Datos de mercado en vivo para el agente conversacional (OpenClaw / Alfred).

Usa la API de Market Data de Alpaca (mismas keys paper que el broker) con el
feed gratuito **IEX**: precios de un solo mercado, por lo que el cierre puede
diferir unos centavos del oficial consolidado. Suficiente para informar
variaciones diarias; los modelos ML siguen entrenando con Yahoo.

- `AlpacaMarketData.snapshots`: snapshot por símbolo (barra diaria actual y
  anterior), en lotes para cubrir las ~500 acciones del S&P 500.
- `quote_from_snapshot`: precio, cierre anterior y variación % de la sesión.
- `sp500_constituents` / `sp500_summary`: alzas, bajas, amplitud y sectores.

La lista del S&P 500 (`sp500.csv`) es estática (fuente: datasets/s-and-p-500-
companies, GICS); los cambios de composición del índice son pocos al año.
"""

from __future__ import annotations

import csv
import time
from functools import lru_cache
from pathlib import Path

import httpx

from app.agent.broker import BrokerNotConfigured
from app.config import get_settings

DATA_URL = "https://data.alpaca.markets"
TIMEOUT_S = 20.0
# Símbolos por request: la URL queda bajo ~1 KB y el plan gratuito permite
# 200 requests/min, así que el S&P 500 completo son 6 llamadas.
CHUNK = 100
# Caché en memoria: varias preguntas seguidas no repiten la descarga.
CACHE_TTL_S = 60.0

SP500_CSV = Path(__file__).with_name("sp500.csv")


class AlpacaMarketData:
    def __init__(
        self,
        api_key: str,
        secret_key: str,
        *,
        feed: str = "iex",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key or not secret_key:
            raise BrokerNotConfigured("Faltan ALPACA_API_KEY / ALPACA_SECRET_KEY en el entorno")
        self.feed = feed
        self._cache: dict[str, tuple[float, dict]] = {}
        self._http = httpx.Client(
            base_url=DATA_URL,
            timeout=TIMEOUT_S,
            transport=transport,
            headers={
                "APCA-API-KEY-ID": api_key,
                "APCA-API-SECRET-KEY": secret_key,
            },
        )

    @classmethod
    def from_settings(cls) -> AlpacaMarketData:
        s = get_settings()
        return cls(s.alpaca_api_key, s.alpaca_secret_key, feed=s.alpaca_data_feed)

    def snapshots(self, symbols: list[str]) -> dict[str, dict]:
        """Snapshot crudo de Alpaca por símbolo (los desconocidos se omiten)."""
        now = time.monotonic()
        out: dict[str, dict] = {}
        missing: list[str] = []
        for sym in dict.fromkeys(s.upper() for s in symbols):
            hit = self._cache.get(sym)
            if hit and now - hit[0] < CACHE_TTL_S:
                out[sym] = hit[1]
            else:
                missing.append(sym)
        for i in range(0, len(missing), CHUNK):
            chunk = missing[i : i + CHUNK]
            r = self._http.get(
                "/v2/stocks/snapshots",
                params={"symbols": ",".join(chunk), "feed": self.feed},
            )
            r.raise_for_status()
            for sym, snap in (r.json() or {}).items():
                if snap:
                    self._cache[sym] = (now, snap)
                    out[sym] = snap
        return out


@lru_cache
def market_data() -> AlpacaMarketData:
    """Cliente único por proceso (comparte la caché entre requests)."""
    return AlpacaMarketData.from_settings()


def quote_from_snapshot(symbol: str, snap: dict) -> dict | None:
    """Precio y variación de la última sesión desde un snapshot de Alpaca.

    Precio = cierre (o último) de la barra diaria más reciente; base = cierre
    de la barra anterior. Antes de la apertura, la barra "diaria" es la de la
    sesión previa: la variación informada es la de esa sesión.
    """
    day = snap.get("dailyBar") or {}
    prev = snap.get("prevDailyBar") or {}
    price = day.get("c")
    prev_close = prev.get("c")
    if not price or not prev_close:
        return None
    return {
        "symbol": symbol,
        "price": round(float(price), 2),
        "prev_close": round(float(prev_close), 2),
        "change_pct": round((float(price) / float(prev_close) - 1) * 100, 2),
        "high": day.get("h"),
        "low": day.get("l"),
        "volume": day.get("v"),
        "session": (day.get("t") or "")[:10] or None,
    }


def quotes(symbols: list[str], md: AlpacaMarketData | None = None) -> dict[str, dict]:
    """Cotizaciones normalizadas por símbolo (omite los sin datos)."""
    md = md or market_data()
    out: dict[str, dict] = {}
    for sym, snap in md.snapshots(symbols).items():
        q = quote_from_snapshot(sym, snap)
        if q:
            out[sym] = q
    return out


@lru_cache
def sp500_constituents() -> tuple[dict, ...]:
    """[{symbol, name, sector}] del S&P 500 (CSV estático del repo)."""
    with SP500_CSV.open(encoding="utf-8") as f:
        return tuple(csv.DictReader(f))


def sp500_summary(
    quotes_by_symbol: dict[str, dict],
    constituents: tuple[dict, ...] | list[dict],
    *,
    top: int = 10,
    sector: str | None = None,
) -> dict:
    """Alzas/bajas, amplitud y variación promedio por sector (función pura).

    `sector` filtra (subcadena, sin distinguir mayúsculas) antes de rankear.
    """
    rows = []
    for c in constituents:
        q = quotes_by_symbol.get(c["symbol"])
        if not q:
            continue
        if sector and sector.lower() not in c["sector"].lower():
            continue
        rows.append({**q, "name": c["name"], "sector": c["sector"]})

    ranked = sorted(rows, key=lambda r: r["change_pct"], reverse=True)
    slim = [
        {k: r[k] for k in ("symbol", "name", "sector", "price", "change_pct")} for r in ranked
    ]

    by_sector: dict[str, list[float]] = {}
    for r in rows:
        by_sector.setdefault(r["sector"], []).append(r["change_pct"])
    sectors = sorted(
        (
            {"sector": s, "avg_change_pct": round(sum(v) / len(v), 2), "count": len(v)}
            for s, v in by_sector.items()
        ),
        key=lambda x: x["avg_change_pct"],
        reverse=True,
    )

    sessions = sorted({r["session"] for r in rows if r.get("session")})
    return {
        "session": sessions[-1] if sessions else None,
        "covered": len(rows),
        "advancers": sum(1 for r in rows if r["change_pct"] > 0),
        "decliners": sum(1 for r in rows if r["change_pct"] < 0),
        "unchanged": sum(1 for r in rows if r["change_pct"] == 0),
        "top_gainers": slim[:top],
        "top_losers": list(reversed(slim[-top:])) if slim else [],
        "sectors": sectors,
    }
