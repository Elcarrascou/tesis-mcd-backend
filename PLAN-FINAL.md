# PLAN FINAL — Tesis MCD USACH · Cierre 100% operativo + presentable a comisión

> Documento **vivo**. Se actualiza a medida que avanzamos: marcar `[x]` lo hecho,
> anotar fecha/commit en "Bitácora". Persiste entre instancias de chat (está en el
> repo backend, rama `main`). Complemento técnico-histórico: ver `HANDOFF.md`.
>
> Última actualización: 2026-06-15. Autor: Daniel Carrasco U. (dacarrascu@gmail.com).

---

## 0. Cómo usar este documento

- Cada tarea tiene checkbox `[ ]`. Al completarla → `[x]` + commit del cambio.
- Campos de cada fase: **Objetivo · Tareas · Archivos · Pasos manuales (usuario) ·
  Criterio de aceptación · Costo**.
- Las decisiones pendientes están en §2 (Decisiones abiertas). Resolverlas desbloquea
  el alcance exacto.
- Triggers de servicios de pago: §7 (Supabase Pro) y §8 (OpenClaw en Hostinger).

---

## 1. Estado actual (línea base)

**✅ COMPLETO y en producción (Fases A→F):**
- **Backend** FastAPI live en **https://tesis-mcd-backend-production.up.railway.app**
  (Railway). 4 modelos ML reales (LSTM/XGBoost/Prophet/Random Forest), endpoint
  `GET /predict/{symbol}`, `/health`. CI GitHub Actions (ruff + pytest, 24 tests).
  Cron diario `predict --write` → `ml_predictions`.
- **Web** live en **https://tesis-mcd-usach.vercel.app** (Vercel). Sitio marketing +
  Portal autenticado (6 páginas) + `StockAnalyzer` consume `/predict` real vía
  `VITE_API_URL`. Página Evaluación lee `model_metrics`.
- **Datos Supabase** (proyecto `PT_MCD_USACH_DCU`, id `xzedmtnouzarsslyglbe`, free):
  - `ml_predictions`: 96 filas, 6 símbolos, frescas (cron diario).
  - `model_metrics`: 92 filas, 8 símbolos — backtest walk-forward COMPLETO (4 modelos
    + benchmarks ECH/^DJI + estrategia long-only).
  - `ai_decisions`: 11 (6 reales `rule-based` + 5 demo).
  - `portfolio`(6) / `performance`(30d) / `movements`(7): **seed estático**, último
    2026-05-31, sin refresco automático.

**⚠️ Huecos para el cierre (lo que cubre este plan):**
1. Documentos comisión (anteproyecto PDF + láminas) = placeholders. **Bloqueante.**
2. ~~Datos operacionales congelados/incoherentes~~ → **G4 ✅** re-seed con precios
   reales Yahoo (NVDA pre-split corregido, performance backfilled desde inception).
3. ~~Agente sin LLM~~ → **H1 ✅** rationale con Claude Haiku 4.5 (`engine=anthropic`).
4. ~~`decide --write` sin cron~~ → **G1 ✅** `decide-cron.yml` diario.
5. ~~Ejecución = stub~~ → **I1 ✅ (código)** órdenes a Alpaca **paper** + conciliación de fills;
   inerte hasta que el autor cree las API keys paper (ver I1).
6. ~~AUC ROC multiclase pendiente~~ → **H2 ✅** métrica `auc` en `model_metrics` + página Evaluación.

---

## 2. Decisiones abiertas (resolver para fijar alcance)

| # | Decisión | Opciones | Resuelto |
|---|---|---|---|
| D1 | Por dónde arrancar | J docs / G frescura / H agente / todo en orden | ⏳ |
| D2 | Alpaca paper trading (gratis) | Sí / No | ⏳ |
| D3 | Rationale LLM | Claude API (pago bajo) / Ollama (gratis) / rule-based | ✅ Claude API (Haiku 4.5) |
| D4 | Autoría documentos | Yo redacto borrador / esqueleto+tú rellenas / tú los provees | ⏳ |
| D5 | Supabase Pro | Cuándo (ver §7) | ✅ Pagado 2026-12-02 |
| D6 | OpenClaw en Hostinger | Cuándo / si va (ver §8) | ⏳ |

