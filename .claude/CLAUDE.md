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
- **Scrapers**: `src/scrapers/` (7 fontes: ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson, BlaBlaCar) — **7/7 com caminho BFF** (HTTP direto 1º, browser intacto como fallback):
  - ClickBus/Buser: BFF direta + browser stealth + **formulário humano** (digitação) com fallback deep-link
  - FlixBus: BFF direta (`global.api.flixbus.com` v4/search + autocomplete de cidades) + Camoufox fallback
  - DeOnibus: BFF direta (plataforma10 `SearchBusTickets` + stops) + Camoufox fallback
  - Buson: BFF direta (BusBud napi v3: bootstrap guest → POST `/napi/searches` → poll) + Camoufox fallback
  - BlaBlaCar: BFF via página SSR de busca (cache `/trip/search/v9` embutida no HTML, warm-up p/ DataDome) + Camoufox fallback
  - QueroPassagem: HTTP direto (formulário server-rendered) — Fase 4b implementada **sem** o pacote hydra (dependência removida)
  - Módulos BFF: `flixbus_bff.py`, `deonibus_bff.py`, `buson_bff.py`, `blablacar_bff.py` (curl_cffi — mesma lib da BFF do ClickBus, **zero dependência nova**)
- **API/Web**: `backend/main.py` (FastAPI, CORS restrito a localhost; extra `backend`; P4: streaming SSE `GET /api/search/stream` + `GET /api/sources` + `backend/security.py` (segurança opcional DE-2)) + `webapp/` (Next.js 16, Pages Router; P5: render progressivo EventSource, CSP em produção, PWA offline, i18n pt/en, `SourcesPanel`)
- **Anti-detecção (100% grátis, do zero)**: `src/scrapers/stealth/`
  - `exit_pool.py` — pool de proxies grátis (colheita + validação + pontuação + rotação + GC)
  - `identity.py` — identidades sintéticas (UA/viewport/WebGL/locale/sec-ch-ua/hardware coerentes)
  - `block_detector.py` — score EWMA de suspeita por IP de saída + detecção de challenge
  - `orchestrator.py` — pares (IP, identidade), cooldown, retirada de identidade queimada, fallback IP direto, auditoria
  - `prewarm.py` — pré-aquece o pool (`python -m src.scrapers.stealth.prewarm [--force]`)
  - `doctor.py` — diagnóstico do sistema (`python -m src.scrapers.stealth.doctor [--json]`)
  - `audit.py` — histórico de rotações em JSONL (`data/stealth_state/rotation_events.jsonl`)
  - `captcha.py` — resolução opcional (2captcha via `CAPTCHA_API_KEY`); sem chave, só detecta e rotaciona
  - `src/scrapers/utils/stealth.py` — pacer (ritmo humano + pausa de café; nas horas mudas: loga e **mantém as proteções** (gap mínimo, teto/hora, pausa de café), cada espera tetada em 120s e **NUNCA dorme até a janela abrir**; no CI é desligado via env `FINDBUS_PACING_DISABLED=1`) + BFF direta + comportamento (home, digitação, mouse/scroll)
- **Cache**: `src/cache/sqlite_cache.py` (TTL 6h, cache-first; **expiração estocada em UTC-epoch** — ver item a seguir)
- **Relógio/fusos (UT-1/UT-2)**: `src/utc.py` — relógio central: expirações de cache/config/seed em **UTC-epoch** (`time.time()`, reprodutível entre fusos/máquinas — é assim que o seed do e2e CI roda em qualquer runner); datas de usuário continuam **DATA de calendário local** (o "hoje" do viajante, BRT); a janela de horas mudas do pacer **segue BRT** (regra de negócio, não expiração — documentada, não migrada)
- **Segurança da API (DE-2)**: `backend/security.py` — middleware 100% stdlib (zero dependência nova), 100% opcional/leve por padrão, lido POR PEDIDO (ajustar env não exige restart):
  - **rate-limit em memória** por IP (token bucket): env `FINDBUS_RATE_LIMIT` (req/min; default 120, generoso p/ dev; valor inválido/<1 cai no default) — estouro → 429 + `Retry-After`;
  - **auth opcional**: env `FINDBUS_API_KEY` → header `X-API-Key` obrigatório em todo endpoint, **exceto** os abertos (`/api/health`, `/api/cities/search`); sem a env, nada muda;
  - **security headers** em toda resposta (incl. o streaming SSE): `nosniff` / `X-Frame-Options: DENY` / `Referrer-Policy: strict-origin-when-cross-origin` / `Cache-Control: no-store`.
  - Env de exemplo em `.env.example` (seção DE-2).
