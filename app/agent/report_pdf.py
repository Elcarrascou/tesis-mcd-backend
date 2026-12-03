"""Reporte diario en PDF (para enviar por Telegram como documento).

Lógica PURA: recibe las mismas vistas que `briefing.report_text` (más la
serie de `performance`) y devuelve los bytes del PDF. Sin red ni Supabase.

Usa las fuentes core de fpdf2 (Helvetica, codificación windows-1252): no hay
emojis ni flechas; los textos externos (fundamentos del LLM, nombres) se
sanean con `_t`.
"""

from __future__ import annotations

from datetime import datetime

from fpdf import FPDF, FontFace
from fpdf.enums import TableCellFillMode, XPos, YPos

from app.agent.briefing import ACTION_ES, SIDE_ES, _num, date_es, money, pct, signed_money

# Paleta (RGB)
NAVY = (15, 23, 42)
SLATE = (71, 85, 105)
MUTED = (100, 116, 139)
LIGHT = (241, 245, 249)
BORDER = (203, 213, 225)
ACCENT = (37, 99, 235)
GREEN = (22, 163, 74)
RED = (220, 38, 38)
BENCH = (234, 88, 12)
SERIES = [
    (37, 99, 235),
    (16, 185, 129),
    (234, 179, 8),
    (168, 85, 247),
    (236, 72, 153),
    (14, 165, 233),
    (249, 115, 22),
    (132, 204, 22),
    (99, 102, 241),
    (20, 184, 166),
]
CASH = (148, 163, 184)

DISCLAIMER = "Paper trading (Alpaca) · precios feed IEX · no es asesoría financiera."
_MAX_RATIONALE = 320


def _t(s: object) -> str:
    """Texto apto para la fuente core (cp1252): descarta lo no representable."""
    return str(s).encode("cp1252", "ignore").decode("cp1252")


def _tone(x: float | None) -> tuple[int, int, int]:
    if x is None or x == 0:
        return SLATE
    return GREEN if x > 0 else RED


