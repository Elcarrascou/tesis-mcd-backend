"""Tests de ejecución paper (Fase I): broker Alpaca mockeado, plan de órdenes,
fills → movements/portfolio y libro de caja. Sin red ni Supabase."""

from __future__ import annotations

import json

import httpx
import pytest

from app.agent.broker import PAPER_URL, AlpacaPaperBroker, BrokerNotConfigured
from app.agent.consolidate import consolidate
from app.agent.execute import (
    apply_fill,
    client_order_id,
    fill_to_movement,
    is_agent_fill,
    plan_orders,
)
from app.models.base import Prediction
from app.pipeline.alpaca_sync import new_fills
from app.pipeline.snapshot import book_from_movements, build_snapshot

_PTYPE = {"lstm": "price", "xgboost": "signal", "prophet": "trend", "random_forest": "risk"}


def _c(symbol, lstm, xgb, prophet, risk, conf=70.0):
    preds = [
        Prediction(model=m, symbol=symbol, prediction_type=_PTYPE[m], predicted_value=100.0,
                   signal=s, confidence=conf if m != "random_forest" else 60.0, horizon_days=5)
        for m, s in [("lstm", lstm), ("xgboost", xgb), ("prophet", prophet),
                     ("random_forest", risk)]
    ]
    return consolidate(symbol, preds)


def _buy(sym="AAA"):
    return _c(sym, "up", "buy", "up", "bajo")


def _sell(sym="AAA"):
    return _c(sym, "down", "sell", "down", "bajo")


def _broker(handler):
    return AlpacaPaperBroker("k", "s", transport=httpx.MockTransport(handler))


# ── Broker ────────────────────────────────────────────────────


def test_broker_rejects_live():
    with pytest.raises(RuntimeError, match="paper"):
        AlpacaPaperBroker("k", "s", paper=False)


def test_broker_without_keys_is_inert():
    with pytest.raises(BrokerNotConfigured):
        AlpacaPaperBroker("", "")


def test_submit_goes_to_paper_with_headers():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["key"] = req.headers.get("APCA-API-KEY-ID")
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"id": "o1", "status": "accepted"})

    r = _broker(handler).submit_market("AAA", "buy", 3.0, "tesis-2026-12-02-AAA")
    assert seen["url"] == f"{PAPER_URL}/v2/orders"
    assert seen["key"] == "k"
    assert seen["body"] == {
        "symbol": "AAA", "qty": "3", "side": "buy", "type": "market",
        "time_in_force": "day", "client_order_id": "tesis-2026-12-02-AAA",
    }
    assert r["status"] == "accepted"


def test_submit_rejects_bad_side():
    with pytest.raises(ValueError):
        _broker(lambda r: httpx.Response(200, json={})).submit_market("AAA", "reduce", 1, "x")


def test_filled_orders_keeps_partial_fills_only():
    orders = [
        {"id": "a", "status": "filled", "filled_qty": "5"},
        {"id": "b", "status": "canceled", "filled_qty": "2"},  # parcial → cuenta
        {"id": "c", "status": "canceled", "filled_qty": "0"},  # nada ejecutado
    ]
    got = _broker(lambda r: httpx.Response(200, json=orders)).filled_orders()
    assert [o["id"] for o in got] == ["a", "b"]


def test_positions_parsed():
    pos = [{"symbol": "AAA", "qty": "7"}]
    assert _broker(lambda r: httpx.Response(200, json=pos)).positions() == {"AAA": 7.0}


# ── Plan de órdenes ───────────────────────────────────────────


def test_plan_buy_capped_by_cash():
    # portafolio grande (objetivo ~100 acciones c/u) pero solo 1000 USD de caja
    positions = {"ZZZ": {"symbol": "ZZZ", "quantity": 1000, "avg_price": 100.0}}
    plan = plan_orders(
        [_buy("AAA"), _buy("BBB")],
        positions=positions, prices={"AAA": 100.0, "BBB": 100.0, "ZZZ": 100.0}, cash=1_000.0,
    )
    # la caja alcanza para 10 acciones en total, nunca más
    assert sum(o["quantity"] for o in plan) == 10
    assert all(o["side"] == "buy" and float(o["quantity"]).is_integer() for o in plan)