---

## 3. Tablero de fases

| Fase | Objetivo | Prioridad | Costo | Estado |
|---|---|---|---|---|
| **G** | Frescura de datos operacionales | ALTA | Gratis | 🟡 G1+G2 ✅ (G3 opcional) |
| **H** | Riqueza del agente IA (LLM + AUC) | ALTA (académica) | H1 pago bajo, resto gratis | ✅ H1+H2+H3 |
| **I** | Ejecución paper trading (Alpaca) | MEDIA | Gratis | ⏳ |
| **J** | Documentos para comisión | **MÁXIMA (bloqueante)** | Gratis | ⏳ |
| **K** | Pulido y QA final | MEDIA | Gratis | ⏳ |

**Orden recomendado:** J ‖ G (paralelo) → H → I → K. Todo gratis salvo H1 (Claude API ~centavos).

---

## 4. Fases detalladas

### Fase G — Frescura de datos operacionales `[ALTA · gratis]`
**Objetivo:** que el portal nunca se vea congelado ante la comisión.

- [x] **G1 · Cron `decide --write` diario.** Nuevo `.github/workflows/decide-cron.yml`
  (espeja `predict-cron.yml`): `python -m app.pipeline.decide --engine rule-based --write`
  a las 11:10 UTC (10 min tras el predict-cron). Engine `rule-based` (determinista,
  gratis, sin host LLM) hasta resolver D3/H1.
  - Archivos: `.github/workflows/decide-cron.yml`.
  - Aceptación: ✅ `ai_decisions` recibe 6 filas nuevas (verificado corriendo el comando del cron).
- [x] **G2 · Snapshot operacional diario.** Nuevo `app/pipeline/snapshot.py`:
  - Recalcula `portfolio.current_price/market_value/unrealized_pnl/weight_pct` con
    precios Yahoo (`app/data/yahoo.py`).
  - Inserta fila diaria en `performance` (total_value, daily_return_pct,
    cumulative_return_pct, benchmark_return_pct vs ECH/^DJI).
  - CLI `python -m app.pipeline.snapshot --write` + cron.
  - Archivos: `app/pipeline/snapshot.py`, `app/db/supabase_client.py` (`get_portfolio`,
    `upsert_portfolio`, `get_last_performance`, `upsert_performance`),
    `.github/workflows/snapshot-cron.yml` (11:20 UTC), `tests/test_snapshot.py` (7 tests).
  - Modelo: posiciones = fuente de verdad (no se tocan); se recalcula valuación con
    precio Yahoo + caja fija `CASH_USD=5000`. total_value = equity + caja; retorno
    acum vs capital inicial (costo+caja); retorno diario vs última fila; benchmark = ECH
    desde `INCEPTION_DATE=2026-01-02`. `build_snapshot` es función pura (testeable).
  - Aceptación: ✅ `performance` tiene fila 2026-06-15 (total 52783.18, cum +20.55%,
    bench ECH +2.80%); portfolio.updated_at = hoy. **OJO:** NVDA muestra pnl muy
    negativo porque su `avg_price` seed (620) es pre-split — re-sembrar el costo si se
    quiere demo coherente (fuera de alcance G2).
- [x] **G4 · Re-seed coherente con precios reales** (`app/pipeline/reseed.py`).
  Corrige el seed inventado: las 6 posiciones se compran el primer día hábil ≥
  `INCEPTION_DATE` (2026-01-02) al cierre real de Yahoo (NVDA 188.84 post-split,
  antes 620 pre-split → pnl −7.6k falso); `movements` = esas 6 compras
  (`alpaca_order_id` NULL hasta Fase I); `performance` reconstruida día hábil a
  día (126 filas 2026-01-02→2026-07-06, cum +1.93% vs ECH −0.21%, verificable
  contra el mercado); `portfolio` revaluado. Helpers `replace_movements`/
  `replace_performance` en supabase_client. `tests/test_reseed.py` (7 tests,
  42 totales). El snapshot diario encadena sin salto sobre la nueva serie.
- [ ] **G3 (opcional) · Backtest semanal `--write`.** Cron semanal para refrescar
  `model_metrics`. Prophet lento (~10-15 min) → `schedule` con timeout holgado.
