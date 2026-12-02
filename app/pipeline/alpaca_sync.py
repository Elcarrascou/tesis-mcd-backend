"""Conciliación broker → libro (Fase I, Alpaca paper).

Lee las órdenes EJECUTADAS en la cuenta paper (solo las del agente, prefijo
`tesis-`) y, por cada fill aún no registrado (dedupe por `alpaca_order_id`):
- inserta la fila en `movements`,
- actualiza la posición en `portfolio` (costo promedio ponderado / reduce qty).

Es idempotente: se puede correr cuantas veces se quiera. Las órdenes de mercado
enviadas fuera de horario se ejecutan en la apertura, así que el cron de
snapshot del día siguiente las registra con su `filled_at` real.

`--bootstrap` (una vez): compra en la cuenta paper las cantidades del seed que
falten, para que el broker espeje el libro y las ventas del agente tengan
posición real (nunca se vende en corto). Esas órdenes NO se registran en
`movements`: el seed ya está en el libro.

Uso:
    python -m app.pipeline.alpaca_sync                       # dry-run
    python -m app.pipeline.alpaca_sync --write               # registra fills
    python -m app.pipeline.alpaca_sync --bootstrap --write   # espeja el seed (1 vez)
"""

from __future__ import annotations

import argparse
import math
from datetime import datetime, timedelta

from app.agent.broker import AlpacaPaperBroker, BrokerNotConfigured
from app.agent.execute import SEED_PREFIX, apply_fill, fill_to_movement, is_agent_fill
from app.db.supabase_client import (
    delete_position,
    get_movements,
    get_portfolio,
    insert_movements,
    upsert_portfolio,
)
from app.pipeline.snapshot import INCEPTION_DATE

# Margen al consultar órdenes: una orden enviada en viernes puede ejecutarse el lunes.
_LOOKBACK_DAYS = 7


def new_fills(orders: list[dict], known_ids: set[str]) -> list[dict]:
    """Fills del agente aún no registrados en movements."""
    return [o for o in orders if is_agent_fill(o) and o["id"] not in known_ids]


def _since(movements: list[dict]) -> str:
    """Desde cuándo consultar al broker: último fill registrado − margen."""
    booked = [m["executed_at"] for m in movements if m.get("alpaca_order_id")]
    if not booked:
        return f"{INCEPTION_DATE}T00:00:00Z"
    last = datetime.fromisoformat(max(booked).replace("Z", "+00:00"))
    return (last - timedelta(days=_LOOKBACK_DAYS)).isoformat()


def sync(broker: AlpacaPaperBroker, *, write: bool) -> int:
    """Registra los fills nuevos. Devuelve cuántos encontró."""
    movements = get_movements()
    known = {m["alpaca_order_id"] for m in movements if m.get("alpaca_order_id")}
    fills = new_fills(broker.filled_orders(after=_since(movements)), known)
    positions = {p["symbol"]: p for p in get_portfolio()}

    print(f"\nFills nuevos en Alpaca paper: {len(fills)}")
    for o in fills:
        mv = fill_to_movement(o)
        pos = apply_fill(positions.get(mv["symbol"]), mv["side"], mv["quantity"], mv["price"])
        positions[mv["symbol"]] = {"symbol": mv["symbol"], **pos}
        print(
            f"  {mv['executed_at'][:16]} {mv['side']:4} {mv['quantity']:>6.0f} "
            f"{mv['symbol']:6} @ {mv['price']:.2f}  → pos {pos['quantity']:.0f}"
        )
        if write:
            insert_movements([mv])
            if pos["quantity"] > 0:
                upsert_portfolio([{"symbol": mv["symbol"], **pos}])
            else:
                delete_position(mv["symbol"])
    if fills and not write:
        print("DRY-RUN: usar --write para registrar en movements/portfolio")
    return len(fills)


def bootstrap(broker: AlpacaPaperBroker, *, write: bool) -> None:
    """Compra en la cuenta paper las cantidades del seed que falten (1 vez)."""
    held = broker.positions()
    print("\nBootstrap: espejar el libro en la cuenta paper")
    for p in get_portfolio():
        sym = p["symbol"]
        diff = math.floor(float(p["quantity"]) - held.get(sym, 0.0))
        if diff <= 0:
            print(f"  {sym:6} ya espejado ({held.get(sym, 0.0):.0f})")
            continue
        print(f"  {sym:6} comprar {diff}")
        if write:
            r = broker.submit_market(sym, "buy", diff, f"{SEED_PREFIX}{sym}")
            print(f"         → {r['id']} status={r['status']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Alpaca paper → movements + portfolio")
    parser.add_argument("--write", action="store_true", help="escribe en Supabase / envía")
    parser.add_argument("--bootstrap", action="store_true", help="espeja el seed en paper")
    args = parser.parse_args()

    try:
        broker = AlpacaPaperBroker.from_settings()
    except BrokerNotConfigured as e:
        print(f"[skip] ejecución inerte: {e}")
        return

    if args.bootstrap:
        bootstrap(broker, write=args.write)
    sync(broker, write=args.write)


if __name__ == "__main__":
    main()
