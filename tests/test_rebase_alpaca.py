"""Tests del rebase del libro a los fills seed de Alpaca paper.

Se prueban las funciones puras: filtro de fills seed, cierre exacto del día de
inicio y construcción de movements / portfolio / performance inicial.
"""

from __future__ import annotations

import pandas as pd
import pytest

from app.pipeline.rebase_alpaca import build_rebase, close_on, seed_fills
from app.pipeline.snapshot import book_from_movements


def _order(sym, qty, px, coid, side="buy", filled_at="2026-12-02T15:51:00Z"):
    return {
        "id": f"id-{sym}-{coid}",
        "symbol": sym,
        "side": side,
        "filled_qty": str(qty),
        "filled_avg_price": str(px),
        "client_order_id": coid,
        "filled_at": filled_at,
    }


_FILLS = [
    _order("BBB", 5, 200.0, "tesis-seed-BBB"),
    _order("AAA", 10, 100.0, "tesis-seed-AAA"),
]
_CLOSES = {"AAA": 110.0, "BBB": 190.0}


def _build(cash: float = 1000.0):
    return build_rebase(_FILLS, _CLOSES, inception="2026-12-02", cash=cash)


def test_seed_fills_keeps_only_seed_buys():
    orders = _FILLS + [
        _order("AAA", 2, 101.0, "tesis-2026-12-03-AAA"),   # agente
        _order("CCC", 1, 50.0, "manual-xyz"),              # manual
        {**_order("DDD", 0, 0.0, "tesis-seed-DDD"), "filled_qty": "0"},  # sin fill
    ]
    assert {o["symbol"] for o in seed_fills(orders)} == {"AAA", "BBB"}


def test_movements_are_seed_with_real_fill_prices():
    movements, _, _ = _build()
    by_sym = {m["symbol"]: m for m in movements}
    assert by_sym["AAA"]["price"] == 100.0
    assert by_sym["AAA"]["amount"] == 1000.0
    assert by_sym["BBB"]["amount"] == 1000.0
    assert all(m["alpaca_order_id"] is None for m in movements)
    assert all(m["executed_at"] == "2026-12-02T15:51:00Z" for m in movements)


def test_book_capital_is_fill_cost_plus_cash():
    movements, _, _ = _build(cash=1000.0)
    capital, cash = book_from_movements(movements, base_cash=1000.0)
    assert capital == pytest.approx(3000.0)
    assert cash == pytest.approx(1000.0)  # seed no mueve la caja


def test_portfolio_cost_is_fill_and_valued_at_close():
    _, portfolio, _ = _build()
    by_sym = {p["symbol"]: p for p in portfolio}
    assert by_sym["AAA"]["quantity"] == 10
    assert by_sym["AAA"]["avg_price"] == 100.0
    assert by_sym["AAA"]["current_price"] == 110.0
    assert by_sym["AAA"]["unrealized_pnl"] == 100.0
    assert by_sym["BBB"]["unrealized_pnl"] == -50.0


def test_initial_performance_row():
    _, _, perf = _build(cash=1000.0)
    # equity 10*110 + 5*190 = 2050; total 3050; capital 3000 -> +1.6667%
    assert perf["snapshot_date"] == "2026-12-02"
    assert perf["total_value"] == 3050.0
    assert perf["daily_return_pct"] == 0.0
    assert perf["benchmark_return_pct"] == 0.0
    assert perf["cumulative_return_pct"] == pytest.approx(1.6667, abs=1e-4)


def test_weighted_avg_when_several_seed_fills():
    fills = [
        _order("AAA", 10, 100.0, "tesis-seed-AAA"),
        _order("AAA", 10, 120.0, "tesis-seed-AAA-2", filled_at="2026-12-02T16:00:00Z"),
    ]
    movements, portfolio, _ = build_rebase(
        fills, {"AAA": 110.0}, inception="2026-12-02", cash=0.0
    )
    assert len(movements) == 2
    assert portfolio[0]["quantity"] == 20
    assert portfolio[0]["avg_price"] == 110.0


def test_no_fills_raises():
    with pytest.raises(ValueError):
        build_rebase([], {}, inception="2026-12-02", cash=0.0)


def test_close_on_exact_day_and_missing_day():
    idx = pd.DatetimeIndex(["2026-12-01", "2026-12-02"]).tz_localize("America/New_York")
    s = pd.Series([10.0, 11.0], index=idx)
    assert close_on(s, "2026-12-02") == 11.0
    with pytest.raises(ValueError):
        close_on(s, "2026-12-03")
