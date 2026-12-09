"""Guard de corrida diaria (app/pipeline/daily_guard.py)."""

from datetime import UTC, date, datetime

from app.pipeline.daily_guard import already_ran_today, session_day, session_start_utc


def test_session_start_es_medianoche_de_nueva_york():
    # Diciembre: EST (UTC-5) → 00:00 ET = 05:00 UTC
    assert session_start_utc(date(2026, 12, 3)) == "2026-12-03T05:00:00+00:00"
    # Julio: EDT (UTC-4) → 00:00 ET = 04:00 UTC
    assert session_start_utc(date(2026, 7, 1)) == "2026-07-01T04:00:00+00:00"


def test_corrida_retrasada_pasada_medianoche_utc_es_de_la_sesion_anterior():
    # Caso real: el ciclo del lunes 7-dic terminó a las 00:39 UTC del 8-dic
    # (19:39 ET del 7): sigue siendo la sesión del 7 y no consume la del 8.
    assert session_day(datetime(2026, 12, 8, 0, 39, tzinfo=UTC)) == date(2026, 12, 7)
    # El cron normal del día siguiente (11:17 UTC = 06:17 ET) ya es sesión del 8.
    assert session_day(datetime(2026, 12, 8, 11, 17, tzinfo=UTC)) == date(2026, 12, 8)
    # Las filas del 7 (00:39 UTC del 8) quedan antes del inicio de la sesión del 8.
    assert "2026-12-08T00:39:00+00:00" < session_start_utc(date(2026, 12, 8))


def test_already_ran_today_consulta_desde_inicio_de_sesion():
    calls = []

    def counter(table, column, since):
        calls.append((table, column, since))
        return 24

    n = already_ran_today("ml_predictions", "predicted_at", day=date(2026, 12, 3), counter=counter)
    assert n == 24
    assert calls == [("ml_predictions", "predicted_at", "2026-12-03T05:00:00+00:00")]


def test_already_ran_today_cero_si_no_hay_filas():
    n = already_ran_today("ai_decisions", "created_at", day=date(2026, 12, 3), counter=lambda *a: 0)
    assert n == 0
