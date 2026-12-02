"""Chequeo de salud de integraciones (solo lectura, sin efectos secundarios).

Valida que cada credencial/servicio del que dependen los crons responda, SIN
escribir en Supabase ni enviar órdenes:

- supabase:  lee portfolio y la última fila de performance.
- alpaca:    cuenta paper (estado, bloqueos), reloj del mercado, órdenes
             abiertas y cuadratura libro (portfolio) vs posiciones del broker.
- anthropic: una llamada mínima al modelo configurado (el router LLM cae en
             silencio a rule-based; aquí la falla se reporta explícitamente).
- api:       GET /health del backend desplegado (Railway).

Nunca imprime valores de credenciales. Código de salida 1 si algún chequeo
falla (o, con `--strict`, si alguno se omite por falta de configuración).

Uso:
    python -m app.pipeline.healthcheck
    python -m app.pipeline.healthcheck --strict --only alpaca anthropic
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app.config import get_settings

DEFAULT_API_URL = "https://tesis-mcd-backend-production.up.railway.app"

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"


@dataclass
class Check:
    name: str
    status: str
    detail: str


def _http_error(e: Exception) -> str:
    """Describe un error HTTP sin exponer headers (las keys viajan en headers)."""
    if isinstance(e, httpx.HTTPStatusError):
        kind = ""
        try:
            body = e.response.json()
            err = body.get("error") if isinstance(body, dict) else None
            kind = (err.get("type") if isinstance(err, dict) else None) or body.get("message", "")
        except Exception:  # noqa: BLE001
            pass
        return f"HTTP {e.response.status_code} {kind}".strip()
    return type(e).__name__


def book_vs_broker(book: dict[str, float], broker: dict[str, float]) -> list[str]:
    """Diferencias de cantidad entre el libro (Supabase) y la cuenta paper."""
    diffs = []
    for sym in sorted(set(book) | set(broker)):
        b, k = book.get(sym, 0.0), broker.get(sym, 0.0)
        if abs(b - k) > 1e-6:
            diffs.append(f"{sym} libro={b:g} broker={k:g}")
    return diffs


def check_supabase() -> Check:
    s = get_settings()
    if not (s.supabase_url and s.supabase_service_role_key):
        return Check("supabase", SKIP, "faltan SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY")
    from app.db.supabase_client import get_last_performance, get_portfolio

    try:
        pf = get_portfolio()
        last = get_last_performance()
    except Exception as e:  # noqa: BLE001
        return Check("supabase", FAIL, _http_error(e))
    snap = last["snapshot_date"] if last else "sin filas"
    return Check("supabase", OK, f"{len(pf)} posiciones; último snapshot {snap}")


def check_alpaca() -> Check:
    from app.agent.broker import AlpacaPaperBroker, BrokerNotConfigured

    try:
        broker = AlpacaPaperBroker.from_settings()
    except BrokerNotConfigured as e:
        return Check("alpaca", SKIP, str(e))
    try:
        acct = broker.account()
        clock = broker.clock()
        held = broker.positions()
        n_open = len(broker.open_orders())
    except Exception as e:  # noqa: BLE001
        return Check("alpaca", FAIL, _http_error(e))

    if acct.get("status") != "ACTIVE" or acct.get("trading_blocked") or acct.get(
        "account_blocked"
    ):
        return Check(
            "alpaca",
            FAIL,
            f"cuenta status={acct.get('status')} trading_blocked={acct.get('trading_blocked')}",
        )
    market = "abierto" if clock.get("is_open") else f"cerrado (abre {clock.get('next_open')})"
    detail = (
        f"paper ACTIVE; equity {float(acct.get('equity', 0)):,.2f} "
        f"cash {float(acct.get('cash', 0)):,.2f}; {len(held)} posiciones; "
        f"{n_open} órdenes abiertas; mercado {market}"
    )

    s = get_settings()
    if s.supabase_url and s.supabase_service_role_key:
        from app.db.supabase_client import get_portfolio

        try:
            book = {p["symbol"]: float(p["quantity"]) for p in get_portfolio()}
        except Exception as e:  # noqa: BLE001
            return Check("alpaca", WARN, f"{detail}; sin cuadratura ({_http_error(e)})")
        diffs = book_vs_broker(book, held)
        if diffs:
            return Check("alpaca", WARN, f"{detail}; descuadre: {', '.join(diffs)}")
        detail += "; libro = broker"
    return Check("alpaca", OK, detail)


def check_anthropic() -> Check:
    s = get_settings()
    if not s.anthropic_api_key:
        return Check("anthropic", SKIP, "falta ANTHROPIC_API_KEY (decide usa rule-based)")
    from app.agent.llm_router import _anthropic

    model = s.anthropic_model
    try:
        text = _anthropic("Responde solo con la palabra OK.", s.anthropic_api_key, model)
    except Exception as e:  # noqa: BLE001
        return Check("anthropic", FAIL, f"modelo {s.anthropic_model}: {_http_error(e)}")
    if not text:
        return Check("anthropic", FAIL, f"modelo {s.anthropic_model}: respuesta vacía")
    return Check("anthropic", OK, f"modelo {s.anthropic_model} responde")


def check_api(url: str) -> Check:
    try:
        r = httpx.get(f"{url.rstrip('/')}/health", timeout=20.0)
        r.raise_for_status()
    except Exception as e:  # noqa: BLE001
        return Check("api", FAIL, f"{url}/health: {_http_error(e)}")
    return Check("api", OK, f"{url}/health {r.status_code}")


def exit_code(results: list[Check], *, strict: bool) -> int:
    """1 si algún chequeo falla (o se omite con `strict`); 0 si no."""
    bad = {FAIL, SKIP} if strict else {FAIL}
    return 1 if any(c.status in bad for c in results) else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Chequeo de integraciones (solo lectura)")
    names = ["supabase", "alpaca", "anthropic", "api"]
    parser.add_argument("--only", nargs="*", choices=names, default=names)
    parser.add_argument("--api-url", default=DEFAULT_API_URL)
    parser.add_argument("--strict", action="store_true", help="omitido cuenta como falla")
    args = parser.parse_args()

    checks: dict[str, Callable[[], Check]] = {
        "supabase": check_supabase,
        "alpaca": check_alpaca,
        "anthropic": check_anthropic,
        "api": lambda: check_api(args.api_url),
    }
    results = [checks[n]() for n in names if n in args.only]
    for c in results:
        print(f"[{c.status.upper():4}] {c.name:9} {c.detail}")
    raise SystemExit(exit_code(results, strict=args.strict))


if __name__ == "__main__":
    main()
