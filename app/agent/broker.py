"""Broker Alpaca — SOLO paper trading (Fase I).

Cliente REST mínimo sobre httpx (misma dependencia que el router LLM; sin
`alpaca-py`). La URL base está fija al entorno **paper**
(`paper-api.alpaca.markets`): el dinero real queda fuera de alcance de la tesis
y `alpaca_paper=False` se rechaza explícitamente.

Sin `ALPACA_API_KEY` / `ALPACA_SECRET_KEY` el constructor lanza
`BrokerNotConfigured`, que los pipelines tratan como "ejecución inerte".
"""

from __future__ import annotations

import httpx

from app.config import get_settings

PAPER_URL = "https://paper-api.alpaca.markets"
TIMEOUT_S = 15.0


class BrokerNotConfigured(RuntimeError):
    """Faltan las keys de Alpaca paper: la ejecución queda inerte."""


class AlpacaPaperBroker:
    def __init__(
        self,
        api_key: str,
        secret_key: str,
        *,
        paper: bool = True,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not paper:
            raise RuntimeError(
                "Solo paper trading: la ejecución live (dinero real) está fuera de alcance"
            )
        if not api_key or not secret_key:
            raise BrokerNotConfigured("Faltan ALPACA_API_KEY / ALPACA_SECRET_KEY en el entorno")
        self._http = httpx.Client(
            base_url=PAPER_URL,
            timeout=TIMEOUT_S,
            transport=transport,
            headers={
                "APCA-API-KEY-ID": api_key,
                "APCA-API-SECRET-KEY": secret_key,
            },
        )

    @classmethod
    def from_settings(cls) -> AlpacaPaperBroker:
        s = get_settings()
        return cls(s.alpaca_api_key, s.alpaca_secret_key, paper=s.alpaca_paper)

    def _get(self, path: str, **params) -> object:
        r = self._http.get(path, params=params or None)
        r.raise_for_status()
        return r.json()

    def account(self) -> dict:
        return self._get("/v2/account")

    def positions(self) -> dict[str, float]:
        """Cantidad por símbolo en la cuenta paper (long > 0)."""
        return {p["symbol"]: float(p["qty"]) for p in self._get("/v2/positions")}

    def clock(self) -> dict:
        """Estado del mercado (is_open, next_open, next_close)."""
        return self._get("/v2/clock")

    def open_orders(self) -> list[dict]:
        return list(self._get("/v2/orders", status="open", limit=500))

    def submit_market(self, symbol: str, side: str, qty: float, client_order_id: str) -> dict:
        """Orden de mercado `day`. Fuera de horario queda en cola hasta la apertura."""
        if side not in ("buy", "sell"):
            raise ValueError(f"side inválido: {side}")
        r = self._http.post(
            "/v2/orders",
            json={
                "symbol": symbol,
                "qty": str(int(qty)),
                "side": side,
                "type": "market",
                "time_in_force": "day",
                "client_order_id": client_order_id,
            },
        )
        r.raise_for_status()
        return r.json()

    def filled_orders(self, after: str | None = None) -> list[dict]:
        """Órdenes cerradas con ejecución (>0 acciones), en orden cronológico.

        Incluye fills parciales de órdenes luego canceladas/expiradas: lo que se
        ejecutó se registra con `filled_qty` y `filled_avg_price`.
        """
        params = {"status": "closed", "limit": 500, "direction": "asc"}
        if after:
            params["after"] = after
        orders = self._get("/v2/orders", **params)
        return [o for o in orders if float(o.get("filled_qty") or 0) > 0]
