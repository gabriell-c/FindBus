# CLAUDE.md - FindBus Project

## Projeto
FindBus: Buscador local-first de passagens de ônibus com escala mais baratas.

## Regras de Idioma (OBRIGATÓRIO)
- **Responda SEMPRE em português do Brasil**
- Pode usar inglês apenas quando:
  - O usuário pedir explicitamente em inglês
  - For código, commands ou documentação técnica
  - For nome de variáveis/funções
- **NUNCA** responda em espanhol, chinês, ou qualquer outro idioma

## Arquitetura Atual
- **Core**: `src/core/graph.py` (cálculo de rotas), `src/core/distance.py` (distâncias + BBOX + desvio de rota)
- **Scrapers**: `src/scrapers/` (8 fontes: ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson, BlaBlaCar, **BusBud**) — **8/8 com caminho BFF** (HTTP direto 1º, browser intacto como fallback) + **R1 (2027-01): operadoras regionais por módulo genérico** (`operadora.py` + `operadora_bff.py`, seção `operadoras:` do yaml — 5 configuradas; **ainda FORA do fan-out do pipeline**, as 8 fontes acima seguem inalteradas — ver seção "Onda R1"):
  - ClickBus/Buser: BFF direta + browser stealth + **formulário humano** (digitação) com fallback deep-link
  - FlixBus: BFF direta (`global.api.flixbus.com` v4/search + autocomplete de cidades) + Camoufox fallback
  - DeOnibus: BFF direta (plataforma10 `SearchBusTickets` + stops) + Camoufox fallback
  - Buson: BFF direta (BusBud napi v3: bootstrap guest → POST `/napi/searches` → poll) + Camoufox fallback
  - BusBud (T14, 2027-01): domínio-mae da plataforma white-label do Buson — BFF napi v3 (mesmo esquema do Buson, reexportando o parser) + Camoufox fallback (o 1º browser validado em rede real saiu no fix de 2027-01 do fpgen — ver `camoufox_fpgen.py` abaixo; o caminho BFF segue sendo o 1º)
  - BlaBlaCar: BFF via página SSR de busca (cache `/trip/search/v9` embutida no HTML, warm-up p/ DataDome) + Camoufox fallback
  - QueroPassagem (T15, 2027-01): **reativada via BFF** — a página de rota SSR emite JWTs assinados e `GET /search/<jwt>` devolve horários+preço+empresa (o que o HTML legado nunca expôs; o POST HTML segue de fallback) + deep-link de booking real
  - Módulos BFF: `flixbus_bff.py`, `deonibus_bff.py`, `buson_bff.py`, `blablacar_bff.py`, `busbud_bff.py`, `queropassagem_bff.py` (curl_cffi — mesma lib da BFF do ClickBus, **zero dependência nova**); cada um exporta `shape_fingerprint` (núcleo em `src/scrapers/utils/fingerprint.py` — T1, **O18: fábricas `make_shape_fingerprint`/`make_bff_missing_keys`**). Estado BFF compartilhado em `src/scrapers/utils/`: `bff_limits.py` (**O1: teto comum de timeout HTTP**, lido do `settings.scraping.timeout_seconds`) e `napi_shared.py` (**O5: poll napi c/ teto wall-clock 30s** + **O8: bootstrap guest c/ TTL + `NAPI_CITY_ID_CACHE` compartilhado Buson/BusBud**)
- **API/Web**: `backend/` (FastAPI, CORS restrito a localhost por default — T30 abre via env; extra `backend`; **O20 (2027-01): split — `main.py` fino (app + middlewares/security + includes; RE-EXPORTA os 10+ nomes que as suítes importam) + `pipeline.py` (safe_search/_execute_search/fan-out/_results_cache + **O2 evento SSE `start` `{deadline_s}`, O3 hubs-parcial no timeout, O4 orçamento global ida&volta**) + `endpoints.py` (as rotas)**; P4: streaming SSE `GET /api/search/stream` + `GET /api/sources` + **T7 `GET /api/prices/history`** + **T8 `GET /api/prices/calendar`** + **T11 `GET/POST/DELETE /api/watches`** + `backend/security.py` (segurança opcional DE-2 + hardening T30)) + `webapp/` (Next.js 16, Pages Router; P5: render progressivo EventSource, CSP em produção, PWA offline, i18n pt/en, `SourcesPanel`; **onda 2027-01: URL state (T18), favoritos (T19), calendário min-preço (T20), a11y streaming/reduced-motion (T21), export .ics (T22), `ResultsSummary` (T23), code-split (T24), `SourcesPanel` com métricas T2 (T25)**)
- **Anti-detecção (100% grátis, do zero)**: `src/scrapers/stealth/`
  - `exit_pool.py` — pool de proxies grátis (colheita + validação + pontuação + rotação + GC); **T13: validação multi-alvo** — saída só pontua passando em N+ alvos (`stealth.validator_urls`, 1 por família BFF: clickbus web + API p/ FlixBus + stops plataforma10; `validator_min_passes` default 2 de 3 = meia-confiança 0.67; lista vazia = alvo único legado)
  - `identity.py` — identidades sintéticas (UA/viewport/WebGL/locale/sec-ch-ua/hardware coerentes)
  - `block_detector.py` — score EWMA de suspeita por IP de saída + detecção de challenge + **T1: atribuição correta** (evento `bff_drift` recente abolve `zero_results` de verdade na janela curta)
  - `orchestrator.py` — pares (IP, identidade), cooldown, retirada de identidade queimada, fallback IP direto, auditoria; **T2: métricas por fonte** (evento com `path=bff|browser` + `duration_s`)
  - `prewarm.py` — pré-aquece o pool (`python -m src.scrapers.stealth.prewarm [--force]`)
  - `doctor.py` — diagnóstico do sistema (`python -m src.scrapers.stealth.doctor [--json]`; **T1: seção de drift BFF** + seção **"Caminho browser"** (2027-01): estado real de camoufox/fpgen/binário — 100% hermetic, detecta regressão do fix abaixo após `uv sync`)
  - `camoufox_fpgen.py` — (2027-01) fix do caminho browser do Camoufox em caminho não-ASCII (venv sob ``Área de Trabalho``): o fpgen abre ``values.dat.zst`` via ``indexed_zstd`` (extensão nativa; no Windows o caminho UTF-8 vira ANSI no C runtime → ``ValueError: Unable to create a ZSTDSeekContext`` antes de qualquer rede). Fix: **descompressão seletiva** de ``values.dat`` (hash conferido contra o pin do camoufox, ``fpgen-model.json``; os 3 ``.zst`` ficam INTACTOS — guard ``is_pinned``; o ``python -m fpgen decompress`` é proibido: apaga os .zst e o guard re-baixa o modelo). Rodar ``python -m src.scrapers.stealth.camoufox_fpgen``; **reaplicar após `uv sync`** (o doctor avisa). Evidência de browser real: ``tests/test_camoufox_fpgen_integration.py`` (marcado ``integration``, fora do gate rápido) + screenshots em ``data/debug_camoufox_smoke/`` (gitignored)
  - `audit.py` — histórico de rotações em JSONL (`data/stealth_state/rotation_events.jsonl`) + **T1: evento `bff_drift`** (`record_bff_drift`: `shape_fingerprint` + `missing_keys` quando a BFF responde mas o parser zera — antes do fallback p/ browser; `shape_fingerprint` vive em `src/scrapers/utils/fingerprint.py`, exportado pelos 6 módulos BFF)
  - `captcha.py` — resolução opcional (2captcha via `CAPTCHA_API_KEY`); sem chave, só detecta e rotaciona
  - `src/scrapers/utils/stealth.py` — pacer (ritmo humano + pausa de café; nas horas mudas: loga e **mantém as proteções** (gap mínimo, teto/hora, pausa de café), cada espera tetada em 120s e **NUNCA dorme até a janela abrir**; no CI é desligado via env `FINDBUS_PACING_DISABLED=1`) + BFF direta + comportamento (home, digitação, mouse/scroll)
