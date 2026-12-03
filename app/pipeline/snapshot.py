"""Snapshot operacional diario del portafolio (Fase G2).

Revalúa las posiciones con precios de mercado (Yahoo) e inserta una fila diaria
en `performance`, para que el portal (Dashboard / Ganancias) nunca se vea
congelado ante la comisión.

Modelo de datos:
- Las POSICIONES (cantidad, costo promedio) son la fuente de verdad y viven en la
  tabla `portfolio`; este pipeline NO las cambia, solo recalcula su valuación
  (current_price / market_value / unrealized_pnl / weight_pct).
- CAJA = `CASH_USD` inicial ± las órdenes ejecutadas por el broker (Fase I):
  compras la restan, ventas la suman (`book_from_movements`). Sin fills del
  broker la caja es exactamente `CASH_USD`. total_value = equity + caja.
- Retorno acumulado = total_value vs capital inicial FIJO (costo del seed +
  `CASH_USD`); así las ganancias realizadas por ventas no se pierden.
  Retorno diario = total_value vs la última fila de `performance`.
- Benchmark = retorno buy&hold del ETF SPY (S&P 500) desde la fecha de inicio
  del portafolio: los activos son acciones listadas en EE.UU., por lo que el
  índice de referencia debe ser del mismo mercado.
- Fecha de la fila = sesión bursátil de los precios usados (`market_date`), no
  el día calendario de la corrida. El cron corre antes de la apertura de NYSE,
  cuando el último precio es el cierre de la sesión anterior: la corrida del
  martes en la mañana escribe la fila del lunes. Es idempotente (upsert por
  fecha) y el retorno diario se calcula contra la fila anterior a esa fecha.

Uso:
    python -m app.pipeline.snapshot            # dry-run (solo imprime)
    python -m app.pipeline.snapshot --write    # + upsert portfolio + performance
    python -m app.pipeline.snapshot --date 2026-06-15 --write   # fecha explícita
"""

from __future__ import annotations

import argparse
from datetime import UTC, date, datetime

import pandas as pd

from app.data.yahoo import get_history, get_quote
from app.db.supabase_client import (
    get_last_performance,
    get_movements,
    get_portfolio,
    upsert_performance,
    upsert_portfolio,
)

# Caja del portafolio demo (USD). Mantiene el total_value continuo con el seed
# histórico y representa el efectivo no invertido.
CASH_USD = 5000.0

# Fecha de inicio del portafolio: base del retorno acumulado y del benchmark.
# = día en que la cuenta Alpaca paper compró el seed (libro = broker, ver
# `rebase_alpaca.py`). Antes era 2026-01-02 (seed histórico de `reseed.py`).
INCEPTION_DATE = "2026-12-02"

# Benchmark del portafolio: SPY (SPDR S&P 500 ETF). El portafolio es 100%
# acciones listadas en EE.UU. → el benchmark debe ser del mismo mercado.
# (ECH/^DJI siguen como benchmarks comparativos solo en el backtest.)
BENCHMARK_SYMBOL = "SPY"


def book_from_movements(
    movements: list[dict], base_cash: float = CASH_USD
) -> tuple[float, float]:
    """(capital_inicial, caja_actual) desde el libro de movimientos.

    Seed = movimientos sin `alpaca_order_id` (ya forman parte del capital
    inicial). Fills del broker = con `alpaca_order_id`: compras restan caja,
    ventas suman.
    """
    seed_cost = sum(float(m["amount"]) for m in movements if not m.get("alpaca_order_id"))
    cash = base_cash
    for m in movements:
        if not m.get("alpaca_order_id"):
            continue
        amt = float(m["amount"])
        cash += -amt if m["side"] == "buy" else amt
    return seed_cost + base_cash, cash


def fetch_prices(symbols: list[str]) -> dict[str, float]:
    """Último precio de mercado por símbolo (Yahoo)."""
    return {s: float(get_quote(s)["price"]) for s in symbols}


def session_date(index: pd.Index) -> str:
    """Fecha (YYYY-MM-DD) de la última sesión de un índice diario de Yahoo.

    Yahoo fecha cada barra diaria a medianoche de Nueva York, así que la fecha
    de la marca de tiempo es la de la sesión (no se convierte a UTC).
    """
    return pd.Timestamp(index[-1]).date().isoformat()


def market_date(symbol: str = BENCHMARK_SYMBOL) -> str:
    """Sesión bursátil a la que corresponde el último precio de Yahoo.

    Antes de la apertura es la sesión anterior; durante o después de la rueda
    es la de hoy.
    """
    return session_date(get_history(symbol, period="5d").index)


def benchmark_return(symbol: str, since: str) -> float:
    """Retorno buy&hold (%) del benchmark desde `since` hasta hoy."""
    s = get_history(symbol, period="2y")["Close"]
    if s.index.tz is not None:
        s.index = s.index.tz_localize(None)
    since_ts = pd.Timestamp(since)
    past = s.loc[:since_ts]
    p0 = float(past.iloc[-1]) if len(past) else float(s.iloc[0])
    p1 = float(s.iloc[-1])
    return (p1 / p0 - 1) * 100 if p0 else 0.0


