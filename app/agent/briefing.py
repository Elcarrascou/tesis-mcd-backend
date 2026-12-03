"""Vistas y reporte diario para el agente conversacional (OpenClaw / Alfred).

Lógica PURA (sin red ni Supabase, testeable). Los endpoints de
`app/api/agent.py` juntan los datos y llaman a estas funciones.

- `live_book`: libro vigente = Supabase (`portfolio` + `movements`) + los fills
  del agente que Alpaca ya ejecutó pero el cron aún no registró (se concilian al
  día siguiente). Así el reporte de la tarde ya refleja las órdenes del día.
- `portfolio_view`: valuación con precios en vivo, P&L del día y acumulado.
- `latest_decisions`: última decisión por símbolo de la corrida más reciente.
- `report_text`: reporte diario en español, listo para enviar por Telegram.
"""

from __future__ import annotations

from datetime import date

from app.agent.execute import apply_fill, fill_to_movement, is_agent_fill
from app.pipeline.snapshot import CASH_USD, book_from_movements

ACTION_ES = {
    "buy": "COMPRAR",
    "sell": "VENDER",
    "hold": "MANTENER",
    "rebalance": "REBALANCEAR",
}
SIDE_ES = {"buy": "COMPRA", "sell": "VENTA"}
_DAYS_ES = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]


# ── Formato (estilo chileno: miles con punto, decimales con coma) ──────────


def _num(x: float, decimals: int = 2) -> str:
    s = f"{abs(x):,.{decimals}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"-{s}" if x < 0 else s


def money(x: float) -> str:
    return f"-US$ {_num(-x)}" if x < 0 else f"US$ {_num(x)}"


def signed_money(x: float) -> str:
    return f"+US$ {_num(x)}" if x >= 0 else f"-US$ {_num(-x)}"


def pct(x: float | None, decimals: int = 2) -> str:
    if x is None:
        return "s/d"
    return f"{'+' if x >= 0 else ''}{_num(x, decimals)}%"


def date_es(iso: str | None) -> str:
    """'2026-12-03' → 'mié 03-12-2026'."""
    if not iso:
        return "s/d"
    d = date.fromisoformat(iso[:10])
    return f"{_DAYS_ES[d.weekday()]} {d:%d-%m-%Y}"


# ── Libro y valuación ──────────────────────────────────────────────────────


def live_book(
    portfolio: list[dict], movements: list[dict], broker_fills: list[dict]
) -> dict:
    """Posiciones, caja y capital inicial incluyendo fills aún no conciliados.

    `broker_fills`: órdenes ejecutadas de Alpaca (`filled_orders`). Solo cuentan
    las del agente cuyo id no está en `movements`.
    """
    known = {m["alpaca_order_id"] for m in movements if m.get("alpaca_order_id")}
    pending = [
        fill_to_movement(o) for o in broker_fills if is_agent_fill(o) and o["id"] not in known
    ]
    positions = {p["symbol"]: dict(p) for p in portfolio}
    for mv in pending:
        pos = apply_fill(positions.get(mv["symbol"]), mv["side"], mv["quantity"], mv["price"])
        positions[mv["symbol"]] = {"symbol": mv["symbol"], **pos}

    all_moves = [*movements, *pending]
    if all_moves:
        initial_capital, cash = book_from_movements(all_moves)
    else:
        cost = sum(float(p["quantity"]) * float(p["avg_price"]) for p in portfolio)
        initial_capital, cash = cost + CASH_USD, CASH_USD
    return {
        "positions": [p for p in positions.values() if float(p["quantity"]) > 0],
        "cash": cash,
        "initial_capital": initial_capital,
        "unsynced_fills": pending,
    }


def latest_session(quotes: dict[str, dict]) -> str | None:
    """Sesión (YYYY-MM-DD) más reciente entre las cotizaciones."""
    sessions = [q["session"] for q in quotes.values() if q.get("session")]
    return max(sessions) if sessions else None


def portfolio_view(
    positions: list[dict],
    quotes: dict[str, dict],
    *,
    cash: float,
    initial_capital: float | None,
    session_fills: list[dict] | tuple = (),
) -> dict:
    """Valuación en vivo: total, P&L del día, retorno acumulado y por posición.

    P&L del día = valor actual − valor al cierre anterior, reconstruyendo las
    cantidades y la caja de antes de los fills de la sesión (`session_fills`,
    filas tipo `movements`). Sin cotización un símbolo se valúa a costo
    (`stale=True`) y no aporta al P&L del día.
    """
    # Flujos de la sesión por símbolo: [acciones netas compradas, caja neta gastada].
    flows: dict[str, list[float]] = {}
    for f in session_fills:
        sign = 1.0 if f["side"] == "buy" else -1.0
        d = flows.setdefault(f["symbol"], [0.0, 0.0])
        d[0] += sign * float(f["quantity"])
        d[1] += sign * float(f["amount"])

    rows = []
    equity = 0.0
    prev_value = 0.0
    held = set()
    for p in positions:
        sym = p["symbol"]
        held.add(sym)
        qty = float(p["quantity"])
        avg = float(p["avg_price"])
        q = quotes.get(sym)
        price = float(q["price"]) if q else avg
        prev = float(q["prev_close"]) if q else price
        mv = qty * price
        equity += mv
        prev_value += (qty - flows.get(sym, [0.0, 0.0])[0]) * prev
        rows.append(
            {
                "symbol": sym,
                "quantity": qty,
                "avg_price": round(avg, 2),
                "price": round(price, 2),
                "change_pct": q["change_pct"] if q else None,
                "market_value": round(mv, 2),
                "unrealized_pnl": round((price - avg) * qty, 2),
                "unrealized_pct": round((price / avg - 1) * 100, 2) if avg else None,
                "stale": q is None,
            }
        )

    # Posiciones cerradas en la sesión: valían algo al cierre anterior.
    for sym, (net_qty, _) in flows.items():
        if sym in held or net_qty >= 0:
            continue
        q = quotes.get(sym)
        fills = [f for f in session_fills if f["symbol"] == sym]
        prev = float(q["prev_close"]) if q else float(fills[0]["price"])
        prev_value += -net_qty * prev

    total = equity + cash
    for r in rows:
        r["weight_pct"] = round(r["market_value"] / total * 100, 2) if total else 0.0
    rows.sort(key=lambda r: r["market_value"], reverse=True)
    prev_total = prev_value + cash + sum(d[1] for d in flows.values())
    day_pnl = total - prev_total
    return {
        "session": latest_session(quotes),
        "total_value": round(total, 2),
        "equity": round(equity, 2),
        "cash": round(cash, 2),
        "cash_pct": round(cash / total * 100, 2) if total else 0.0,
        "day_pnl": round(day_pnl, 2),
        "day_pct": round(day_pnl / prev_total * 100, 2) if prev_total else 0.0,
        "initial_capital": round(initial_capital, 2) if initial_capital else None,
        "cumulative_pct": (
            round((total / initial_capital - 1) * 100, 2) if initial_capital else None
        ),
        "positions": rows,
    }