- **Cache**: `src/cache/sqlite_cache.py` (TTL 6h, cache-first; **expiração estocada em UTC-epoch** — ver item a seguir; **O14: `journal_mode=WAL` + `busy_timeout(5000)` + 1 commit por scrape (`record_scrape`**, cache + price_history na mesma transação — em OneDrive os fsyncs não mais serializam as threads; **O15: GC de idade 365d da price_history + índice `(origin,destination,travel_date)`** p/ `has_fresh_entries`); **T7: tabela `price_history` append-only** — o histórico de preço local; **T10: chave de cache aditiva** — sufixo `_pN` só p/ `passengers > 1`, chave default intacta; **T11: tabela `watches`** — alertas de preço locais, teto 10, 1 linha por (origem, destino, data); tudo coberto pelo `findbus wipe` (que desde O14 também varre os sidecars `*.db-wal`/`*.db-shm`))
- **Relógio/fusos (UT-1/UT-2)**: `src/utc.py` — relógio central: expirações de cache/config/seed em **UTC-epoch** (`time.time()`, reprodutível entre fusos/máquinas — é assim que o seed do e2e CI roda em qualquer runner); datas de usuário continuam **DATA de calendário local** (o "hoje" do viajante, BRT); a janela de horas mudas do pacer **segue BRT** (regra de negócio, não expiração — documentada, não migrada)
- **Segurança da API (DE-2 + T30)**: `backend/security.py` — middleware 100% stdlib (zero dependência nova), 100% opcional/leve por padrão, lido POR PEDIDO (ajustar env não exige restart):
  - **rate-limit em memória** por IP (token bucket): env `FINDBUS_RATE_LIMIT` (req/min; default 120, generoso p/ dev; valor inválido/<1 cai no default) — estouro → 429 + `Retry-After`;
  - **auth opcional**: env `FINDBUS_API_KEY` → header `X-API-Key` obrigatório em todo endpoint, **exceto** os abertos (`/api/health`, `/api/cities/search`); sem a env, nada muda;
  - **security headers** em toda resposta (incl. o streaming SSE): `nosniff` / `X-Frame-Options: DENY` / `Referrer-Policy: strict-origin-when-cross-origin` / `Cache-Control: no-store`;
  - **T30 (hardening de deploy público, 100% stdlib — sem env, local continua inalterado)**: `FINDBUS_CORS_ORIGINS` (origens CORS; lida no import — o CORSMiddleware é construído uma vez), `FINDBUS_MAX_BODY_BYTES` (teto de corpo nos POSTs, default 64 KB; estouro → 413 no middleware, antes de rede; `0` desliga), `FINDBUS_HSTS_MAX_AGE` (Strict-Transport-Security, só quando > 0), `FINDBUS_TRUSTED_PROXY` (rate-limit usa o 1º hop NÃO-confiado de `X-Forwarded-For`; **só atrás de proxy controlado que REESCREVE o XFF** — cliente direto forja o header; documentado).
  - Env de exemplo em `.env.example` (seções DE-2 e T30).
- **Config**: `config/default_settings.yaml` (seções `stealth:` e `scraping:` de ritmo), `config/hubs_coordenadas.json`
- **Dados**: `data/cidades_brazil.json` (5.555 cidades)
- **Estado stealth**: `data/stealth_state/` (pool/identidades/suspeitas/pares/eventos) + `data/browser_profile/` (ambos gerados, gitignored)
- **CI/CD**: `.github/workflows/` (`fast`, `fast-windows` e `webapp` no PR; `integration` + `e2e offline` diários), `docs/ci.md`

> Stealth é 100% grátis e construído do zero. CLI: `findbus doctor` (diagnóstico),
> `findbus prewarm` (pool quente), `findbus prime` (pré-estoca as top rotas
> SP→Rio de Janeiro/Curitiba/Belo Horizonte/Fortaleza/Porto Alegre para
> **amanhã** no cache SQLite via o MESMO pipeline do /api/search — por fonte,
> pulando entradas frescas; `--routes 'A -> B,...'` / `--date YYYY-MM-DD` /
> `--days N` / `--force`; **T6 `--smart [--top N]`** = rotas do histórico
> REAL de uso (`price_history`, por recência) em vez das 5 hardcoded —
> sem histórico cai nas fixas; exige o extra `backend`),
> `findbus status` (**T5/T28**: pool + frescor do cache por fonte + estado
> das 8 fontes + resumo de alertas (incl. `bff_drift`) + estimativa de
> capacidade diária — teto/hora × horas mudas × `pair_max_uses` × pool;
> `--json`), `findbus report --weekly` (**T26**: agrega
> `rotation_events.jsonl` — challenges por fonte/saída, identidades
> aposentadas, sucessos/falhas, pool; JSON por default, `--md`),
> `findbus cities --check` (**T27**: diff do catálogo local
> `data/cidades_brazil.json` vs municípios IBGE; reusa o fetch existente
> das malhas — 1 probe real; `--refresh` explícito p/ regenerar),
> `findbus watch add/list/check/remove` (**T11, completada na onda de
> fechamento**: alertas de preço locais — `add ORIGEM DESTINO DATA
> --below R$X` cria/atualiza o watch (teto 10, mesma política do
> `/api/watches`), `check [ID...] [--refresh]` compara o último preço
> REGISTRADO com o limiar (exit 1 = disparou; `--refresh` re-rode a busca
> cache-first, mesmo pipeline do `prime` — exige o extra `backend`),
> `remove ID`; os dados vivem na tabela `watches` do cache SQLite) e
> `findbus wipe` (canal de eliminação LGPD:
> apaga estado stealth, perfis, caches `*.db` — **inclui `price_history` e
> `watches`** —, debug `*.html`/`*.log` e
> `malhas_cache.json`). O modo interativo de busca foi **removido** (Fase 3):
> a busca sai pela API (`backend/main.py`) + webapp. Para rodar o browser de forma
> mais difícil de detectar: `stealth.headed: true`. Para resolver captcha:
> `stealth.captcha_solver: "2captcha"` + env `CAPTCHA_API_KEY`.

## Backend e Webapp
- O extra `[backend]` (fastapi, uvicorn, requests, beautifulsoup4) é necessário para a API e
  para a coleta dos testes que importam fastapi: `uv sync --extra backend`
  (fallback: `pip install -e ".[backend]"`).