def test_plan_sell_capped_by_broker_never_short():
    positions = {"AAA": {"symbol": "AAA", "quantity": 100, "avg_price": 50.0}}
    plan = plan_orders([_sell("AAA")], positions=positions, prices={"AAA": 50.0},
                       cash=0.0, broker_qty={"AAA": 3.0})
    assert plan[0]["side"] == "sell" and plan[0]["quantity"] == 3.0
    # sin posición en el broker → no hay venta (evita abrir corto)
    assert plan_orders([_sell("AAA")], positions=positions, prices={"AAA": 50.0},
                       cash=0.0, broker_qty={}) == []


def test_plan_rebalance_maps_to_sell_and_trims_less():
    positions = {"AAA": {"symbol": "AAA", "quantity": 100, "avg_price": 50.0}}
    reb = _c("AAA", "up", "hold", "down", "alto", conf=50.0)
    assert reb.action == "rebalance"
    plan = plan_orders([reb], positions=positions, prices={"AAA": 50.0}, cash=0.0)
    sell = plan_orders([_sell("AAA")], positions=positions, prices={"AAA": 50.0}, cash=0.0)
    assert plan[0]["side"] == "sell"
    assert plan[0]["quantity"] < sell[0]["quantity"]


def test_plan_skips_hold_and_missing_price():
    hold = _c("AAA", "up", "hold", "down", "bajo", conf=50.0)
    assert plan_orders([hold, _buy("BBB")], positions={}, prices={}, cash=1e6) == []


# ── Fills → libro ─────────────────────────────────────────────

_FILL = {
    "id": "ord-1", "client_order_id": "tesis-2026-12-02-AAA", "symbol": "AAA",
    "side": "buy", "filled_qty": "4", "filled_avg_price": "25.5",
    "filled_at": "2026-12-02T14:30:01Z",
}


def test_fill_to_movement():
    mv = fill_to_movement(_FILL)
    assert mv == {
        "symbol": "AAA", "side": "buy", "quantity": 4.0, "price": 25.5, "amount": 102.0,
        "alpaca_order_id": "ord-1", "executed_at": "2026-12-02T14:30:01Z",
    }


def test_apply_fill_weighted_average_and_sell():
    pos = apply_fill({"quantity": 10, "avg_price": 100.0}, "buy", 10, 200.0)
    assert pos == {"quantity": 20.0, "avg_price": 150.0}
    after = apply_fill(pos, "sell", 5, 300.0)
    assert after == {"quantity": 15.0, "avg_price": 150.0}  # venta no cambia costo
    assert apply_fill(None, "buy", 2, 10.0) == {"quantity": 2.0, "avg_price": 10.0}


def test_new_fills_dedupe_and_prefix():
    seed = {**_FILL, "id": "s", "client_order_id": "tesis-seed-AAA"}
    manual = {**_FILL, "id": "m", "client_order_id": "web-123"}
    known = {**_FILL, "id": "k"}
    got = new_fills([_FILL, seed, manual, known], known_ids={"k"})
    assert [o["id"] for o in got] == ["ord-1"]
    assert is_agent_fill(_FILL) and not is_agent_fill(seed)
    assert client_order_id("AAA", "2026-12-02") == "tesis-2026-12-02-AAA"


# ── Caja del libro / snapshot ─────────────────────────────────


def test_book_from_movements():
    mvs = [
        {"side": "buy", "amount": 2000.0, "alpaca_order_id": None},   # seed
        {"side": "buy", "amount": 300.0, "alpaca_order_id": "a"},
        {"side": "sell", "amount": 120.0, "alpaca_order_id": "b"},
    ]
    initial, cash = book_from_movements(mvs, base_cash=1000.0)
    assert initial == 3000.0  # seed + caja inicial, fijo
    assert cash == 820.0      # 1000 − 300 + 120


def test_snapshot_initial_capital_fixed():
    # realizar ganancia no debe "perderse": capital inicial explícito
    pos = [{"symbol": "AAA", "quantity": 10, "avg_price": 100.0}]
    _, perf = build_snapshot(pos, {"AAA": 100.0}, snapshot_date="2026-12-02",
                             cash=1500.0, initial_capital=2000.0)
    assert perf["total_value"] == 2500.0
    assert perf["cumulative_return_pct"] == 25.0