- **Config**: `config/default_settings.yaml` (seções `stealth:` e `scraping:` de ritmo), `config/hubs_coordenadas.json`
- **Dados**: `data/cidades_brazil.json` (5.555 cidades)
- **Estado stealth**: `data/stealth_state/` (pool/identidades/suspeitas/pares/eventos) + `data/browser_profile/` (ambos gerados, gitignored)
- **CI/CD**: `.github/workflows/` (`fast`, `fast-windows` e `webapp` no PR; `integration` + `e2e offline` diários), `docs/ci.md`

> Stealth é 100% grátis e construído do zero. CLI: `findbus doctor` (diagnóstico),
> `findbus prewarm` (pool quente), `findbus prime` (pré-estoca as top rotas
> SP→Rio de Janeiro/Curitiba/Belo Horizonte/Fortaleza/Porto Alegre para
> **amanhã** no cache SQLite via o MESMO pipeline do /api/search — por fonte,
> pulando entradas frescas; `--routes 'A -> B,...'` / `--date YYYY-MM-DD` /
> `--force`; exige o extra `backend`) e `findbus wipe` (canal de eliminação LGPD:
> apaga estado stealth, perfis, caches `*.db`, debug `*.html`/`*.log` e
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
  Endpoints: `POST /api/search` (intacto = fallback/rollback do streaming),
  `GET /api/search/stream` (SSE: eventos `partial`/`done`/`error`; o front
  consome via `EventSource` — GET porque `EventSource` não suporta POST;
  `done` carrega o payload IDÊNTICO ao POST; o stream sempre termina em
  exatamente um evento final e o cliente cortar cancela a busca),
  `GET /api/sources` (saúde das 7 fontes: `name`/`enabled`/`priority` da
  config + `last_success` do cache SQLite + `success_rate` da auditoria do
  stealth — `null` honesta quando o estado não existe; + `summary`),
  `GET /api/health` (sonda de liveness: 200 + `{"status": "ok"}` — minimal,
  usada pela badge do webapp e pelo CI) e `GET /api/cities/search`
  (busca por nome — usado pelo autocomplete do front).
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
- Suíte rápida 302 → **386** testes: +4 arquivos de teste BFF (`test_flixbus_bff.py`, `test_deonibus_bff.py`, `test_buson_bff.py`, `test_blablacar_bff.py`) + fixture `tests/fixtures/blablacar_bff_search.json` (commitada)
- `.gitignore`: evidências offline da onda (dumps JS `data/debug_*/` + listas de URLs) fora do repositório

- Contagens atuais: suíte rápida **386** testes (inclui os 14 do hermético `test_e2e.py`) + 4 `integration` + 5 e2e manuais; webapp **65** testes Vitest em 11 arquivos (`webapp/test/`)

## Hooks Configurados
- **SessionEnd**: Roda testes core ao final de cada sessão
- **PreToolUse**: Verifica testes antes de commits git
- **Stop**: Verifica se o pedido foi 100% concluído antes de finalizar

## Qualidade
- Testes core: `test_graph.py`, `test_cache.py`, `test_scraper_cache_integration.py`
- Testes anti-detecção: `test_stealth_system.py` (pool, identidades, pacer diário, prewarm, auditoria, doctor, captcha)
- Testes de scrapers: `test_clickbus_scraper.py`, `test_buser_scraper.py`, `test_flixbus_scraper.py`,
  `test_queropassagem_scraper.py`, `test_deonibus_scraper.py`, `test_buson_scraper.py`,
  `test_blaBLaCar_scraper.py`, `test_booking_urls.py` + testes BFF: `test_flixbus_bff.py`,
  `test_deonibus_bff.py`, `test_buson_bff.py`, `test_blablacar_bff.py` (fixture `tests/fixtures/blablacar_bff_search.json`)
- E2E: `test_e2e.py` (pipeline via TestClient — hermético, **entra** no gate rápido) +
  `test_e2e_browser.py` (fluxo completo no browser, manual por padrão); o CI diário roda o
  fluxo offline com cache semeada (`tests/e2e_seed_cache.py` + `tests/test_e2e_seed_cache.py`)
  + a checagem de fluxo do Next 16 (`tests/e2e_next16_flow_check.py`)
- **Total: suíte rápida (386 testes, inclui os 14 do `test_e2e.py`) + 4 marcados `integration` (rede real) + 5 testes no e2e de browser manual + 65 de componente da webapp (Vitest, 11 arquivos em `webapp/test/`)**
  - Rápida: `python -m pytest tests/ -q --ignore=tests/test_e2e_browser.py`
    (o `addopts` do pyproject já exclui `integration`; `test_e2e.py` é hermético e **entra** no gate)
  - Componentes (webapp): `cd webapp && npm run test` (Vitest)
  - Integração (CI diário): `python -m pytest tests/ -m integration -q`
  - E2E offline (CI diário): `python tests/e2e_seed_cache.py` (seed determinístico, rotas de ida **e** volta) → sobe a API em `:8000` e a webapp em `:3000` → `python -m pytest tests/test_e2e.py tests/test_e2e_browser.py tests/e2e_next16_flow_check.py -v` → `python tests/e2e_next16_flow_check.py` (flow check Next 16: P32/P06/a11y — script-style, executa direto; o pytest só valida o import)
- **Lint**: `python -m ruff check src/ tests/` (config em `pyproject.toml`)
- A suíte rápida + ruff devem passar antes de considerar qualquer tarefa concluída

## CI
- `.github/workflows/ci.yml` — jobs `fast` (ubuntu; suíte rápida + ruff + passo de
  cobertura CV-1 com artifact `coverage-report`), `fast-windows` (windows) e `webapp`
  (npm ci + next build + eslint + **Vitest** `npm run test` — 65 testes em 11 arquivos),
  a cada push/PR em `main`
- `.github/workflows/integration-daily.yml` — jobs `integration` (suíte de rede real) e
  `e2e` (offline/determinístico, cache semeada, PIDs registrados em `.e2e_backend.pid`/
  `.e2e_webapp.pid` + teardown `always()`), cron diário (`0 12 * * *` UTC) + dispatch
- Jobs Python usam `astral-sh/setup-uv@v10.4.2` (uv 0.12.x, Python 3.13) + `uv sync --locked`;
  jobs webapp/e2e usam `actions/setup-node@v7` (Node 24 LTS). Ações rodam em Node 24
  (bump a3408fa: `checkout@v7`, `setup-node@v7`, `setup-uv@v10.4.2`,
  `upload-artifact@v7` — detalhes e verificação em `docs/ci.md` § "Action runtimes")
- Cobertura (CV-1): 2º passe instrumentado (`--cov=src`) no job `fast` sobe
  `coverage.json` como artifact `coverage-report`; medida **observada**, não gate
  (referência TOTAL 76% em 31/12/2026)
- Dependências atualizadas **manualmente** (dependabot desativado em 2026-12; sem PRs semanais) — pip via `uv lock`/`pyproject.toml`, npm via `webapp/package-lock.json`, actions via tags `@vN`
- `docs/ci.md` — como o CI roda + equivalentes locais
