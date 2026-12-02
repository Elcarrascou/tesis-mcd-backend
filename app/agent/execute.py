"""Ejecución de órdenes (Fases D → H3 → I).

Lógica PURA (sin red ni Supabase, testeable):
- `intended_order`: orden derivada de una decisión consolidada (Fase D/H3).
- `plan_orders`: dimensiona y acota las órdenes ejecutables del día — compras
  limitadas por la caja del libro, ventas limitadas por lo que realmente hay en
  la cuenta del broker (nunca abre posiciones cortas).
- `fill_to_movement` / `apply_fill`: convierten un fill del broker en una fila de
  `movements` y en la nueva posición (costo promedio ponderado).

El envío real va por `app/agent/broker.py` (Alpaca **paper**, Fase I).
"""

from __future__ import annotations

import math

from app.agent.consolidate import Consolidation

# Acción consolidada → lado de la orden intencionada.
_ACTION_SIDE = {"buy": "buy", "sell": "sell", "hold": None, "rebalance": "reduce"}

# Peso objetivo máximo por activo (a plena confianza). El tamaño escala con la
# confianza de la decisión, así una señal fuerte mueve más capital que una débil.
TARGET_WEIGHT_PCT = 15.0

# Un rebalance (señal débil + riesgo alto) recorta la mitad que una venta franca.
REDUCE_FRACTION = 0.5

# Prefijos de client_order_id: identifican las órdenes del agente en la cuenta
# paper (las manuales del usuario se ignoran) y evitan duplicados el mismo día.
ORDER_PREFIX = "tesis-"
SEED_PREFIX = "tesis-seed-"


def size_order(
    c: Consolidation,
    side: str,
    *,
    price: float | None,
    portfolio_value: float | None,
    current_qty: float = 0.0,
) -> float | None:
    """Cantidad de acciones de la orden (Fase H3). None si falta contexto.

    - buy: lleva la posición hacia el peso objetivo escalado por confianza.
    - sell: recorta la posición actual en proporción a la confianza.
    - reduce: igual que sell pero a la mitad (`REDUCE_FRACTION`).
    Devuelve entero de acciones (>=0); None si no hay precio/valor de portafolio.
    """
    if not price or not portfolio_value or price <= 0:
        return None
    conf = max(0.0, min(1.0, c.confidence / 100.0))
    if side == "buy":
        target_notional = conf * (TARGET_WEIGHT_PCT / 100.0) * portfolio_value
        target_qty = target_notional / price
        return float(max(0, round(target_qty - current_qty)))
    frac = conf * (REDUCE_FRACTION if side == "reduce" else 1.0)
    return float(max(0, min(current_qty, round(current_qty * frac))))


def intended_order(
    c: Consolidation,
    *,
    price: float | None = None,
    portfolio_value: float | None = None,
    current_qty: float = 0.0,
) -> dict | None:
    """Construye la orden intencionada (sin enviarla). None si no hay que operar."""
    side = _ACTION_SIDE.get(c.action)
    if side is None:
        return None
    qty = size_order(
        c, side, price=price, portfolio_value=portfolio_value, current_qty=current_qty
    )
    return {
        "symbol": c.symbol,
        "side": side,
        "quantity": qty,  # None si no se pasó precio/valor de portafolio
        "confidence": round(c.confidence, 2),
        "status": "intended",  # el envío real lo hace el broker (Fase I)
        "broker": None,
    }


def plan_orders(
    consolidations: list[Consolidation],
    *,
    positions: dict[str, dict],
    prices: dict[str, float],
    cash: float,
    broker_qty: dict[str, float] | None = None,
) -> list[dict]:
    """Órdenes ejecutables del día (enteras, > 0), con lado de broker buy/sell.

    - El valor del portafolio = posiciones a precio de mercado + caja del libro.
    - Compras acotadas por la caja disponible (se descuenta orden a orden).
    - Ventas acotadas por `broker_qty` (lo que hay en la cuenta paper) si se pasa:
      nunca se vende en corto.
    """
    equity = sum(
        float(p["quantity"]) * float(prices.get(sym, p.get("avg_price") or 0.0))
        for sym, p in positions.items()
    )
    portfolio_value = equity + cash
    available = cash
    orders: list[dict] = []
    for c in consolidations:
        price = prices.get(c.symbol)
        held = float(positions.get(c.symbol, {}).get("quantity", 0.0))
        o = intended_order(c, price=price, portfolio_value=portfolio_value, current_qty=held)
        if o is None or not o["quantity"]:
            continue
        o["action"] = c.action
        o["side"] = "buy" if o["side"] == "buy" else "sell"
        if o["side"] == "buy":
            o["quantity"] = float(min(o["quantity"], max(0, math.floor(available / price))))
            available -= o["quantity"] * price
        elif broker_qty is not None:
            o["quantity"] = float(min(o["quantity"], math.floor(broker_qty.get(c.symbol, 0.0))))
        if o["quantity"] <= 0:
            continue
        o["price_ref"] = round(float(price), 4)
        orders.append(o)
    return orders


def client_order_id(symbol: str, day: str) -> str:
    """Id idempotente por símbolo y día (Alpaca rechaza duplicados)."""
    return f"{ORDER_PREFIX}{day}-{symbol}"


def is_agent_fill(order: dict) -> bool:
    """Orden del agente (no manual ni bootstrap del seed)."""
    coid = order.get("client_order_id") or ""
    return coid.startswith(ORDER_PREFIX) and not coid.startswith(SEED_PREFIX)


def fill_to_movement(order: dict) -> dict:
    """Orden ejecutada de Alpaca → fila de `movements`."""
    qty = float(order["filled_qty"])
    price = float(order["filled_avg_price"])
    return {
        "symbol": order["symbol"],
        "side": order["side"],
        "quantity": qty,
        "price": round(price, 4),
        "amount": round(qty * price, 2),
        "alpaca_order_id": order["id"],
        "executed_at": order.get("filled_at") or order.get("updated_at"),
    }


def apply_fill(position: dict | None, side: str, qty: float, price: float) -> dict:
    """Nueva posición tras un fill: compra = costo promedio ponderado; venta = reduce qty."""
    q = float(position["quantity"]) if position else 0.0
    avg = float(position["avg_price"]) if position else 0.0
    if side == "buy":
        new_q = q + qty
        new_avg = (q * avg + qty * price) / new_q if new_q else 0.0
    else:
        new_q = max(0.0, q - qty)
        new_avg = avg
    return {"quantity": new_q, "avg_price": round(new_avg, 4)}