- Subir a API: `uv run uvicorn backend.main:app --port 8000`, ou
  `python backend/main.py` / `backend/run_server.bat` (Windows) / `run_server.sh`
  (fixam 127.0.0.1:8000). CORS é restrito a localhost/127.0.0.1 nas portas 3000/8000.
  Endpoints (em `backend/endpoints.py`; o pipeline de busca em `backend/pipeline.py` — O20):
  `POST /api/search` (intacto = fallback/rollback do streaming),
  `GET /api/search/stream` (SSE: evento aditivo **`start`** `{deadline_s}` ANTES do 1º partial (O2 — latência percebida de busca fria p/ 0s) + `partial`/`done`/`error`; o front
  consome via `EventSource` — GET porque `EventSource` não suporta POST;
  `done` carrega o payload IDÊNTICO ao POST; o stream sempre termina em
  exatamente um evento final e o cliente cortar cancela a busca),
  `GET /api/sources` (saúde das 8 fontes: `name`/`enabled`/`priority` da
  config + `last_success` do cache SQLite + `success_rate` da auditoria do
  stealth — `null` honesta quando o estado não existe; + `summary`; **T2:
  `path_bff_ratio` + `p50_latency_s`** por fonte),
  `GET /api/health` (sonda de liveness: 200 + `{"status": "ok"}` — minimal,
  usada pela badge do webapp e pelo CI) e `GET /api/cities/search`
  (busca por nome — usado pelo autocomplete do front),
  `GET /api/prices/history` (**T7**: histórico de preços local — tabela
  `price_history` append-only no cache SQLite, postura local documentada),
  `GET /api/prices/calendar` (**T8**: fan-out cache-first por dia,
  `?origin&dest&days=N` c/ N<=14 — alimenta o calendário de min-preço
  do webapp; reusa o cache, zero rede quando quente),
  `GET/POST/DELETE /api/watches` (**T11**: alertas de preço locais em SQLite,
  teto de 10; o "check" ativo sai pela CLI `findbus watch check` — metade CLI
  completada na onda de fechamento, `src/cli_watch.py`),
  `GET /api/searches` (**M2, onda M**: ring buffer EM MEMÓRIA das buscas
  finalizadas (POST e SSE passam por `_build_search_response`) — as últimas
  50; **postura efêmera documentada: some no restart/reload da API**;
  cada entrada: origem/destino (crú do usuário) + data canônica +
  `n_total` (ida) + `por_fonte` por fonte da fase de diretas — o MESMO
  vocabulário dos partials: `ok`/`zero`/`erro`/`timeout`/`pulada` +
  `n_rotas` + `duracao_s` (+ `null` quando não rodou) — aditivos:
  `cache_hit` (HIT ⇒ `por_fonte=[]` e nada foi chamado), `return_date`/
  `return_total` (combo) e `erro` (validação/falha interna); **200
  sempre, `[]` honesto** quando vazio),
  `GET /api/events` (**M3, onda M**: cauda do
  `data/stealth_state/rotation_events.jsonl` via o leitor EXISTENTE
  `RotationAudit.tail` (o mesmo que o doctor/status usam — `findbus
  report` usa outro, `cli_report.load_events`, que re-lê main+.old a cada
  polling: não é leitor de cauda); `?limit` clampado [1,200], mais novo
  primeiro, linhas verbatim (campos opcionais ausentes seguem ausentes);
  arquivo ausente → `[]` honesto; **200 sempre**),
  combo ida&volta ±3 dias (**T9**, bloco aditivo na resposta do
  `/api/search` — reusa o cache), `SearchRequest.passengers` (**T10**,
  default 1; BFFs já aceitam) e marca de **`price_conflict`** (**T12**,
  aditiva no contrato).
- Segurança opcional (DE-2, `backend/security.py`, 100% stdlib — ver item
  "Segurança da API" em Arquitetura Atual): `FINDBUS_RATE_LIMIT`
  (default 120 req/min/IP), `FINDBUS_API_KEY` (auth via `X-API-Key`;
  `/api/health` + `/api/cities/search` abertos), security headers em toda resposta.