def _short(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


class _Report(FPDF):
    def __init__(self, footer_note: str) -> None:
        super().__init__(orientation="P", unit="mm", format="A4")
        self.core_fonts_encoding = "windows-1252"
        self.footer_note = footer_note
        self.set_margins(12, 12, 12)
        self.set_auto_page_break(auto=True, margin=16)

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Helvetica", size=7)
        self.set_text_color(*MUTED)
        self.cell(0, 4, _t(self.footer_note), align="L")
        self.set_x(self.l_margin)
        self.cell(0, 4, f"Página {self.page_no()} de {{nb}}", align="R")

    # ── helpers de layout ──────────────────────────────────────────────

    @property
    def content_w(self) -> float:
        return self.w - self.l_margin - self.r_margin

    def ensure(self, h: float) -> None:
        """Salta de página si no caben `h` mm (para gráficos dibujados a mano)."""
        if self.get_y() + h > self.page_break_trigger:
            self.add_page()

    def section(self, title: str, note: str | None = None) -> None:
        self.ensure(22)
        self.ln(3)
        y = self.get_y()
        self.set_fill_color(*ACCENT)
        self.rect(self.l_margin, y + 0.8, 1.2, 4.4, style="F")
        self.set_x(self.l_margin + 3)
        self.set_font("Helvetica", "B", 11)
        self.set_text_color(*NAVY)
        self.cell(0, 6, _t(title), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        if note:
            self.set_font("Helvetica", size=8)
            self.set_text_color(*MUTED)
            self.multi_cell(0, 4, _t(note), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(1.5)

    def text_line(self, text: str, size: float = 9, color=SLATE, style: str = "") -> None:
        self.set_font("Helvetica", style, size)
        self.set_text_color(*color)
        self.multi_cell(0, 4.6, _t(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)


# ── Bloques ────────────────────────────────────────────────────────────────


def _header(pdf: _Report, session: str | None, as_of: str | None) -> None:
    pdf.set_fill_color(*NAVY)
    pdf.rect(0, 0, pdf.w, 30, style="F")
    pdf.set_xy(pdf.l_margin, 8)
    pdf.set_font("Helvetica", "B", 17)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(0, 8, "Reporte diario de cartera", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", size=9)
    pdf.set_text_color(203, 213, 225)
    pdf.cell(
        0,
        5,
        _t(f"Portafolio gestionado por IA · Tesis MCD USACH · sesión NYSE {date_es(session)}"),
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )
    if as_of:
        pdf.cell(0, 5, _t(f"Generado: {as_of}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_y(36)


def _kpis(pdf: _Report, view: dict, benchmark_pct: float | None, inception: str) -> None:
    cum = view.get("cumulative_pct")
    tiles = [
        ("Valor total", money(view["total_value"]), f"Invertido {money(view['equity'])}", SLATE),
        (
            "Resultado del día",
            signed_money(view["day_pnl"]),
            pct(view["day_pct"]),
            _tone(view["day_pnl"]),
        ),
        (
            f"Desde el inicio ({date_es(inception)[4:]})",
            pct(cum),
            f"S&P 500 (SPY) {pct(benchmark_pct)}",
            _tone(cum),
        ),
        ("Caja", money(view["cash"]), f"{_num(view['cash_pct'], 1)}% de la cartera", SLATE),
    ]
    gap = 4
    w = (pdf.content_w - gap * (len(tiles) - 1)) / len(tiles)
    h = 21
    y = pdf.get_y()
    for i, (label, value, sub, tone) in enumerate(tiles):
        x = pdf.l_margin + i * (w + gap)
        pdf.set_fill_color(*LIGHT)
        pdf.set_draw_color(*BORDER)
        pdf.rect(x, y, w, h, style="DF")
        pdf.set_xy(x + 3, y + 2.5)
        pdf.set_font("Helvetica", size=7.5)
        pdf.set_text_color(*MUTED)
        pdf.cell(w - 6, 4, _t(label))
        pdf.set_xy(x + 3, y + 7.5)
        pdf.set_font("Helvetica", "B", 12.5)
        pdf.set_text_color(*(tone if tone != SLATE else NAVY))
        pdf.cell(w - 6, 6, _t(value))
        pdf.set_xy(x + 3, y + 14.5)
        pdf.set_font("Helvetica", size=7.5)
        pdf.set_text_color(*tone)
        pdf.cell(w - 6, 4, _t(sub))
    pdf.set_y(y + h + 2)


def _table(pdf: _Report, size: float, **kw):
    """`pdf.table` con el estilo del reporte. El estilo base de fpdf2 hereda el
    color de relleno vigente, así que se fija en blanco antes."""
    pdf.set_font("Helvetica", size=size)
    pdf.set_text_color(*NAVY)
    pdf.set_fill_color(255, 255, 255)
    return pdf.table(**kw, **_table_style())


def _table_style() -> dict:
    return {
        "headings_style": FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=NAVY),
        "cell_fill_color": LIGHT,
        "cell_fill_mode": TableCellFillMode.ROWS,
        "borders_layout": "NONE",
        "line_height": 5.2,
        "padding": (0.8, 1.2, 0.8, 1.2),
    }


def _positions(pdf: _Report, view: dict) -> None:
    pdf.section("Posiciones", "Precios en vivo; P&L no realizado contra el costo promedio.")
    if not view["positions"]:
        pdf.text_line("Sin posiciones abiertas (cartera 100% en caja).")
        return
    heads = (
        "Símbolo", "Acciones", "Costo prom.", "Precio", "Día", "Valor", "Peso", "P&L no realizado",
    )
    widths = (18, 18, 24, 22, 17, 29, 16, 42)
    aligns = ("LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "RIGHT")
    with _table(pdf, 8.5, col_widths=widths, text_align=aligns) as table:
        row = table.row()
        for h in heads:
            row.cell(_t(h))
        for p in view["positions"]:
            row = table.row()
            sym = _t(p["symbol"] + (" *" if p.get("stale") else ""))
            row.cell(sym, style=FontFace(emphasis="BOLD"))
            row.cell(_num(p["quantity"], 0))
            row.cell(_num(p["avg_price"]))
            row.cell(_num(p["price"]))
            row.cell(_t(pct(p["change_pct"])), style=FontFace(color=_tone(p["change_pct"])))
            row.cell(_t(money(p["market_value"])))
            row.cell(_t(f"{_num(p.get('weight_pct', 0), 1)}%"))
            row.cell(
                _t(f"{signed_money(p['unrealized_pnl'])} ({pct(p['unrealized_pct'], 1)})"),
                style=FontFace(color=_tone(p["unrealized_pnl"])),
            )
    if any(p.get("stale") for p in view["positions"]):
        pdf.text_line("* sin cotización: valuada a costo.", size=7, color=MUTED)
    _composition(pdf, view)


def _composition(pdf: _Report, view: dict) -> None:
    """Barra apilada de pesos (posiciones + caja) con leyenda."""
    parts = [(p["symbol"], p.get("weight_pct", 0.0)) for p in view["positions"]]
    parts.append(("Caja", view.get("cash_pct", 0.0)))
    total = sum(max(w, 0.0) for _, w in parts) or 1.0
    pdf.ensure(22)
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_text_color(*SLATE)
    pdf.cell(0, 4, _t("Composición de la cartera"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    y = pdf.get_y() + 1
    x = pdf.l_margin
    colors = []
    for i, (sym, w) in enumerate(parts):
        color = CASH if sym == "Caja" else SERIES[i % len(SERIES)]
        colors.append(color)
        seg = pdf.content_w * max(w, 0.0) / total
        if seg <= 0:
            continue
        pdf.set_fill_color(*color)
        pdf.rect(x, y, seg, 6, style="F")
        x += seg
    # Leyenda
    pdf.set_xy(pdf.l_margin, y + 8)
    pdf.set_font("Helvetica", size=7.5)
    for (sym, w), color in zip(parts, colors, strict=True):
        label = _t(f"{sym} {_num(w, 1)}%")
        need = 4 + pdf.get_string_width(label) + 5
        if pdf.get_x() + need > pdf.l_margin + pdf.content_w:
            pdf.ln(4.5)
        pdf.set_fill_color(*color)
        pdf.rect(pdf.get_x(), pdf.get_y() + 1, 2.6, 2.6, style="F")
        pdf.set_x(pdf.get_x() + 3.6)
        pdf.set_text_color(*SLATE)
        pdf.cell(pdf.get_string_width(label) + 5, 4.5, label)
    pdf.ln(6)


def _evolution(pdf: _Report, performance: list[dict]) -> None:
    """Retorno acumulado de la cartera vs SPY desde el inicio (línea)."""
    pts = [
        (
            r["snapshot_date"],
            float(r["cumulative_return_pct"]),
            None if r.get("benchmark_return_pct") is None else float(r["benchmark_return_pct"]),
        )
        for r in performance
        if r.get("cumulative_return_pct") is not None
    ]
    if len(pts) < 2:
        return
    pdf.section(
        "Evolución desde el inicio", "Retorno acumulado (%) de la cartera vs S&P 500 (SPY)."
    )
    h, label_w = 48, 14
    pdf.ensure(h + 12)
    x0 = pdf.l_margin + label_w
    w = pdf.content_w - label_w
    y0 = pdf.get_y()
    vals = [p[1] for p in pts] + [p[2] for p in pts if p[2] is not None] + [0.0]
    lo, hi = min(vals), max(vals)
    pad = max((hi - lo) * 0.15, 0.25)
    lo, hi = lo - pad, hi + pad

    def py(v: float) -> float:
        return y0 + h - (v - lo) / (hi - lo) * h

    def px(i: int) -> float:
        return x0 + w * i / (len(pts) - 1)

    # Grilla
    pdf.set_font("Helvetica", size=6.5)
    pdf.set_line_width(0.15)
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        yy = py(v)
        pdf.set_draw_color(*BORDER)
        pdf.line(x0, yy, x0 + w, yy)
        pdf.set_text_color(*MUTED)
        pdf.set_xy(pdf.l_margin, yy - 2)
        pdf.cell(label_w - 1.5, 4, _t(pct(v, 1)), align="R")
    pdf.set_draw_color(*SLATE)
    pdf.set_line_width(0.3)
    pdf.line(x0, py(0), x0 + w, py(0))

    def draw(values: list[tuple[int, float]], color: tuple[int, int, int]) -> None:
        if not values:
            return
        pdf.set_draw_color(*color)
        pdf.set_fill_color(*color)
        pdf.set_line_width(0.6)
        pdf.polyline([(px(i), py(v)) for i, v in values])
        for i, v in values:
            pdf.circle(x=px(i), y=py(v), radius=0.8, style="F")

    draw([(i, p[2]) for i, p in enumerate(pts) if p[2] is not None], BENCH)
    draw([(i, p[1]) for i, p in enumerate(pts)], ACCENT)

    # Eje X: primera, última y algunas intermedias
    pdf.set_text_color(*MUTED)
    step = max(1, len(pts) // 6)
    idx = sorted({0, len(pts) - 1, *range(0, len(pts), step)})
    for i in idx:
        d = pts[i][0]
        label = f"{d[8:10]}-{d[5:7]}"
        pdf.set_xy(px(i) - 8, y0 + h + 1)
        pdf.cell(16, 3.5, label, align="C")
    # Leyenda
    pdf.set_xy(x0, y0 + h + 5.5)
    pdf.set_font("Helvetica", size=7.5)
    for name, color in (("Cartera IA", ACCENT), ("S&P 500 (SPY)", BENCH)):
        pdf.set_fill_color(*color)
        pdf.rect(pdf.get_x(), pdf.get_y() + 1.6, 5, 1.2, style="F")
        pdf.set_x(pdf.get_x() + 6.5)
        pdf.set_text_color(*SLATE)
        pdf.cell(pdf.get_string_width(name) + 6, 4.5, name)
    pdf.set_y(y0 + h + 12)


def _decisions(pdf: _Report, decisions: list[dict]) -> None:
    if not decisions:
        pdf.section("Decisiones del agente IA")
        pdf.text_line("Sin registros.")
        return
    day = decisions[0]["created_at"][:10]
    pdf.section(
        f"Decisiones del agente IA ({date_es(day)[4:]})",
        "Última decisión por símbolo; confianza del modelo y fundamento resumido.",
    )
    action_color = {"buy": GREEN, "sell": RED}
    with _table(
        pdf, 8, col_widths=(17, 25, 15, 129), text_align=("LEFT", "LEFT", "RIGHT", "LEFT")
    ) as table:
        row = table.row()
        for h in ("Símbolo", "Acción", "Conf.", "Fundamento"):
            row.cell(_t(h))
        for d in decisions:
            row = table.row()
            row.cell(_t(d["symbol"]), style=FontFace(emphasis="BOLD"))
            row.cell(
                _t(ACTION_ES.get(d["action"], str(d["action"]).upper())),
                style=FontFace(emphasis="BOLD", color=action_color.get(d["action"], SLATE)),
            )
            row.cell(f"{_num(float(d.get('confidence') or 0), 0)}%")
            row.cell(_t(_short(d.get("rationale") or "-", _MAX_RATIONALE)))


def _executions(pdf: _Report, fills: list[dict], open_orders: list[dict]) -> None:
    pdf.section("Ejecuciones de la sesión")
    if not fills:
        pdf.text_line("Ninguna orden ejecutada en la sesión.")
    else:
        with _table(
            pdf,
            8.5,
            col_widths=(26, 24, 26, 34, 40, 36),
            text_align=("LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"),
        ) as table:
            row = table.row()
            for h in ("Operación", "Símbolo", "Cantidad", "Precio", "Monto", "Hora (UTC)"):
                row.cell(_t(h))
            for f in fills:
                row = table.row()
                row.cell(
                    _t(SIDE_ES.get(f["side"], f["side"])),
                    style=FontFace(emphasis="BOLD", color=GREEN if f["side"] == "buy" else RED),
                )
                row.cell(_t(f["symbol"]))
                row.cell(_num(f["quantity"], 0))
                row.cell(_t(f"US$ {_num(f['price'])}"))
                row.cell(_t(money(f["amount"])))
                row.cell(_t((f.get("executed_at") or "")[11:16] or "-"))
    if open_orders:
        pdf.ln(1)
        pdf.text_line(
            "Órdenes pendientes: "
            + " · ".join(
                f"{SIDE_ES.get(o.get('side'), o.get('side'))} {o.get('qty')} {o.get('symbol')}"
                for o in open_orders
            ),
            size=8.5,
        )


def _market(pdf: _Report, market: dict, spy: dict | None, movers: int) -> None:
    note = f"{market.get('covered', 0)} acciones con cotización en la sesión."
    pdf.section("Mercado: S&P 500", note)
    head = f"{market['advancers']} suben · {market['decliners']} bajan"
    if market.get("unchanged"):
        head += f" · {market['unchanged']} sin cambio"
    if spy:
        head = f"SPY {pct(spy['change_pct'])} · " + head
    pdf.text_line(head, size=9.5, color=NAVY, style="B")
    pdf.ln(1)

    gainers = market.get("top_gainers", [])[:movers]
    losers = market.get("top_losers", [])[:movers]
    if gainers or losers:
        gap = 6
        col = (pdf.content_w - gap) / 2
        widths = (16, col - 16 - 18, 18)
        n = max(len(gainers), len(losers))
        pdf.ensure(6 + 5 * n)
        y = pdf.get_y()
        for k, (title, rows, color) in enumerate(
            (("Mayores alzas", gainers, GREEN), ("Mayores bajas", losers, RED))
        ):
            x = pdf.l_margin + k * (col + gap)
            pdf.set_xy(x, y)
            pdf.set_fill_color(*NAVY)
            pdf.set_text_color(255, 255, 255)
            pdf.set_font("Helvetica", "B", 8.5)
            pdf.cell(col, 5.5, _t(title), fill=True, new_x=XPos.LEFT, new_y=YPos.NEXT)
            pdf.set_font("Helvetica", size=8)
            for i, r in enumerate(rows):
                pdf.set_x(x)
                fill = i % 2 == 0
                pdf.set_fill_color(*LIGHT)
                pdf.set_text_color(*NAVY)
                pdf.cell(widths[0], 5, _t(r["symbol"]), fill=fill)
                pdf.set_text_color(*SLATE)
                pdf.cell(widths[1], 5, _t(_short(r.get("name") or "", 34)), fill=fill)
                pdf.set_text_color(*color)
                pdf.cell(
                    widths[2], 5, _t(pct(r["change_pct"], 1)), fill=fill, align="R",
                    new_x=XPos.LEFT, new_y=YPos.NEXT,
                )
                pdf.set_x(x)
        pdf.set_y(y + 5.5 + 5 * n + 2)

    sectors = market.get("sectors") or []
    if sectors:
        pdf.ensure(8 + 5 * len(sectors))
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 8)
        pdf.set_text_color(*SLATE)
        pdf.cell(0, 4, "Variación promedio por sector", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(1)
        label_w, val_w = 58, 18
        bar_x = pdf.l_margin + label_w + val_w + 4
        bar_w = pdf.content_w - label_w - val_w - 4
        mid = bar_x + bar_w / 2
        scale = max(abs(s["avg_change_pct"]) for s in sectors) or 1.0
        pdf.set_font("Helvetica", size=8)
        for s in sectors:
            y = pdf.get_y()
            v = s["avg_change_pct"]
            pdf.set_text_color(*NAVY)
            pdf.cell(label_w, 4.6, _t(f"{s['sector']} ({s['count']})"))
            pdf.set_text_color(*_tone(v))
            pdf.cell(val_w, 4.6, _t(pct(v)), align="R")
            seg = (bar_w / 2 - 2) * abs(v) / scale
            pdf.set_fill_color(*_tone(v))
            if v >= 0:
                pdf.rect(mid, y + 1, seg, 2.8, style="F")
            else:
                pdf.rect(mid - seg, y + 1, seg, 2.8, style="F")
            pdf.ln(4.6)
        top = pdf.get_y() - 4.6 * len(sectors)
        pdf.set_draw_color(*SLATE)
        pdf.set_line_width(0.2)
        pdf.line(mid, top, mid, pdf.get_y())


# ── API ────────────────────────────────────────────────────────────────────


def report_pdf(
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
    performance: list[dict] | None = None,
    as_of: str | None = None,
) -> bytes:
    """PDF del reporte diario. `performance`: filas de `performance` en orden
    cronológico (snapshot_date, cumulative_return_pct, benchmark_return_pct)."""
    pdf = _Report(DISCLAIMER)
    pdf.set_title(f"Reporte diario de cartera {view.get('session') or ''}".strip())
    pdf.set_author("Agente IA - Tesis MCD USACH")
    pdf.set_creation_date(datetime.now().astimezone())
    pdf.add_page()
    _header(pdf, view.get("session"), as_of)
    _kpis(pdf, view, benchmark_pct, inception)
    _positions(pdf, view)
    _evolution(pdf, performance or [])
    _decisions(pdf, decisions)
    _executions(pdf, fills, open_orders)
    if market:
        _market(pdf, market, spy, movers)
    return bytes(pdf.output())