def build_snapshot(
    positions: list[dict],
    prices: dict[str, float],
    *,
    snapshot_date: str,
    cash: float = CASH_USD,
    prev_total_value: float | None = None,
    benchmark_return_pct: float | None = None,
    initial_capital: float | None = None,
) -> tuple[list[dict], dict]:
    """Calcula filas de portfolio (valuación) y la fila diaria de performance.

    Función pura (sin red ni Supabase) para poder testearla. Si no se pasa
    `initial_capital` se usa costo de las posiciones + caja.
    """
    if initial_capital is None:
        cost_basis = sum(float(p["quantity"]) * float(p["avg_price"]) for p in positions)
        initial_capital = cost_basis + cash
    now_iso = datetime.now(UTC).isoformat()

    pf_rows: list[dict] = []
    equity = 0.0
    for p in positions:
        sym = p["symbol"]
        qty = float(p["quantity"])
        avg = float(p["avg_price"])
        price = float(prices[sym])
        market_value = qty * price
        equity += market_value
        pf_rows.append(
            {
                "symbol": sym,
                "current_price": round(price, 4),
                "market_value": round(market_value, 2),
                "unrealized_pnl": round((price - avg) * qty, 2),
                "updated_at": now_iso,
            }
        )

    total_value = equity + cash
    for r in pf_rows:
        r["weight_pct"] = round(r["market_value"] / total_value * 100, 3) if total_value else 0.0

    cumulative = (total_value / initial_capital - 1) * 100 if initial_capital else 0.0
    daily = (total_value / prev_total_value - 1) * 100 if prev_total_value else 0.0

    perf_row = {
        "snapshot_date": snapshot_date,
        "total_value": round(total_value, 2),
        "daily_return_pct": round(daily, 4),
        "cumulative_return_pct": round(cumulative, 4),
        "benchmark_return_pct": (
            round(benchmark_return_pct, 4) if benchmark_return_pct is not None else None
        ),
    }
    return pf_rows, perf_row


def main() -> None:
    parser = argparse.ArgumentParser(description="Snapshot diario → portfolio + performance")
    parser.add_argument("--write", action="store_true", help="escribe en Supabase")
    parser.add_argument(
        "--date", default=None,
        help="fecha del snapshot (YYYY-MM-DD); por defecto la sesión de los precios",
    )
    args = parser.parse_args()

    positions = get_portfolio()
    if not positions:
        print("Sin posiciones en portfolio. Aborto.")
        return

    symbols = [p["symbol"] for p in positions]
    print(f"Revaluando {len(symbols)} posiciones: {symbols}")
    prices = fetch_prices(symbols)

    snap_date = args.date
    if not snap_date:
        try:
            snap_date = market_date()
        except Exception as e:  # noqa: BLE001
            snap_date = date.today().isoformat()
            print(f"  ! fecha de sesión ({e}); uso fecha de hoy {snap_date}")

    last = get_last_performance(before=snap_date)
    prev_total = float(last["total_value"]) if last else None

    bench: float | None = None
    try:
        bench = benchmark_return(BENCHMARK_SYMBOL, INCEPTION_DATE)
    except Exception as e:  # noqa: BLE001
        print(f"  ! benchmark {BENCHMARK_SYMBOL}: {e}")

    movements = get_movements()
    if movements:
        initial_capital, cash = book_from_movements(movements)
    else:
        initial_capital, cash = None, CASH_USD
    print(f"  caja={cash:.2f}  capital inicial={initial_capital}")

    pf_rows, perf_row = build_snapshot(
        positions, prices,
        snapshot_date=snap_date, cash=cash,
        prev_total_value=prev_total, benchmark_return_pct=bench,
        initial_capital=initial_capital,
    )

    for r in pf_rows:
        print(
            f"  {r['symbol']:6} px={r['current_price']:10.2f} "
            f"mv={r['market_value']:11.2f} pnl={r['unrealized_pnl']:11.2f} "
            f"w={r['weight_pct']:6.2f}%"
        )
    print(
        f"\n  {snap_date}  total={perf_row['total_value']:.2f} "
        f"daily={perf_row['daily_return_pct']:+.2f}% "
        f"cum={perf_row['cumulative_return_pct']:+.2f}% "
        f"bench={perf_row['benchmark_return_pct']}"
    )

    if args.write:
        upsert_portfolio(pf_rows)
        upsert_performance(perf_row)
        print(f"\n[ok] portfolio ({len(pf_rows)} filas) + performance ({snap_date}) actualizados")
    else:
        print("\nDRY-RUN: usar --write para guardar en Supabase")


if __name__ == "__main__":
    main()