- Webapp: `cd webapp && npm ci && npm run dev` (ou `npm run build && npm start`).
  Env var (exemplo em `webapp/.env.example`): `API_BASE_INTERNAL` (rewrites do
  `next.config.js`) — default `http://127.0.0.1:8000`. O fetch do browser é
  relativo (`/api/*`) e é reescrito no servidor (Next) — não existe variável
  `NEXT_PUBLIC_` (o front não lê `process.env`).
  Onda P5: (1) render progressivo — `EventSource` em `GET /api/search/stream`
  com fallback POST (sem `EventSource`/falha de transporte → `POST /api/search`);
  (2) CSP restrita **em produção** (headers no `next start`; dev segue sem CSP)
  e build de produção **forçado para webpack** (`npm run build` =
  `next build --webpack` — Turbopack injeta bootstrap inline que violaria a CSP;
  decisão documentada em `webapp/next.config.js`); (3) PWA: `manifest.webmanifest`
  + service worker `webapp/public/sw.js` (estáticos **cache-first**, `/api/*`
  **network-first** com fallback de cache e erro JSON honesto offline, página
  offline em pt-BR; caches com **teto por nome** — 50 em API_CACHE / 200 em
  STATIC_CACHE, excedendo evicta as mais antigas — e o stream SSE
  `/api/search/stream` **nunca é cacheado**) — registro **só em produção** (`webapp/lib/pwa.ts` +
  `_document.tsx`); (4) i18n pt/en **sem dependência nova** (`webapp/i18n/`;
  SSR/hidratação sempre em pt, idioma do `localStorage` aplica pós-mount;
  **dados** BRL não são traduzidos — só as frases da UI); (5) `SourcesPanel`
  (GET /api/sources na home; **se oculta** quando o endpoint não existe —
  fallback silencioso p/ builds antigos do backend).
  Onda 2027-01 (T18–T25, aditivos — não regrediu CSP/PWA/fluxo P06):
  (6) estado da busca na URL (share/reload/deep-link; encode seguro —
  `lib/url-state.ts`); (7) favoritos/chips de busca salva em
  `localStorage` (reusa o padrão do theme; guarda p/ modo privado);
  (8) grade de calendário com min-preço por dia consumindo
  `GET /api/prices/calendar` (fallback silencioso se o endpoint não existe,
  padrão SourcesPanel); (9) a11y do streaming — `aria-live=polite` no
  contador SSE + gate de `prefers-reduced-motion` nos handlers de
  `MagneticButton`/`Spotlight`; (10) export `.ics` do itinerário
  (client-side, blob p/ download, escape correto, link de booking por
  perna — `lib/ics.ts`); (11) banner "só o mínimo" no topo dos
  resultados (`ResultsSummary`); (12) code-split do chunk inicial
  (`next/dynamic`; bundle medido antes/depois em
  `data/debug_bundle_*.txt` — gitignored); (13) `SourcesPanel` estendido
  com `path_bff_ratio` + `p50_latency_s` (oculto quando ausentes).
  Onda M (2027-01, M4 — monitor ao vivo; responde à dúvida "achei 1
  resultado, os outros provedores falharam ou só existia isso?"):
  página **`/monitor`** (`webapp/pages/monitor.tsx`, chrome do padrão da
  2ª página — Head pt-BR + `applySavedTheme` pós-mount + card
  `rounded-2xl` com tokens de tema + link "voltar para a busca") com 3
  painéis code-split (`next/dynamic`, T24), CADA UM com fallback
  SILENCIOSO próprio (T20: 404/endpoint ausente/shape quebrado → o painel
  some, a página nunca quebra; chrome renderiza mesmo com os 3 ocultos):
  **(a)** `MonitorProviderBoard` — PROVEDORES ao vivo via `GET /api/sources`
  (endpoint EXISTENTE; auto-refresh ~15s c/ AbortController por tick +
  cleanup em unmount; TABELA SEMÂNTICA: nome + status por TEXTO
  (colorblind-safe) + última coleta em tempo relativo + success_rate +
  p50 + bff_ratio — '—' quando o campo vem null, postura honesta);
  **(b)** `MonitorRecentSearches` — BUSCAS RECENTES via `GET /api/searches`
  (M2; auto-refresh ~10s + botão de refresh manual; linha
  ORIGEM → DESTINO + data + tempo relativo + `n_total`, EXPANDÍVEL
  `<button aria-expanded>` por fonte → chips de status ok/zero/erro/
  timeout/pulada + n_rotas + duracao_s; `cache_hit` → selo "atendida do
  cache local — nenhuma operadora chamada"; `erro` → mensagem da linha;
  `[]` → linha vazia honesta (histórico em memória, some no restart));
  **(c)** `MonitorLiveEvents` — EVENTOS AO VIVO via `GET /api/events` (M3;
  auto-refresh ~30s; tipo + fonte + tempo relativo + resumo curto
  (exit · path · duração · challenge · chaves faltantes/drift); `[]` →
  vazio honesto). REWRITES novos de `/api/searches` e `/api/events` no
  `next.config.js` (sem eles o fetch relativo 404a no servidor Next e o
  fallback esconderia os painéis para sempre — lição D1). Link "Monitor"
  no header da home (pill discreta, padrão do nav do footer; i18n
  `home.monitor`/`home.monitorAria`). Temporal relativo compartilhado em
  `webapp/lib/relative-time.ts` (`relativeBucket` puro + hook
  `useRelativeTime` c/ tick 1s, padrão ElapsedClock Q18; estado inicial
  neutro p/ hidratação). `parseSourcesPayload` ganhou `success_rate`
  (aditivo, zero mudança de comportamento dos demais consumidores).
  Zero dependência nova (fetch + `setInterval` da casa; SVG/texto puro,
  sem lib de chart/timer).

## Plano de Expansão (Fases)
1. ✅ Fase 1: Expandir DB de cidades — **concluído** (`data/cidades_brazil.json` tem 5.555 cidades)
2. ✅ Fase 2: Melhorias no routing — **concluído** (BBOX pré-filtrado + desvio de rota em `distance.py`)
3. ✅ Fase 3: Remover fallback sintético — **concluído** (fluxo interativo do `src/main.py` removido; CLI operou `doctor`/`prewarm`, e o `wipe` (canal de eliminação LGPD) chegou depois; sem mocks nos resultados)
4. ✅ Fase 4a: Scraper QueroPassagem, DeOnibus — **concluído** (scrapers próprios em `src/scrapers/`, testados)
5. ✅ Fase 4b: Buson, BlaBlaCar — **concluído** (implementado **sem** o pacote hydra — a dependência foi removida; scrapers próprios em `src/scrapers/`)
6. ✅ Fase 5: Atualizar testes — **concluído** (fechou com 201 testes rápidos + 4 marcados `integration` + ruff; hoje a suíte rápida tem 386, ver Qualidade)

**Adicionados nesta onda:**
- Operação do stealth: `doctor`, `prewarm`, `audit` (JSONL)
- CI/CD: GitHub Actions (`fast` + `fast-windows` + `webapp` no PR; `integration` + `e2e offline` diários). Dependabot desativado em 2026-12 — atualizações de dependência são manuais
- Ruff como padrão de lint (`[tool.ruff]` no `pyproject.toml`)

**Onda P4/P5 + UTC + cobertura (2026-12):**
- Backend (P4): streaming SSE `GET /api/search/stream` (eventos `partial`/`done`/`error`; POST `/api/search` intacto = fallback/rollback), `GET /api/sources` (saúde das 7 fontes) e segurança opcional DE-2 (`backend/security.py`, 100% stdlib: rate-limit em memória por IP, auth `X-API-Key`, security headers — env `FINDBUS_RATE_LIMIT`/`FINDBUS_API_KEY` no `.env.example`)
- CLI (PR-1): `findbus prime` (pré-estoca top rotas SP→Rio/Curitiba/BH/Fortaleza/POA p/ amanhã no cache SQLite via pipeline do /api/search; `--routes`/`--date`/`--force`; exige extra `backend`)
- Webapp (P5): render progressivo (`EventSource` + fallback POST), CSP em produção (build forçado p/ webpack), PWA offline (SW cache-first estáticos / network-first `/api/*`; registro só em produção), i18n pt/en sem dep nova (dados BRL não traduzidos), `SourcesPanel` (GET /api/sources; se oculta se ausente)
- UTC (UT-1/UT-2): estocagem de expiração (cache/config/seed) em UTC-epoch via `src/utc.py` — reprodutível entre fusos/máquinas; datas de usuário continuam DATA de calendário local; horas mudas do pacer seguem BRT (regra de negócio)
- CI (a3408fa/CV-1): actions bumpadas p/ Node 24 (`actions/checkout@v7`, `actions/setup-node@v7`, `astral-sh/setup-uv@v10.4.2`, `actions/upload-artifact@v7`) + passo de cobertura pytest-cov (2º passe `--cov=src`, observada e **não** gate) que sobe o artifact `coverage-report` (referência TOTAL 76% em 31/12/2026)

**Onda BFF (2027-01):**
- 7/7 fontes com caminho BFF: FlixBus (`global.api.flixbus.com` v4/search + autocomplete), DeOnibus (plataforma10 `SearchBusTickets` + stops), Buson (BusBud napi v3: bootstrap guest → POST `/napi/searches` → poll) e BlaBlaCar (página SSR de busca com a cache `/trip/search/v9` embutida) — cada uma com módulo `*_bff.py` (curl_cffi, zero dependência nova) e integração no `_search_sync` (BFF 1ª, fallback browser intacto); QueroPassagem já era HTTP direto
- **T14 BusBud / T15 QueroPassagem (2027-01):** BusBud (8ª fonte — domínio-mae da plataforma white-label do Buson) com caminho BFF napi v3 (reexporta o parser do `buson_bff`) + fallback Camoufox; QueroPassagem **reativada** via BFF (`queropassagem_bff.py` — `GET /search/<jwt>`, o que o HTML legado nunca expôs) + deep-link de booking; recon offline + probes; vereditos p/ GigaBus (T16) e 98,10 (T17) em `docs/`
- Suíte rápida 302 → **386** testes: +4 arquivos de teste BFF (`test_flixbus_bff.py`, `test_deonibus_bff.py`, `test_buson_bff.py`, `test_blablacar_bff.py`) + fixture `tests/fixtures/blablacar_bff_search.json` (commitada)
- `.gitignore`: evidências offline da onda (dumps JS `data/debug_*/` + listas de URLs) fora do repositório

**Onda T1–T31 (2027-01) — 31 itens em 11 agentes, integrados com gates globais:**
- **Dados (T3/T4):** `TripSegment` ganhou `amenities`/`terminal`/`original_price_brl` (+`seats_available` no DeOnibus) — campos **aditivos** (parsers preenchem onde existe, senão `None`/`[]`); guard de `travel_date` no parser FlixBus (T4 — dia afora vaza); `shape_fingerprint(payload) -> str` em `src/scrapers/utils/fingerprint.py`, exportado pelos 6 módulos BFF
- **Stealth (T1/T2/T13):** sentinela de drift BFF (evento `bff_drift` + seção no doctor + atribuição no block_detector), métricas por fonte (`path=bff|browser` + `duration_s` na auditoria) e validador multi-alvo do pool (2-3 alvos por família BFF, configurável via `stealth.validator_urls`/`validator_min_passes`)
- **Backend (T2/T7/T8/T9/T10/T11/T12):** `GET /api/sources` ganha `path_bff_ratio` + `p50_latency_s`; `GET /api/prices/history` (T7, postura local documentada); `GET /api/prices/calendar` (T8, fan-out cache-first, N<=14); combo ida&volta ±3 dias (T9, bloco aditivo, zero rede quando quente); `SearchRequest.passengers` (T10, default 1, chave de cache **aditiva** `_pN` só p/ >1); `GET/POST/DELETE /api/watches` (T11, SQLite, teto 10; **metade CLI completada na onda de fechamento** — `findbus watch add/list/check/remove` em `src/cli_watch.py`; `check --refresh` reusa o pipeline do `prime`); `price_conflict` (T12, dedupe não funde em silêncio quando mesmo (cia, horários) tem preços divergentes — marca aditiva)
- **Fontes (T14–T17):** BusBud (8ª, T14), QueroPassagem reativada via BFF (T15); GigaBus (T16) e 98,10 (T17) **não reativadas — vereditos documentados** em `docs/veredito_gigabus.md` / `docs/veredito_9810.md` (recon dos XHR; sem caminho BFF confiável); recon do XHR da qpx em `docs/recon_queropassagem.md`
- **CLI (T5/T6/T26–T28):** `findbus status` (pool + cache + fontes + alertas + capacidade diária T28), `findbus prime --smart` (T6, rotas do histórico real), `findbus report --weekly` (T26, agrega `rotation_events.jsonl`), `findbus cities --check` (T27, diff local vs IBGE)
- **Webapp (T18–T25):** estado da busca na URL (T18), favoritos/chips em localStorage (T19), grade de calendário c/ min-preço por dia consumindo T8 (T20), a11y do streaming `aria-live` + `prefers-reduced-motion` (T21), export `.ics` (T22), banner "só o mínimo" (T23), code-split do chunk inicial (T24), `SourcesPanel` c/ `path_bff_ratio`+`p50_latency_s` (T25)
- **CI/hardening (T29/T30):** custo medido em minutos/job + 2º passe de cobertura movido p/ o job diário (T29); hardening de deploy público 100% stdlib (T30, ver seção de Segurança acima)
- **Higiene (T31):** testes que escreviam em `data/stealth_state/rotation_events.jsonl` real viram p/ `tmp_path`; `data/cities.db` (órfão citado no mapa da onda) **não existia na árvore nem no histórico git — nada p/ ligar/remover** (veredicto registrado na integração)
- **N2 (inventário LGPD):** `data/search_cache.db` era um artefato órfão de 2026 (0 bytes, zero referência — o "search_cache" do `distance.py` é um dict em memória): **removido** e o inventário fechado por PADRÃO — o glob `data/*.db` do `findbus wipe` cobre qualquer `.db` legado/órfão (documentado na docstring de `wipe_targets`)
- **Fechamento pós-QA (correções dos vereditos da onda):** **T11 metade CLI** — `findbus watch add/list/check/remove` (`src/cli_watch.py`; `check --refresh` reusa o pipeline do `prime`, exit 1 = disparou); **C1** — upsert de watch p/ triplo de OUTRO watch vira `WatchConflict` → 409 (antes era 500 de `sqlite3.IntegrityError`); **C2** — capacidade diária do `findbus status` agora usa `available_healthy` do pool (antes `total_registered` — inflada ~3,5×); **P1** — `record_bff_drift` deduplica zeros com shape estável (`_last_bff_drift_shape`: mesmo shape sem chaves faltantes não re-grava — sem falso alerta nem absolvição prolongada); **P4** — a região `aria-live` do streaming existe **desde o início do loading** (antes do 1º lote, senão leitores de tela não anunciavam a 1ª chegada); **N1** — contagens de suíte recalculadas; **P2** — guard T4 do FlixBus compara o dia LOCAL da operadora (fuso da API), não o dia BRT-convertido: partida noturna de 23:40 numa cidade UTC-4 (Rio Branco, Acre) não é mais descartada como "vazamento" (`_parse_bff_datetime` devolve `(brt_naive, local_date)`); **P3** — a grade de calendário tem teto PRÓPRIO de fan-out (`CALENDAR_FANOUT_DEADLINE_S = 45s`, nunca acima do global) e o DateGrid carrega um guard de 60s/abort — a UI não segura o fetch até os 240s; o combo ida&volta (T9) continua no prazo global; **N3** — o teto de 10 watches é garantido ATOMICAMENTE no `upsert_watch` (verificação no mesmo lock + `ON CONFLICT` p/ triplo repetido; `WatchCapExceeded` → 409) — check-then-insert concorrente não estoura o teto nem vira IntegrityError

**Otimizações (2027-01): O1–O20** — 20 itens (4 dominios em paralelo + débito técnico + split do `backend/main.py`), integrados com gates globais:
- **BFF (O1,O5–O8):** teto comum de timeout HTTP (`bff_limits.py`, lido do `settings.scraping.timeout_seconds`, clamp [10,45]) — blablacar (60s→≤45s) deixa de estourar a tentativa do `safe_search`; poll napi v3 c/ teto **wall-clock 30s** (`napi_shared.poll_napi`, relógio UTC-epoch; pior caso de ~200s p/ ~30s, estouro devolve `None` = o mesmo resultado de timeout, cai no browser); **cache de processo dos stops p10 do DeOnibus** (padrão `_CITY_ID_CACHE` do FlixBus, −2 req em toda busca); **reuso da sessão DataDome** entre as 2 tentativas SSR do BlaBlaCar (um warm-up por busca); **bootstrap guest c/ TTL 15min + re-bootstrap 401/404** (`napi_shared.GuestSessionCache`) e `NAPI_CITY_ID_CACHE` **compartilhado Buson/BusBud** (mesma plataforma white-label, mesmos UUIDs de cidade).
- **Pipeline (O2–O4, em `backend/pipeline.py`):** evento SSE aditivo **`start` `{deadline_s}`** emitido ANTES do 1º partial (latência percebida de busca fria de 30-60s+ p/ 0s; o front consome p/ a previsão na região de loading `aria-live`); fase de **hubs mantém os já finalizados no estouro do timeout de 60s** (parcial honrado, log de quais sobrou) em vez de descartar tudo; **orçamento global único do combo ida&volta** (a perna de volta recebe o RESTANTE do teto, clampado nunca acima do global do search).
- **Webapp (O9–O12):** **Poppins** só `style:['normal']` (as 4 itálicas reais saíram do bundle; subset Devanagari documentado como limitação do next/font 16, sem alavanca); **SW `cache.put`/`trimCache` em try/catch próprio** (`putAndTrim` em `sw.js`) — estouro de quota (teto 50/200) não mais derruba a resposta online p/ 503 (o stream SSE segue nunca cacheado); **`memo(ResultCard)`** (a mesma ref. de `trip` pula o re-render a cada lote SSE/tecla); **retry transitório do EventSource 1-2x c/ backoff curto** (500/1500ms) ANTES do fallback POST — erro permanente/timeout seguem como antes.
- **Dados/CLI (O13,O16 + O14/O15):** **malhas 1 load + 1 save por refresh** em `fetch_cities`/`fetch_cities_fast` (antes ~9,5s de parse + ~47,5s de dump POR MUNICÍPIO num arquivo de ~175 MB); **CityRepository singleton lazy** (`src/cli_repo.get_city_repository`, reisolado por `_reset_city_repository`) — `watch add`/`prime` deixam de repagar ~0,6s de load do catálogo; **SQLite `journal_mode=WAL` + `busy_timeout(5000)` + 1 commit por scrape (`record_scrape`)** em `sqlite_cache.py`; **GC de idade 365d da `price_history` + índice `(origin,destination,travel_date)`** p/ `has_fresh_entries` (o `findbus wipe` agora varre os sidecars `*.db-wal`/`*.db-shm` — `.gitignore` idem).
- **Débito técnico (O17–O19):** **booking URL de fonte única** — `build_real_booking_url` delega aos builders que os próprios scrapers usam; a metade morta de `src/utils/booking_urls.py` (cópias divergentes com URLs obsoletas; o FlixBus já divergia) removida; **fábrica da sentinela T1** (`make_shape_fingerprint`/`make_bff_missing_keys`/`first_dict_sample` em `utils/fingerprint.py`, corta ~140 linhas duplicadas em 7 módulos BFF, hash do MESMO payload inalterado; `busbud_bff` segue o padrão de reexport do `buson_bff`); **helper `_bff_first_search` em `base.py`** (a orquestração BFF-em-1º/fallback-browser que 6 `_search_sync` duplicavam, ~180 linhas; os eventos de auditoria T1/T2 saem idênticos).
- **Split (O20):** `backend/main.py` (~1.962 linhas) → **`main.py` fino (app + middlewares/security + includes) + `pipeline.py` + `endpoints.py`**, com **re-exports íntegros** (as suítes importam de `backend.main`; zero mudança de contrato — SSE incl. o `start`, watches, calendário, T2/T7–T12, hardening T30).

**Onda 2027-01b: Dashboard de Preco + Camoufox-dev (01/01/2027):**
- **Webapp (D1–D5):** `PriceHistory` (`webapp/components/PriceHistory.tsx`) — dashboard de preço da perna IDA a partir do histórico LOCAL (`GET /api/prices/history`, T7; só leitura do SQLite, postura documentada): min/dia em barras SVG PURO + hover/tooltip + eixo BRL (D1), "menor na janela" + "viagem mais barata registrada" (travel_date do min global — não é recomendação de "quando comprar") + delta vs mediana (D2), tendência 7d vs 7d anteriores de COLETA (o chip some quando falta metade — D3), só monta na Home com resultados (a perna VOLTA fica fora de escopo, como a barra T20) + fallback silencioso 404/janela vazia/shape quebrado (D4), a11y `aria-busy`/`role="img"`/valores em texto visível (D5); i18n pt/en nos dois (dados BRL nunca traduzidos, regra da casa P5). Zero dependência nova. O rewrite de `/api/prices/history` no `next.config.js` é obrigatório: sem ele o fetch relativo 404a no servidor Next e o painel se escondia para sempre (o fallback silencioso mascararia o sintoma).
- **Camoufox-dev (C1):** o fallback de browser que quebrava ANTES de qualquer rede na máquina de dev (venv sob `Área de Trabalho` — caminho não-ASCII): o fpgen abre `values.dat.zst` via a extensão nativa `indexed_zstd` (bytes de caminho UTF-8 lidos como ANSI pelo C runtime no Windows → `ValueError: Unable to create a ZSTDSeekContext`). Fix (classe A, zero dep nova) em `src/scrapers/stealth/camoufox_fpgen.py`: **descompressão seletiva do `values.dat`** (hash conferido contra o pin do camoufox `fpgen-model.json`; os 3 `.zst` ficam INTACTOS — exigência do guard `is_pinned`; `python -m fpgen decompress` é proibido: apaga os .zst e o guard re-baixa o modelo). Reaplicar após `uv sync` — a seção **"Caminho browser"** do `findbus doctor` (`collect_browser_fallback`, 100% hermetic) detecta a regressão. Evidência de browser real: `tests/test_camoufox_fpgen_integration.py` (2 testes `integration` — smoke about:blank + 1 busca real de FlixBus; screenshots em `data/debug_camoufox_smoke/`, gitignored). Executado em 01/01/2027: o browser sube e lê a página (o fix resolveu a ruptura); challenge da fonte na rota de evidência é sinal HONESTO (o BFF segue sendo o 1º caminho), não regressão do fix.
- Contagens: suíte rápida 683 → **690** (onda +6 em `test_stealth_system.py`; fechamento pós-QA +1 doctor); webapp 141 → **162** (`price-history.test.tsx` +18; pós-QA +3 memo); `integration` 4 → **6** (+2 no smoke Camoufox).
- **Fechamento pós-QA (revisão adversarial da onda):** (1) doctor "Caminho browser" — false-positive `needs_repair` em caminho ASCII (probe do indexed_zstd ok ⇒ reclassifica p/ `ok`; o quirk só quebra em não-ASCII no Windows); (2) chip renomeado de "Melhor dia p/ comprar" p/ **"Viagem mais barata registrada"** (travel_date do min global — dado histórico local, não recomendação de "quando comprar", i18n pt/en); (3) `PriceHistory` com **`memo()`** (não re-renderiza a cada lote SSE — mesma ref. de cidades salta a execução).
- **L1 — logo da casa (2027-01, arte do usuário):** 3 variantes (preto/dourado/branco, fundo transparente; as de UI já croppadas p/ o bbox do conteúdo) em `webapp/public/logo/` — **header** de `pages/index.tsx` troca preto (tema claro) ↔ branco (tema escuro) por CSS-puro `[data-theme]` (padrão W-2; as `<img>` são decorativas, o nome vai no wordmark); a **dourada** (accent `--gold`) gera **favicon 64 + apple-touch 180 + ícones PWA 192/512** (`public/icons/`) por resampler de box em stdlib (zero dep nova) + banner do README. O favicon SVG genérico antigo saiu de `public/`; `scripts/generate_icons.py` fica só de referência. Teste hermetico: `webapp/test/logo-branding.test.tsx`.

**Onda M1 — Monitor ao vivo (2027-01, M1–M4)** — o dashboard que responde a
"achei 1 resultado, os outros provedores falharam?":
- **M2 (backend):** `GET /api/searches` — ring buffer em memória
  (`_SEARCH_LOG`, maxlen 50, patchável via facade O20) registrado em
  `_build_search_response` (POST e SSE passam por ele): origem/destino
  crú + data + `n_total` + `por_fonte` (ok/zero/erro/timeout/pulada +
  n_rotas + duracao_s — a MESMA colheita dos partials; `pulada` = nunca
  rodou no modo sequencial) + aditivos `cache_hit`/`return_date`/
  `return_total` + `erro`; **efêmero: some no restart** (postura
  documentada no endpoint + na linha vazia do painel); 200 sempre, `[]`
  honesto; sink por busca via `ContextVar` (buscas concorrentes não se
  contaminam; fan-out de calendário/prime não setam sink → não poluem).
- **M3 (backend):** `GET /api/events` — cauda do
  `data/stealth_state/rotation_events.jsonl` via `RotationAudit.tail`
  (leitor existente, só-leitura, sem lock de escrita; arquivo ausente →
  `[]`); `limit` clampado [1,200]; linhas verbatim (campos opcionais por
  tipo de evento — `signals`/`path`/`duration_s`/`shape_hash`/
  `missing_keys`). Ambos fora de `OPEN_PATHS` (com `FINDBUS_API_KEY`
  ativa, exigem `X-API-Key` — é ferramenta local de monitoramento) e
  LEITURA (memória/arquivo): nenhum tick dispara busca de operadora nem
  consome slot do pacer; rate-limit de 120/min cobre os ~24 req/min
  piores do monitor.
- **M4 (webapp):** página `/monitor` + 3 painéis (ProviderBoard ~15s /
  RecentSearches ~10s + botão manual / LiveEvents ~30s), rewrites novos
  de `/api/searches` e `/api/events` no `next.config.js` (lição D1),
  link "Monitor" no header da home, `lib/relative-time.ts` (tempo
  relativo 1s), i18n pt/en completo (paridade validada pelo tipo
  `Messages`/tsc), fallback silencioso POR PAINEL (404/shape quebrado →
  some; `[]` → vazio honesto), a11y T21 (status por TEXTO, tabela
  semântica, `aria-expanded` no expand, `aria-live` só no contador).
  Teste: `webapp/test/monitor.test.tsx` (+16, fetch mockado + fake
  timers p/ os auto-refreshes).
- **Suíte webapp: 163 → 179 testes (22 arquivos)** — `monitor.test.tsx`
  +16; suíte Python 690 → **711** (`test_search_log_events.py`, +19 —
  M1/M2/M3: ring buffer, `GET /api/searches`, `GET /api/events`).

- **Onda R1 — cobertura de operadoras (2027-01)** — resposta à cobertura
  "gigantesca": as OTAs NÃO carregam as rotas regionais curtas de
  interior (busca de 1h em 1h entre cidades pequenas); a cobertura nasce
  de **recon de dica + módulo genérico orientado a config**:
- **Recons (6 em `docs/recon_*.md`, 02/01/2027):** Expresso do Sul,
  Viação 1001 e Cometa — plataforma white-label **JCA Holding/Wemobi**
  (`api.jcatlm.com.br` — 1 API, 1 marca por `company_id` 4/2/7; auth em
  2 passos `client_credentials` PÚBLICO, TTL 3600s; e-commerce completo no
  site — veredito `bff_viavel`); **Guairá** — Viação Danúbio Azul
  (Grupo Vida) no portal white-label da ClickBus (`clientId` 10810, slugs
  ClickBus); **Águia Branca** — catálogo JSON unauth (Strapi):
  min-preço/duração/distância por rota SEM data/horários — critério CR-1
  da casa: `segments: false` (só cobertura de rota/min-preço; trecho
  completo só do motor HTML/farefinder — fica p/ R2); **Costa Verde** —
  `sem_venda_online` (domínio registrado em 2025 mas NUNCA no ar; o
  grupo Voetur é agência B2B de viagens — veredito documentado).
- **Módulo (zero dep nova):** `src/scrapers/operadora_bff.py` (fetch/parse
  por plataforma `jcatlm`/`clickbus_whitelabel`/`strapi_catalog`; auth
  jcatlm em 2 requests com cache de token por marca; devolve `None`
  honesta quando falta campo de config) + `src/scrapers/operadora.py`
  (`OperadoraScraper` por slug — BFF em 1º, Camoufox fallback intacto,
  sentinela T1 `bff_drift`; `get_operadora_scrapers()` só lista as de
  `segments: true`).
- **Config (aditiva):** seção `operadoras:` em `config/default_settings.yaml`
  (5 entradas) + `OperadoraConfig` em `src/config.py` — default vazio
  preserva o comportamento exato das 8 fontes; `PROVIDER_CLASSES`
  (fan-out do `/api/search`) **INALTERADO** — a incorporação das
  operadoras na busca da casa fica pendente (próxima onda).
- **Testes:** +42 rápidos (`test_operadora.py` +8 orquestração/registry;
  `test_operadora_bff.py` +34 fetch/parse por plataforma — hermetic) e
  +2 `integration` (`test_operadora_integration.py` — handshake jcatlm
  ao vivo + autocomplete Guairá).
- Contagens: suíte rápida 711 → **753** (752 passing + 1 skip);
  `integration` 6 → **8**; webapp: 1 ajuste colateral da onda (37560a2 —
  remoção de 2 linhas de diretiva eslint morta no `PriceHistory.tsx`,
  zero mudança de feature) + **179** testes em 22 arquivos intactos.

- Contagens atuais: suíte rápida **753** testes (752 passing + 1 skip; inclui os 20 do hermético `test_e2e.py`) + 8 `integration` + 5 e2e manuais; webapp **179** testes Vitest em 22 arquivos (`webapp/test/`)

## Hooks Configurados
- **SessionEnd**: Roda testes core ao final de cada sessão
- **PreToolUse**: Verifica testes antes de commits git
- **Stop**: Verifica se o pedido foi 100% concluído antes de finalizar

## Qualidade
- Testes core: `test_graph.py`, `test_cache.py`, `test_scraper_cache_integration.py`
- Testes anti-detecção: `test_stealth_system.py` (pool, identidades, pacer diário, prewarm, auditoria, doctor, captcha, **seção "Caminho browser" do doctor + fix fpgen não-ASCII**)
- Evidência do caminho browser (Camoufox): `test_camoufox_fpgen_integration.py` (marcado `integration` — smoke about:blank + 1 busca de browser real; fora da suíte rápida, roda no CI diário/manual; screenshots em `data/debug_camoufox_smoke/`, gitignored)
- Testes de scrapers: `test_clickbus_scraper.py`, `test_buser_scraper.py`, `test_flixbus_scraper.py`,
  `test_queropassagem_scraper.py`, `test_deonibus_scraper.py`, `test_buson_scraper.py`,
  `test_blaBLaCar_scraper.py`, `test_booking_urls.py` + testes BFF: `test_flixbus_bff.py`,
  `test_deonibus_bff.py`, `test_buson_bff.py`, `test_blablacar_bff.py`,
  `test_busbud_bff.py`, `test_queropassagem_bff.py` (fixture `tests/fixtures/blablacar_bff_search.json`)
- Testes da onda T1–T31: `test_api_prices_and_metrics.py` (T2/T7/T12 + fontes),
  `test_passengers.py` (T10), `test_prices_calendar_roundtrip.py` (T8/T9),
  `test_watches.py` (T11, + C1 WatchConflict/409), `test_cli_status.py`/`test_cli_prime.py`/`test_cli_report.py`/
  `test_cli_cities.py`/`test_cli_watch.py` (T5/T6/T26/T27 + T11-CLI fechamento), `tests/conftest.py` (T31: singleton de
  auditoria hermetizado p/ tmp)
- Testes da onda de Otimizações (O1–O20): `test_cache.py` (O14/O15: pragma WAL, `record_scrape`, GC, índice, concorrência em db tmp), `test_wipe.py` (O14: sidecars `.db-wal`/`.db-shm` no `wipe_targets`), `test_fetch_cities_malhas.py` (O13: 1 load/1 save, hermetic), `test_cli_watch.py` (O16: singleton reisolado), `test_e2e.py` (O2/O3/O4: evento SSE `start`, hubs-parcial, combo orçamento global + re-exports do split O20), `test_streaming.py` (O2) e no webapp `result-card-memo.test.tsx` (O11) + `sw-rules.test.ts` (O10) + `progressive-search.test.tsx` (O12/O2)
- Testes da onda 2027-01b: `test_stealth_system.py` (seção "Caminho browser" do doctor + fix seletivo fpgen — +6 testes, hermetic em `tmp_path`) e `test_camoufox_fpgen_integration.py` (2 testes `integration` — browser real); no webapp `price-history.test.tsx` (dashboard D1–D5 — 18 testes, fetch mockado)
- Testes da onda M1 (monitor): `test_search_log_events.py` (M1/M2/M3 — 19 testes: ring buffer do `_SEARCH_LOG`, sink via `ContextVar` no `_execute_search`, `GET /api/searches` (shape/clamp/lista nua) e `GET /api/events` (cauda `RotationAudit.tail`, tmp_path padrão T31); TestClient + `safe_search` mockado, hermetic) e no webapp `monitor.test.tsx` (+16, fetch mockado + fake timers)
- Testes da onda R1 (operadoras): `test_operadora.py` (+8 — orquestração BFF/browser/sentinela T1 + registry `get_operadora_scrapers`), `test_operadora_bff.py` (+34 — fetch/parse por plataforma `jcatlm`/`clickbus_whitelabel`/`strapi_catalog`, hermetic) e `test_operadora_integration.py` (+2 `integration` — handshake jcatlm ao vivo + autocomplete Guairá)
- E2E: `test_e2e.py` (pipeline via TestClient — hermético, **entra** no gate rápido) +
  `test_e2e_browser.py` (fluxo completo no browser, manual por padrão); o CI diário roda o
  fluxo offline com cache semeada (`tests/e2e_seed_cache.py` + `tests/test_e2e_seed_cache.py`)
  + a checagem de fluxo do Next 16 (`tests/e2e_next16_flow_check.py`)
- **Total: suíte rápida (753 testes — 752 passing + 1 skip; inclui os 20 do `test_e2e.py`) + 8 marcados `integration` (rede real / browser real — incl. os 2 do smoke Camoufox + 2 da BFF de operadoras, R1) + 5 testes no e2e de browser manual + 179 de componente da webapp (Vitest, 22 arquivos em `webapp/test/`)**
  - Rápida: `python -m pytest tests/ -q --ignore=tests/test_e2e_browser.py`
    (o `addopts` do pyproject já exclui `integration`; `test_e2e.py` é hermético e **entra** no gate)
  - Componentes (webapp): `cd webapp && npm run test` (Vitest)
  - Integração (CI diário): `python -m pytest tests/ -m integration -q`
  - E2E offline (CI diário): `python tests/e2e_seed_cache.py` (seed determinístico, rotas de ida **e** volta) → sobe a API em `:8000` e a webapp em `:3000` → `python -m pytest tests/test_e2e.py tests/test_e2e_browser.py tests/e2e_next16_flow_check.py -v` → `python tests/e2e_next16_flow_check.py` (flow check Next 16: P32/P06/a11y — script-style, executa direto; o pytest só valida o import)
- **Lint**: `python -m ruff check src/ tests/` (config em `pyproject.toml`)
- A suíte rápida + ruff devem passar antes de considerar qualquer tarefa concluída

## CI
- `.github/workflows/ci.yml` — jobs `fast` (ubuntu; suíte rápida + ruff), `fast-windows`
  (windows) e `webapp` (npm ci + next build + eslint + **Vitest** `npm run test` —
  179 testes em 22 arquivos), a cada push/PR em `main`
- `.github/workflows/integration-daily.yml` — jobs `integration` (suíte de rede real;
  **T29 (2027-01): 2º passe instrumentado de cobertura CV-1 (`--cov=src` + artifact
  `coverage-report`) AGORA roda aqui**, ANTES da suíte de rede — uma falha de rede
  não afasta o artifact) e `e2e` (offline/determinístico, cache semeada, PIDs
  registrados em `.e2e_backend.pid`/`.e2e_webapp.pid` + teardown `always()`), cron
  diário (`0 12 * * *` UTC) + dispatch
- Jobs Python usam `astral-sh/setup-uv@v10.4.2` (uv 0.12.x, Python 3.13) + `uv sync --locked`;
  jobs webapp/e2e usam `actions/setup-node@v7` (Node 24 LTS). Ações rodam em Node 24
  (bump a3408fa: `checkout@v7`, `setup-node@v7`, `setup-uv@v10.4.2`,
  `upload-artifact@v7` — detalhes e verificação em `docs/ci.md` § "Action runtimes")
- Cobertura (CV-1): medida **observada**, não gate (referência TOTAL 76% em
  31/12/2026). **T29 (2027-01): custo dos jobs medido em minutos (gh api, só
  leitura) e o 2º passe instrumentado saiu do job `fast` de PR** (~1-3 min/PR
  por um número que não gateia) **para o job diário `integration`** — detalhes
  e números em `docs/ci.md`
- Dependências atualizadas **manualmente** (dependabot desativado em 2026-12; sem PRs semanais) — pip via `uv lock`/`pyproject.toml`, npm via `webapp/package-lock.json`, actions via tags `@vN`
- `docs/ci.md` — como o CI roda + equivalentes locais