def latest_decisions(decisions: list[dict]) -> list[dict]:
    """Última decisión por símbolo de la corrida (día UTC) más reciente.

    `decisions` viene ordenado por `created_at` descendente.
    """
    if not decisions:
        return []
    day = decisions[0]["created_at"][:10]
    seen: dict[str, dict] = {}
    for d in decisions:
        if d["created_at"][:10] != day:
            break
        seen.setdefault(d["symbol"], d)
    return sorted(seen.values(), key=lambda d: d["symbol"])


def session_fills(broker_fills: list[dict], session: str | None) -> list[dict]:
    """Fills del agente ejecutados en la sesión `session` (YYYY-MM-DD, UTC)."""
    if not session:
        return []
    return [
        fill_to_movement(o)
        for o in broker_fills
        if is_agent_fill(o) and (o.get("filled_at") or "")[:10] == session
    ]


# ── Reporte ────────────────────────────────────────────────────────────────


def report_text(
    view: dict,
    *,
    inception: str,
    benchmark_pct: float | None,
    spy: dict | None,
    decisions: list[dict],
    fills: list[dict],
    open_orders: list[dict],
    market: dict | None,
    movers: int = 5,
) -> str:
    """Reporte diario en texto plano (Telegram) a partir de las vistas."""
    lines = [
        f"📊 Reporte diario · {date_es(view.get('session'))} (sesión NYSE)",
        "",
        f"💼 Cartera: {money(view['total_value'])}",
        f"   Día: {signed_money(view['day_pnl'])} ({pct(view['day_pct'])})",
        f"   Desde el inicio ({date_es(inception)[4:]}): {pct(view.get('cumulative_pct'))}"
        f" · S&P 500 (SPY): {pct(benchmark_pct)}",
        f"   Caja: {money(view['cash'])} ({_num(view['cash_pct'], 1)}%)",
        "",
        "📈 Posiciones (precio · día · P&L no realizado)",
    ]
    for p in view["positions"]:
        lines.append(
            f"• {p['symbol']} {_num(p['quantity'], 0)} acc · US$ {_num(p['price'])} · "
            f"{pct(p['change_pct'])} · {signed_money(p['unrealized_pnl'])}"
            f" ({pct(p['unrealized_pct'])})"
        )

    lines.append("")
    if decisions:
        day = decisions[0]["created_at"][:10]
        parts = [
            f"{d['symbol']} {ACTION_ES.get(d['action'], d['action'].upper())}"
            f" {_num(float(d['confidence'] or 0), 0)}%"
            for d in decisions
        ]
        lines.append(f"🤖 Decisiones IA ({date_es(day)[4:]}): " + " · ".join(parts))
    else:
        lines.append("🤖 Decisiones IA: sin registros")

    if fills:
        lines.append(
            "🧾 Ejecuciones de la sesión: "
            + " · ".join(
                f"{SIDE_ES.get(f['side'], f['side'])} {_num(f['quantity'], 0)} {f['symbol']}"
                f" @ US$ {_num(f['price'])}"
                for f in fills
            )
        )
    else:
        lines.append("🧾 Ejecuciones de la sesión: ninguna")
    if open_orders:
        lines.append(
            "⏳ Órdenes pendientes: "
            + " · ".join(
                f"{SIDE_ES.get(o.get('side'), o.get('side'))} {o.get('qty')} {o.get('symbol')}"
                for o in open_orders
            )
        )

    if market:
        lines.append("")
        head = "🌎 S&P 500"
        if spy:
            head += f" (SPY {pct(spy['change_pct'])})"
        lines.append(f"{head}: ▲ {market['advancers']} suben · ▼ {market['decliners']} bajan")
        g = market["top_gainers"][:movers]
        lo = market["top_losers"][:movers]
        if g:
            lines.append(
                "   Alzas: " + " · ".join(f"{r['symbol']} {pct(r['change_pct'], 1)}" for r in g)
            )
        if lo:
            lines.append(
                "   Bajas: " + " · ".join(f"{r['symbol']} {pct(r['change_pct'], 1)}" for r in lo)
            )

    lines += ["", "Paper trading (Alpaca) · precios feed IEX · no es asesoría financiera."]
    return "\n".join(lines)