- **Pasos manuales:** confirmar secrets del repo (`SUPABASE_URL`,
  `SUPABASE_SERVICE_ROLE_KEY`) ya seteados (cron predict ya corre → OK).

### Fase H — Riqueza del agente IA `[ALTA académica]`
**Objetivo:** decisiones explicables y métrica robusta para defender los modelos.

- [x] **H1 · Rationale LLM real** (D3 resuelto → **Claude API**).
  - Modelo `claude-haiku-4-5` (barato). `anthropic_model` default en `config.py`; prompt
    endurecido a TEXTO PLANO (sin markdown) en `app/agent/prompts.py`. `decide-cron.yml`
    ahora corre `--engine anthropic` con secret `ANTHROPIC_API_KEY` (router cae a
    `rule-based` si falta). El LLM **solo reescribe** el rationale; decisión determinista.
  - Archivos: `config.py`, `app/agent/prompts.py`, `.github/workflows/decide-cron.yml`.
  - Aceptación: ✅ 6 `ai_decisions` con `engine=anthropic:claude-haiku-4-5` y rationale
    legible/específico en texto plano (verificado con `decide --engine anthropic --write`).
  - ✅ Secret `ANTHROPIC_API_KEY` cargado en GitHub (2026-12-02) y validado en Actions
    (Healthcheck #2: `claude-haiku-4-5` responde). Railway no la necesita (la API no
    expone `/decide`). Desde el decide-cron del 2026-12-03 el rationale vuelve a ser LLM.
- [x] **H2 · AUC ROC multiclase.** `predict_one` de XGBoost/RF ahora expone `proba`
  (dict clase→prob) vía nuevo campo `Prediction.proba` (excluido de `ml_predictions`).
  `app/ml/metrics.py::auc_macro` (One-vs-Rest macro, %); el backtest la calcula para los
  clasificadores.
  - Archivos: `app/models/base.py`, `app/models/{xgb_signal,rf_risk}.py`, `app/ml/metrics.py`,
    `app/pipeline/backtest.py`, `tests/test_metrics.py`, web `PortalEvaluacion.tsx`.
  - Aceptación: ✅ `model_metrics` con métrica `auc` (RF global 78.2%, XGBoost 53.6%);
    página Evaluación la muestra (CLASSIF_METRICS += 'auc').
- [x] **H3 · Dimensionar orden (qty).** `app/agent/execute.py::size_order` calcula la
  cantidad de acciones: buy → lleva la posición al peso objetivo (`TARGET_WEIGHT_PCT=15%`)
  escalado por confianza; sell/reduce → recorta la posición por confianza. `intended_order`
  acepta `price`/`portfolio_value`/`current_qty` opcionales (None si faltan → comportamiento
  previo). Listo para conectar en Fase I.
  - Archivos: `app/agent/execute.py`, `tests/test_consolidate.py`.
  - Aceptación: ✅ tests de sizing (buy>0, no compra si ya supera objetivo, sell ≤ posición).

### Fase I — Ejecución paper trading (Alpaca) `[MEDIA · gratis]` (según D2)
**Objetivo:** "el sistema ejecuta" — órdenes reales simuladas, sin dinero real.

