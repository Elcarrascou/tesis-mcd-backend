"""Rebase del libro a las compras REALES del seed en Alpaca paper (2026-12-03).

Problema que corrige: tras el bootstrap (`alpaca_sync --bootstrap`), la cuenta
paper compró las 6 posiciones del seed el 2026-12-02 a precio de mercado, pero
el libro de Supabase seguía con el seed histórico (compras al cierre del
2026-01-02 y 231 días de performance reconstruida). Cantidades iguales, pero
costo, fecha de inicio y retorno distintos: el portal no coincidía con Alpaca.

Modelo resultante (libro = broker):
- `movements` = exactamente las compras seed ejecutadas en Alpaca (cliente
  `tesis-seed-*`), con precio, monto y hora reales del fill. Mantienen
  `alpaca_order_id = NULL` porque son SEED: forman el capital inicial y no
  mueven la caja (ver `snapshot.book_from_movements`).
- `portfolio` = mismas cantidades, costo promedio = precio real del fill,
  valuado al cierre del día de inicio.
- `performance` = una sola fila en la fecha de inicio (cierre de ese día):
  retorno diario 0, benchmark 0; el retorno acumulado parte vs costo real +
  caja. Desde ahí los snapshots diarios encadenan la serie.
- Caja del libro = `CASH_USD` (no se espeja la caja de la cuenta paper).

Reemplaza el resultado de `reseed.py` (seed histórico al 2026-01-02).

Uso:
    python -m app.pipeline.rebase_alpaca            # dry-run (imprime plan)
    python -m app.pipeline.rebase_alpaca --write    # reemplaza movements/performance + portfolio
"""

from __future__ import annotations

import argparse

import pandas as pd

from app.agent.broker import AlpacaPaperBroker
from app.agent.execute import SEED_PREFIX, fill_to_movement, is_agent_fill
from app.data.yahoo import get_history
from app.db.supabase_client import (
    get_portfolio,
    replace_movements,
    replace_performance,
    upsert_portfolio,
)
from app.pipeline.snapshot import CASH_USD, INCEPTION_DATE, build_snapshot


def seed_fills(orders: list[dict]) -> list[dict]:
    """Compras del seed ejecutadas en el broker (prefijo `tesis-seed-`)."""
    return [
        o for o in orders
        if (o.get("client_order_id") or "").startswith(SEED_PREFIX)
        and o["side"] == "buy"
        and float(o.get("filled_qty") or 0) > 0
    ]


def close_on(series: pd.Series, day: str) -> float:
    """Cierre exacto del día `day` (error si Yahoo aún no lo publica)."""
    s = series.copy()
    if s.index.tz is not None:
        s.index = s.index.tz_localize(None)
    s.index = s.index.normalize()
    ts = pd.Timestamp(day)
    if ts not in s.index:
        raise ValueError(f"Sin cierre para {day}")
    return float(s.loc[ts])


def build_rebase(
    fills: list[dict],
    closes: dict[str, float],
    *,
    inception: str,
    cash: float,
) -> tuple[list[dict], list[dict], dict]:
    """movements, portfolio y la fila inicial de performance desde los fills seed.

    Función pura (sin red ni Supabase) para poder testearla. `closes` es el
    cierre de cada símbolo en la fecha de inicio.
    """
    if not fills:
        raise ValueError("Sin fills seed en el broker")

    movements = []
    for o in sorted(fills, key=lambda x: (x.get("filled_at") or "", x["symbol"])):
        mv = fill_to_movement(o)
        mv["alpaca_order_id"] = None  # seed: capital inicial, no mueve caja
        movements.append(mv)

    qty: dict[str, float] = {}
    cost: dict[str, float] = {}
    for m in movements:
        qty[m["symbol"]] = qty.get(m["symbol"], 0.0) + m["quantity"]
        cost[m["symbol"]] = cost.get(m["symbol"], 0.0) + m["quantity"] * m["price"]
    positions = [
        {"symbol": s, "quantity": qty[s], "avg_price": cost[s] / qty[s]} for s in sorted(qty)
    ]

    initial_capital = sum(m["amount"] for m in movements) + cash
    pf_rows, perf_row = build_snapshot(
        positions, closes,
        snapshot_date=inception, cash=cash,
        prev_total_value=None, benchmark_return_pct=0.0,
        initial_capital=initial_capital,
    )
    by_sym = {p["symbol"]: p for p in positions}
    portfolio = [
        {
            "symbol": r["symbol"],
            "quantity": by_sym[r["symbol"]]["quantity"],
            "avg_price": round(by_sym[r["symbol"]]["avg_price"], 4),
            **{k: v for k, v in r.items() if k != "symbol"},
        }
        for r in pf_rows
    ]
    return movements, portfolio, perf_row


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Rebase del libro a los fills seed reales de Alpaca paper"
    )
    parser.add_argument("--write", action="store_true", help="escribe en Supabase")
    args = parser.parse_args()

    broker = AlpacaPaperBroker.from_settings()
    orders = broker.filled_orders(after=f"{INCEPTION_DATE}T00:00:00Z")
    agent = [o for o in orders if is_agent_fill(o)]
    if agent:
        print(f"Hay {len(agent)} fills del agente: el rebase solo aplica antes de operar. Aborto.")
        return
    fills = seed_fills(orders)

    book_syms = {p["symbol"] for p in get_portfolio()}
    fill_syms = {o["symbol"] for o in fills}
    if book_syms - fill_syms:
        print(f"Posiciones del libro sin fill seed: {sorted(book_syms - fill_syms)}. Aborto.")
        return

    print(f"Cierres reales del {INCEPTION_DATE}: {sorted(fill_syms)}")
    closes = {
        s: close_on(get_history(s, period="1mo")["Close"], INCEPTION_DATE) for s in fill_syms
    }

    movements, portfolio, perf = build_rebase(
        fills, closes, inception=INCEPTION_DATE, cash=CASH_USD,
    )

    print("\nCompras seed (fills Alpaca):")
    for m in movements:
        print(
            f"  {m['executed_at'][:16]} {m['symbol']:6} {m['quantity']:>4.0f} x "
            f"{m['price']:10.4f} = {m['amount']:10.2f}"
        )
    cost = sum(m["amount"] for m in movements)
    print(f"  Costo total {cost:.2f} + caja {CASH_USD:.2f} = capital {cost + CASH_USD:.2f}")

    print(f"\nPortfolio al cierre {INCEPTION_DATE}:")
    for r in portfolio:
        print(
            f"  {r['symbol']:6} avg={r['avg_price']:9.2f} px={r['current_price']:9.2f} "
            f"pnl={r['unrealized_pnl']:9.2f} w={r['weight_pct']:6.2f}%"
        )
    print(
        f"\nPerformance inicial {perf['snapshot_date']}: total={perf['total_value']:.2f} "
        f"cum={perf['cumulative_return_pct']:+.4f}% bench={perf['benchmark_return_pct']}"
    )

    if args.write:
        replace_movements(movements)
        replace_performance([perf])
        upsert_portfolio(portfolio)
        print(
            f"\n[ok] movements({len(movements)}) + performance(1) reemplazados; "
            f"portfolio({len(portfolio)}) rebasado"
        )
    else:
        print("\nDRY-RUN: usar --write para reemplazar en Supabase")


if __name__ == "__main__":
    main()
