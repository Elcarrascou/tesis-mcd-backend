"""Pipeline del agente: predicción → consolidación → decisión → orden.

Para cada símbolo corre los 4 modelos, consolida en una decisión unificada
(`app/agent/consolidate.py`), redacta el razonamiento con el motor LLM configurado
(con fallback rule-based) y opcionalmente escribe en `ai_decisions`.

Con `--orders` dimensiona las órdenes del día contra el libro (posiciones +
caja); con `--execute` además las envía a Alpaca **paper** (Fase I) y registra
los fills inmediatos (si el mercado está abierto; si no, quedan en cola y los
registra `app.pipeline.alpaca_sync` al día siguiente). Sin keys de Alpaca la
ejecución queda inerte y el pipeline sigue.

Uso:
    python -m app.pipeline.decide                 # dry-run (imprime)
    python -m app.pipeline.decide --write         # + inserta en ai_decisions
    python -m app.pipeline.decide --engine rule-based   # sin LLM
    python -m app.pipeline.decide --orders        # + órdenes dimensionadas (sin enviar)
    python -m app.pipeline.decide --execute --write     # + envía a Alpaca paper
    python -m app.pipeline.decide --execute --write --force   # aunque ya haya decisiones de hoy

Con `--write` no corre de nuevo (ni decisiones ni órdenes) si ya hay decisiones
de la sesión de hoy (fecha de Nueva York); ver `app/pipeline/daily_guard.py`.
Las órdenes además son idempotentes en Alpaca por `client_order_id`
(símbolo + día de sesión).
"""

from __future__ import annotations

import argparse

import httpx

from app.agent.broker import AlpacaPaperBroker, BrokerNotConfigured
from app.agent.consolidate import Consolidation, consolidate
from app.agent.execute import client_order_id, intended_order, plan_orders
from app.agent.llm_router import generate_rationale
from app.constants import UNIVERSE
from app.data.yahoo import get_history, get_quote
from app.db.supabase_client import get_movements, get_portfolio, insert_decisions
from app.models import all_models
from app.pipeline.alpaca_sync import sync
from app.pipeline.daily_guard import already_ran_today, session_day
from app.pipeline.snapshot import book_from_movements


def run_orders(cs: list[Consolidation], *, execute: bool, write: bool) -> None:
    """Dimensiona las órdenes del día y, si `execute`, las envía a Alpaca paper."""
    broker = None
    if execute:
        try:
            broker = AlpacaPaperBroker.from_settings()
        except BrokerNotConfigured as e:
            print(f"\n[skip] ejecución inerte: {e}")

    try:
        # Primero registra los fills pendientes (p. ej. las órdenes de ayer que se
        # ejecutaron en la apertura): posiciones y caja del libro quedan al día
        # antes de dimensionar las órdenes de hoy.
        if broker is not None:
            sync(broker, write=write)
        positions = {p["symbol"]: p for p in get_portfolio()}
        _, cash = book_from_movements(get_movements())
    except RuntimeError as e:  # sin Supabase configurado
        print(f"\n  ! sin contexto de portafolio ({e}); órdenes sin dimensionar:")
        for c in cs:
            print(f"    {intended_order(c)}")
        return

    prices: dict[str, float] = {}
    for c in cs:
        try:
            prices[c.symbol] = float(get_quote(c.symbol)["price"])
        except Exception as e:  # noqa: BLE001
            print(f"  ! precio {c.symbol}: {e}")

    broker_qty = broker.positions() if broker else None
    plan = plan_orders(cs, positions=positions, prices=prices, cash=cash, broker_qty=broker_qty)

    print(f"\nÓrdenes del día (caja del libro {cash:,.2f} USD):")
    for o in plan:
        print(
            f"  {o['side']:4} {o['quantity']:>6.0f} {o['symbol']:6} ~{o['price_ref']:.2f} "
            f"({o['action']}, conf {o['confidence']:.0f}%)"
        )
    if not plan:
        print("  (ninguna)")
    if broker is None:
        return

    pending = {o["symbol"] for o in broker.open_orders()}
    day = session_day().isoformat()
    for o in plan:
        if o["symbol"] in pending:
            print(f"  = {o['symbol']}: ya hay una orden abierta, se omite")
            continue
        try:
            r = broker.submit_market(
                o["symbol"], o["side"], o["quantity"], client_order_id(o["symbol"], day)
            )
            print(f"  → {o['symbol']} enviada a Alpaca paper: status={r['status']}")
        except httpx.HTTPStatusError as e:
            print(f"  ! {o['symbol']}: Alpaca {e.response.status_code} {e.response.text[:200]}")
    sync(broker, write=write)


def main() -> None:
    parser = argparse.ArgumentParser(description="Agente IA → ai_decisions (+ órdenes)")
    parser.add_argument("--write", action="store_true", help="escribe en Supabase")
    parser.add_argument("--symbols", nargs="*", default=UNIVERSE)
    parser.add_argument("--engine", default=None, help="ollama|anthropic|openai|rule-based")
    parser.add_argument("--orders", action="store_true", help="muestra órdenes dimensionadas")
    parser.add_argument("--execute", action="store_true", help="envía órdenes a Alpaca paper")
    parser.add_argument("--force", action="store_true", help="repite aunque ya haya decisiones hoy")
    args = parser.parse_args()

    if args.write and not args.force:
        n = already_ran_today("ai_decisions", "created_at")
        if n:
            print(f"[skip] ya hay {n} decisiones de la sesión de hoy (ET); --force para repetir")
            return

    models = all_models()
    for m in models:
        try:
            m.load()
        except FileNotFoundError:
            print(f"  (sin artefacto para {m.name}; entrena con app.pipeline.train)")

    rows = []
    consolidations: list[Consolidation] = []
    for sym in args.symbols:
        try:
            df = get_history(sym, period="2y")
        except Exception as e:  # noqa: BLE001
            print(f"  ! {sym}: {e}")
            continue

        preds = []
        for m in models:
            try:
                preds.append(m.predict_one(sym, df))
            except Exception as e:  # noqa: BLE001
                print(f"  ! {sym}/{m.name}: {e}")
        if not preds:
            continue

        c = consolidate(sym, preds)
        consolidations.append(c)
        rationale, engine = generate_rationale(c, args.engine)
        rows.append(c.to_row(engine=engine, rationale=rationale))
        print(
            f"\n  {sym:6} {c.action.upper():9} conf={c.confidence:.0f}% "
            f"score={c.score:+.2f} [{engine}]"
        )
        print(f"         {rationale}")

    if args.write:
        insert_decisions(rows)
        print(f"\n[ok] {len(rows)} decisiones escritas en ai_decisions")
    else:
        print(f"\nDRY-RUN: {len(rows)} decisiones generadas (usar --write para guardar)")

    if args.orders or args.execute:
        run_orders(consolidations, execute=args.execute, write=args.write)


if __name__ == "__main__":
    main()