- [x] **I1 · Broker Alpaca paper.** ✅ **Código 2026-12-02** (bk `d3a9890`). Implementado
  con `httpx` (sin `alpaca-py`: 3 endpoints REST bastan, menos dependencias):
  `app/agent/broker.py` (cliente fijo a paper, rechaza live, inerte sin keys),
  `execute.py` `plan_orders` (compras ≤ caja del libro, ventas ≤ posición en el broker → nunca
  corto; rebalance = venta parcial), `decide.py --execute` (market/day, `client_order_id`
  idempotente por día), `app/pipeline/alpaca_sync.py` (fills → `movements` + `portfolio`,
  dedupe por `alpaca_order_id`; `--bootstrap` espeja el seed en paper), `snapshot.py`
  (caja = 5000 ± fills; capital inicial fijo). Crons: decide `--execute`, paso de sync antes
  del snapshot. 15 tests nuevos (57 total). Supabase = libro; Alpaca = venue.
  ✅ Keys paper en `.env` local; **bootstrap hecho 2026-12-02** (6 compras `tesis-seed-*`
  ejecutadas en paper = posiciones del libro; sync no las duplica en `movements`).
  ✅ Secrets GitHub `ALPACA_API_KEY`/`ALPACA_SECRET_KEY` cargados y **validados en
  Actions** (Healthcheck #1: cuenta paper ACTIVE, libro = broker). Primera orden real del
  agente: decide-cron del día hábil siguiente (cola → fill en apertura → sync del snapshot).
  Chequeo continuo: `python -m app.pipeline.healthcheck` / workflow `healthcheck.yml`.
  Spec original: implementar en `app/agent/execute.py` un broker que
  envíe la orden intencionada a Alpaca **paper** API (`paper-api.alpaca.markets`) →
  registrar `movements` con `side/quantity/price/amount/alpaca_order_id`,
  status `filled`. Mantener dinero real (live) FUERA.
  - Archivos: `app/agent/execute.py`, `config.py` (`alpaca_key/secret`, `alpaca_paper=True`),
    `requirements.txt` (`alpaca-py`), `app/db/supabase_client.py` (`insert_movements`),
    `tests/test_execute.py`.
  - Pasos manuales: crear cuenta Alpaca paper (gratis) → API key/secret → setear en env.
  - Aceptación: `decide --orders --write` crea movimientos `filled` con `alpaca_order_id`;
    portal Movimientos los muestra.

### Fase J — Documentos para comisión `[MÁXIMA · BLOQUEANTE]` (según D4)
**Objetivo:** entregables formales para la defensa.

- [x] **J1 · Anteproyecto PDF.** **ACTUALIZADO 2026-08-01:** el documento OFICIAL
  es el PDF redactado por el AUTOR (19 págs; resumen, intro, hipótesis/objetivo,
  marco teórico, referencias), publicado en `web/public/Anteproyecto_Tesis_MCD_2026.pdf`
  (commit web `a078932`). D4 resuelta: autor redacta. El borrador
  `backend/docs/ANTEPROYECTO.{md,docx}` queda como insumo para el informe FINAL
  (metodología walk-forward, resultados, AUC). Detalle original de la tarea:
  Documento formal: portada, resumen, problema,
  objetivos/hipótesis, marco teórico (4 modelos + IA agéntica), metodología
  (walk-forward sin look-ahead, proxy ECH del IPSA), arquitectura (Railway+Vercel+
  Supabase), resultados backtest, planificación, referencias. Generar con skill
  `docx`/`pdf` desde el material construido.
  - Archivos: `web/public/Anteproyecto_Tesis_MCD_2026.pdf`,
    `web/src/pages/AnteproyectoPage.tsx` (activar botón descarga, quitar "próximamente"),
    `web/src/data/presentation.ts` (`ANTEPROYECTO_SECTIONS.done`).
  - Aceptación: ✅ botón "Descargar PDF" funcional + visor embebido en la web
    (Bloque 5). PDF de 24 págs generado desde `ANTEPROYECTO.md` (Chrome headless
    + KaTeX; borrador docx en `backend/docs/`, commit `6053c5e`). Si se quiere la
    versión Word con formato institucional, exportar `ANTEPROYECTO.docx` a PDF y
    reemplazar `web/public/Anteproyecto_Tesis_MCD_2026.pdf`.
- [ ] **J2 · Láminas presentación (.pptx).** Narrativa: problema → datos IPSA/ECH/Dow →
  4 modelos ML → backtest sin look-ahead → agente OpenClaw → arquitectura → demo en
  vivo → resultados/conclusiones. Generar con skill `pptx`.
  - Archivos: `web/public/Presentacion_MCD_2026.pptx` (+ miniaturas), `PresentacionPage.tsx`,
    `presentation.ts` (`SLIDES`, `PRESENTATION_STATS`).
  - Aceptación: grilla de láminas reales + descarga.
- [ ] **J3 · Guión de demo en vivo.** Doc corto: orden de pantallas, credenciales demo
  (`demo@tesis-mcd.cl` / `Portafolio2026`), símbolos a buscar, qué resaltar, plan B si
  falla la red. → `PLAN-DEMO.md` o sección en este archivo.

### Fase K — Pulido y QA final `[MEDIA · gratis]`
- [x] **K1** Revisar las 6 páginas del portal con datos frescos + estados vacíos.
  ✅ Bloque 5 (web `d5e246b`): skeletons shimmer consistentes (`QueryState`,
  variantes page/block), estado vacío unificado, a11y (focus-visible,
  aria-labels, tabular-nums, prefers-reduced-motion). Gráficos nuevos:
  curva de equity + retorno acumulado vs benchmark (Ganancias, 126 filas
  reales) y bar charts AUC/accuracy/F1 con línea de azar 50% (Evaluación,
  RF 78,2% vs XGB 53,6%).
- [ ] **K2** Verificar acceso público (Vercel Deployment Protection OFF) + hoja de credenciales.
- [ ] **K3** READMEs de ambos repos + diagrama de arquitectura actualizado (incluir Railway).
- [ ] **K4** Ensayo completo de defensa (cronometrar, anticipar preguntas del comité).

---

## 5. Free vs Pago (resumen)

| Ítem | Free OK | Cuándo conviene pagar |
|---|---|---|
| Railway (backend) | Sí para dev/demo | Si el free se agota por uso/horas en la semana de defensa |
| Vercel (web) | Sí | No hace falta |
| GitHub Actions (cron + CI) | Sí | No hace falta |
| Supabase | Sí (cron diario lo mantiene activo) | **Ver §7** |
| LLM rationale | Ollama gratis (necesita host) | Claude API ~centavos (calidad, sin host) |
| Alpaca | Paper gratis | Nunca para la tesis (live = dinero real, fuera de alcance) |
| OpenClaw/Hostinger | — | **Ver §8** |

---

## 6. Checklist día de defensa (comisión)

- [ ] Supabase activo y NO pausado (ver §7).
- [ ] Backend Railway responde `/health` y `/predict/NVDA` (probar 1h antes).
- [ ] Web pública sin login wall de Vercel; portal abre con credenciales demo.
- [ ] Datos frescos (cron corrió hoy): predicciones, decisiones, performance.
- [ ] PDF anteproyecto + láminas descargables.
- [ ] Guión de demo a mano + plan B offline (capturas/grabación si cae la red).

---

## 7. ¿Cuándo pagar Supabase Pro (US$25/mes)?

**Free tier basta durante el desarrollo** porque el cron diario escribe y eso resetea
el contador de inactividad. Riesgos del free: **el proyecto se PAUSA tras ~7 días sin
actividad**, backups limitados, y egress/recursos acotados para un demo en vivo.

**Pagar Pro cuando se cumpla cualquiera:**
1. **~1 semana antes de la defensa** → garantizar uptime, evitar pausa automática,
   activar backups diarios / point-in-time recovery (seguro ante imprevistos). **(Trigger principal.)**
2. Si se **conecta OpenClaw en Hostinger** (§8) con escritura 24/7 + más egress.
3. Si la BD se acerca a límites del free (500 MB / egress) — improbable a esta escala.
4. Si se requiere un **segundo proyecto** (staging) además del de producción.

**Acción al pagar:** upgrade de la org a Pro; verificar que el proyecto
`xzedmtnouzarsslyglbe` no se pausó; revisar `get_advisors` (security/perf). Los backups
diarios vienen incluidos en Pro; **PITR es add-on pagado y NO lo cubre el Spend Cap → no activar**.

> ✅ **Pagado 2026-12-02** (org Elcarrasco → plan `pro`). Verificado: proyecto
> ACTIVE_HEALTHY, healthcheck OK, advisors health sin hallazgos.
>
> **Costo esperado:** US$25 fijo (por adelantado) + compute por hora (en atraso).
> Los US$10 de compute credits cubren **un** proyecto Micro/Nano. Con el Spend Cap ON
> no se cobra sobreuso de egress/storage/MAU (se restringe en vez de cobrar), pero
> **compute, IPv4, PITR, custom domain y log drains NO los cubre el Spend Cap**.
> El 2º proyecto activo (`Panel-GG-DCU`, ajeno a la tesis) se transfirió a la org free
> `Elcarrasco-Free` y se pausó (2026-12-02) → la org Pro queda con 1 solo proyecto activo
> (el de la tesis) = **US$25/mes**. Ojo: no restaurar los proyectos pausados de la org Pro.
> Tras la defensa: downgrade a Free (se devuelve como crédito, no reembolso).

---

## 8. ¿Cuándo conectar OpenClaw en Hostinger?

**Qué es:** desplegar el agente "OpenClaw" en un VPS Hostinger para operación
**autónoma 24/7** + LLM (Ollama local gratis o Claude key) + notificaciones
(Telegram/WhatsApp). Hoy el cron vive en GitHub Actions y el backend en Railway —
suficiente para la defensa.

**Conectar OpenClaw SOLO cuando:**
1. Fases **H** (agente con LLM) e **I** (ejecución) estén **estables y probadas**.
   OpenClaw es la "puesta en producción real" del agente — no antes.
2. Se quiera la narrativa de tesis "**sistema autónomo 24/7 con alertas**" (valor
   diferencial), más allá del cron de GitHub Actions.
3. Idealmente **junto con Supabase Pro** (§7) para escritura continua confiable.

**Secuencia de conexión (cuando toque):**
1. Provisionar VPS Hostinger (Docker).
2. Desplegar la imagen del backend (mismo `Dockerfile`) en el VPS.
3. LLM: instalar **Ollama** local en el VPS (`ollama pull llama3.1`) → rationale gratis
   24/7; o usar `ANTHROPIC_API_KEY`. Setear `LLM_ENGINE`.
4. Agendar `predict`/`decide`/`snapshot` con cron/systemd en el VPS (reemplaza o
   complementa GitHub Actions).
5. Bot de notificaciones (Telegram/WhatsApp) que publique decisiones/ejecuciones.
6. Apuntar Supabase (Pro) como backend de datos; verificar egress/uptime.

> Recomendación: **OpenClaw es el ÚLTIMO paso de infraestructura.** Para aprobar la
> comisión NO es estrictamente necesario (Railway + GitHub Actions cubren la demo);
> es el "extra" que eleva la tesis a sistema productivo autónomo. Hacerlo tras J/G/H/I.

---

## 9. Bitácora (registro de avances)

| Fecha | Fase/tarea | Detalle | Commit |
|---|---|---|---|
| 2026-06-15 | F | Backend desplegado en Railway; web consume `/predict` real | bk `d4806d6`/`6b0abc4`, web `90a4252` |
| 2026-06-15 | F | Cron `predict --write` diario operativo (secrets repo seteados) | — |
| 2026-06-15 | PLAN | Creado este PLAN-FINAL.md | (este commit) |
| 2026-06-15 | G1 | Cron `decide-cron.yml` diario (engine rule-based); 6 decisiones frescas escritas | (este commit) |
| 2026-06-15 | G2 | `snapshot.py` + helpers supabase + `snapshot-cron.yml` + 7 tests; performance 2026-06-15 + portfolio revaluado | 5315d1e |
| 2026-06-16 | H1 | Rationale Claude Haiku 4.5 (prompt texto plano); decide-cron `--engine anthropic`; 6 decisiones `anthropic:claude-haiku-4-5` | (este commit) |
| 2026-06-16 | H2 | `Prediction.proba` + `auc_macro` (OvR); backtest clf re-escrito con AUC (RF 78.2% / XGB 53.6%); web Evaluación muestra AUC | (este commit) |
| 2026-06-16 | H3 | `size_order` en execute.py (qty por peso objetivo × confianza); tests sizing | (este commit) |
| 2026-07-06 | G4 | Re-seed coherente: compras reales 2026-01-02, performance backfilled 126 días, NVDA post-split; 7 tests nuevos | (este commit) |
| 2026-08-01 | J1 | Anteproyecto OFICIAL (PDF del autor, 19 págs) publicado en /anteproyecto; secciones e índice actualizados | web `a078932` |
| 2026-07-06 | J1+K1 | Bloque 5 web: PDF anteproyecto (24 págs) con visor+descarga; equity curve y retorno vs benchmark en Ganancias; bar charts AUC con línea de azar en Evaluación; skeletons/estados vacíos + a11y | web `d5e246b` |
| 2026-07-07 | FIX benchmark | Benchmark del portafolio ECH→SPY (activos US ⇒ índice US; mismatch detectado en Ganancias). `snapshot.py BENCHMARK_SYMBOL="SPY"`, reseed re-pobló las 126 filas con cierres reales SPY. Resultado honesto: cum +1,93% vs SPY +10,55% (alpha −8,6pp). ECH/^DJI siguen solo como benchmarks del backtest. Web labels + anteproyecto (§ sistema en producción) corregidos, PDF regenerado | (este commit) + web `74b74c9` |
| 2026-12-02 | OPS retoma | Crons predict/decide/snapshot re-habilitados (GitHub los desactiva tras 60 días sin actividad) + `keepalive.yml` dominical; Vercel prod + auto-deploy OK; performance re-poblado hasta 2026-12-02; portal: ^IPSA (404 Yahoo) reemplazado y labels benchmark S&P 500. Railway: trial vencido (decisión autor). Secret `ANTHROPIC_API_KEY` ausente → decide cae a rule-based. Hueco predicciones oct–nov sin rellenar (intencional) | bk `0a8b750`, web `a149a23` |
| 2026-12-02 | I1 | Ejecución paper Alpaca (httpx), conciliación de fills, caja del libro, crons con `--execute`/sync; 15 tests. Inerte hasta keys paper | bk `d3a9890` |
| 2026-12-02 | I1 aceptación | Keys paper en `.env`; cuenta paper ACTIVE limpia → bootstrap 6/6 fills (AAPL 40, GOOGL 30, MSFT 25, NVDA 18, SQM 35, TSLA 22). Railway pasado a Hobby → redeploy `5c5722d` ACTIVE: `/health` 200, `/predict/NVDA` 4 modelos, CORS Vercel OK. Pendiente secrets GitHub ALPACA_* | — |
| 2026-12-02 | OPS healthcheck | `app/pipeline/healthcheck.py` + `healthcheck.yml` (dispatch + lunes 10:30 UTC): Supabase, Alpaca paper (cuenta, reloj, cuadratura libro/broker), Anthropic (llamada mínima; el router cae en silencio a rule-based) y `/health` Railway; solo lectura, sin imprimir credenciales; 6 tests. Run #1 en Actions: supabase/alpaca/api OK; **anthropic SKIP (falta secret `ANTHROPIC_API_KEY`)** → job rojo por `--strict` | bk `0d6247c` |
| 2026-12-02 | OPS secrets OK | Secret `ANTHROPIC_API_KEY` cargado por el autor. Healthcheck #2 en Actions **4/4 OK**: supabase (6 posiciones), alpaca paper (ACTIVE, libro = broker, 0 órdenes abiertas), anthropic (`claude-haiku-4-5` responde), api `/health` 200. Todas las integraciones habilitadas; primeras órdenes reales del agente en decide-cron 2026-12-03 11:10 UTC | bk `96d8613` |
| 2026-12-02 | D5 Supabase Pro | Autor paga Pro (org `pro`). Validado post-upgrade: proyecto tesis ACTIVE_HEALTHY; BD con portfolio 6, performance 231 (último 2026-12-02), ai_decisions 503, ml_predictions 1992; healthcheck local supabase/alpaca/api OK; portal Vercel 200; advisors health limpio, security 1 WARN (leaked password protection off). Costo: US$25 fijo + compute; 2º proyecto activo `Panel-GG-DCU` (ajeno) → integración GitHub desconectada, transferido a org free `Elcarrasco-Free` y pausado ⇒ org Pro con 1 proyecto activo = US$25/mes | — |
| 2026-12-02 | OPS validación E2E | Todo conectado (solo lectura). **Vercel**: deploy prod Ready (3 h), env `VITE_API_URL`/`VITE_SUPABASE_*` en Production, bundle apunta a Railway y al ref Supabase correcto; rutas `/`, `/solucion`, `/anteproyecto`, `/presentacion`, `/portal`, `/portal/login`, `/portal/evaluacion` 200 (SPA). **Supabase**: Auth health 200 (1 usuario confirmado); RLS: datos del agente solo `authenticated`, `model_metrics` público (anon ve 106, resto 0 = diseño); edge `yahoo-finance` quotes/history 200. **Railway**: `/` y `/health` 200 (~0,4 s), `/predict/AAPL` y `/predict/SQM` 200 con 4 modelos (~3–5 s). **Alpaca** paper ACTIVE, equity 100.182,83, 0 órdenes abiertas, libro = broker. **Actions**: últimos runs de los 6 workflows success (healthcheck 4/4 17:19 UTC); crons predict 11:00, decide 11:10, snapshot 11:20 (L–V), healthcheck lun 10:30, keepalive dom 12:00. Decisiones de hoy `rule-based` (decide corrió antes de cargar el secret); desde 2026-12-03 usa Anthropic. Único pendiente infra: OpenClaw (§8) | — |
| 2026-12-03 | OPS limpieza + rebase | Libro ≠ broker: cantidades iguales, pero costo/inicio del seed histórico (cierres 2026-01-02, 231 días reconstruidos) vs compras reales en Alpaca 2026-12-02. Decisión autor: **reiniciar al 2-dic** y **borrar solo demo y duplicados**. Respaldo JSON local previo (`backups/2026-12-03_pre_rebase.json`). Borradas 85 filas: ai_decisions demo (5, motores Claude/Ollama/GPT may-2026) + 3 corridas duplicadas jun-15/16 (18); ml_predictions demo pre-jun (38) + corrida duplicada jun-15 13:10 (24). Quedan 480 decisiones (80 días × 6) y 1.930 predicciones, 1 corrida por día. `app/pipeline/rebase_alpaca.py` (+8 tests): movements = 6 fills `tesis-seed-*` (precio/hora reales, `alpaca_order_id` NULL = seed), portfolio costo = fill, performance = 1 fila 2026-12-02 (cierre: total 53.461,09, +0,18%, bench 0). `INCEPTION_DATE` → 2026-12-02. Costo libro = Alpaca = 48.364,92; caja libro sigue US$5.000 | bk `af5330c` |
| 2026-12-03 | OPS crons confiables | A las 13:48 UTC ningún cron del día había partido (GitHub Actions operativo; los `schedule` de :00 se atrasan por carga: ago ~30 min, sep 4–7 h). Cambios: (1) `app/pipeline/daily_guard.py` + `count_since`: predict/decide con `--write` no reescriben si ya hay filas de hoy (UTC), `--force` lo desactiva (+3 tests); (2) predict-cron 11:17 UTC (fuera de :00); (3) cadena `workflow_run`: predict → decide → snapshot (snapshot corre aunque decide falle). decide conserva schedule de respaldo 12:47 UTC (antes de la apertura NYSE). Corrida manual = "Run workflow" en Predict cron y corren los tres | bk `b3bc3eb` |
| 2026-12-03 | OPS fecha snapshot + sync previo | Corrida manual de la cadena OK (predict #81 → decide #80 → snapshot #80, 14:09–14:16 UTC): 24 predicciones, 6 decisiones Claude Haiku, 4 órdenes paper en cola para la apertura (NVDA +6, SQM +31, GOOGL −12, TSLA −9). Bug detectado: snapshot fechaba con el día calendario pero valorizaba con el cierre anterior (corre pre-apertura) → fila 2026-12-03 = duplicado del 2-dic. Fix: `snapshot.market_date()` fecha la fila con la sesión de los precios (upsert idempotente) y el retorno diario se calcula contra la fila ANTERIOR a esa fecha (`get_last_performance(before=)`); fila duplicada borrada (respaldo `backups/2026-12-03_perf_row_dup.json`). `decide.run_orders` ahora sincroniza fills de Alpaca ANTES de dimensionar (caja/posiciones al día con las órdenes del día anterior). 76 tests | bk (este commit) |
| 2026-12-09 | OPS guard por sesión NY | El ciclo del lunes 7-dic (retrasado por GitHub) terminó a las 00:39 UTC del 8-dic; el guard contaba "hoy" en UTC y omitió el ciclo del martes 8 (4 ciclos en 5 sesiones). Fix: `daily_guard.session_day()` / `session_start_utc()` cuentan el día en hora de Nueva York (00:39 UTC = 19:39 ET sigue siendo la sesión del 7). `decide.run_orders` usa el mismo día de sesión en `client_order_id` (antes `date.today()` UTC: una corrida tardía habría tomado el id del día siguiente y Alpaca lo rechazaría por duplicado). 98 tests | bk (este commit) |
