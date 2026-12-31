# AGENTS.md - FindBus Project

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
- **Scrapers**: `src/scrapers/` (7 fontes: ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson, BlaBlaCar)
  - ClickBus/Buser: BFF direta + browser stealth + **formulário humano** (digitação) com fallback deep-link
  - FlixBus: Camoufox + identidade + formulário
  - QueroPassagem/DeOnibus/Buson/BlaBlaCar: scrapers próprios — Fase 4b implementada **sem** o pacote hydra (dependência removida)
- **API/Web**: `backend/main.py` (FastAPI, CORS restrito a localhost; extra `backend`) + `webapp/` (Next.js 16, Pages Router)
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
- **Cache**: `src/cache/sqlite_cache.py`
- **Config**: `config/default_settings.yaml` (seções `stealth:` e `scraping:` de ritmo), `config/hubs_coordenadas.json`
- **Dados**: `data/cidades_brazil.json` (5.555 cidades)
- **Estado stealth**: `data/stealth_state/` (pool/identidades/suspeitas/pares/eventos) + `data/browser_profile/` (ambos gerados, gitignored)
- **CI/CD**: `.github/workflows/` (`fast`, `fast-windows` e `webapp` no PR; `integration` + `e2e offline` diários), `docs/ci.md`

> Stealth é 100% grátis e construído do zero. CLI: `findbus doctor` (diagnóstico),
> `findbus prewarm` (pool quente) e `findbus wipe` (canal de eliminação LGPD:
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
  Endpoints: `POST /api/search`, `GET /api/health` (sonda de liveness: 200 +
  `{"status": "ok"}` — usada pela badge do webapp e pelo CI), `GET /api/cities`
  e `GET /api/cities/search`.
- Webapp: `cd webapp && npm ci && npm run dev` (ou `npm run build && npm start`).
  Env var (exemplo em `webapp/.env.example`): `API_BASE_INTERNAL` (rewrites do
  `next.config.js`) — default `http://127.0.0.1:8000`. O fetch do browser é
  relativo (`/api/*`) e é reescrito no servidor (Next) — não existe variável
  `NEXT_PUBLIC_` (o front não lê `process.env`).

## Plano de Expansão (Fases)
1. ✅ Fase 1: Expandir DB de cidades — **concluído** (`data/cidades_brazil.json` tem 5.555 cidades)
2. ✅ Fase 2: Melhorias no routing — **concluído** (BBOX pré-filtrado + desvio de rota em `distance.py`)
3. ✅ Fase 3: Remover fallback sintético — **concluído** (fluxo interativo do `src/main.py` removido; CLI operou `doctor`/`prewarm`, e o `wipe` (canal de eliminação LGPD) chegou depois; sem mocks nos resultados)
4. ✅ Fase 4a: Scraper QueroPassagem, DeOnibus — **concluído** (scrapers próprios em `src/scrapers/`, testados)
5. ✅ Fase 4b: Buson, BlaBlaCar — **concluído** (implementado **sem** o pacote hydra — a dependência foi removida; scrapers próprios em `src/scrapers/`)
6. ✅ Fase 5: Atualizar testes — **concluído** (201 testes rápidos + 4 marcados `integration` + ruff)

**Adicionados nesta onda:**
- Operação do stealth: `doctor`, `prewarm`, `audit` (JSONL)
- CI/CD: GitHub Actions (`fast` + `fast-windows` + `webapp` no PR; `integration` + `e2e offline` diários). Dependabot desativado em 2026-12 — atualizações de dependência são manuais
- Ruff como padrão de lint (`[tool.ruff]` no `pyproject.toml`)

## Hooks Configurados
- **SessionEnd**: Roda testes core ao final de cada sessão
- **PreToolUse**: Verifica testes antes de commits git
- **Stop**: Verifica se o pedido foi 100% concluído antes de finalizar

## Qualidade
- Testes core: `test_graph.py`, `test_cache.py`, `test_scraper_cache_integration.py`
- Testes anti-detecção: `test_stealth_system.py` (pool, identidades, pacer diário, prewarm, auditoria, doctor, captcha)
- Testes de scrapers: `test_clickbus_scraper.py`, `test_buser_scraper.py`, `test_flixbus_scraper.py`,
  `test_queropassagem_scraper.py`, `test_deonibus_scraper.py`, `test_buson_scraper.py`,
  `test_blaBLaCar_scraper.py`, `test_booking_urls.py`
- E2E: `test_e2e.py` (pipeline via TestClient — hermético, **entra** no gate rápido) +
  `test_e2e_browser.py` (fluxo completo no browser, manual por padrão); o CI diário roda o
  fluxo offline com cache semeada (`tests/e2e_seed_cache.py` + `tests/test_e2e_seed_cache.py`)
  + a checagem de fluxo do Next 16 (`tests/e2e_next16_flow_check.py`)
- **Total: suíte rápida (245 testes, inclui os 14 do `test_e2e.py`) + 4 marcados `integration` (rede real) + 5 testes no e2e de browser manual + 42 de componente da webapp (Vitest, `webapp/test/`)**
  - Rápida: `python -m pytest tests/ -q --ignore=tests/test_e2e_browser.py`
    (o `addopts` do pyproject já exclui `integration`; `test_e2e.py` é hermético e **entra** no gate)
  - Componentes (webapp): `cd webapp && npm run test` (Vitest)
  - Integração (CI diário): `python -m pytest tests/ -m integration -q`
  - E2E offline (CI diário): `python tests/e2e_seed_cache.py` (seed determinístico, rotas de ida **e** volta) → sobe a API em `:8000` e a webapp em `:3000` → `python -m pytest tests/test_e2e.py tests/test_e2e_browser.py tests/e2e_next16_flow_check.py -v` → `python tests/e2e_next16_flow_check.py` (flow check Next 16: P32/P06/a11y — script-style, executa direto; o pytest só valida o import)
- **Lint**: `python -m ruff check src/ tests/` (config em `pyproject.toml`)
- A suíte rápida + ruff devem passar antes de considerar qualquer tarefa concluída

## CI
- `.github/workflows/ci.yml` — jobs `fast` (ubuntu), `fast-windows` (windows) e `webapp`
  (npm ci + next build + eslint + **Vitest** `npm run test`), a cada push/PR em `main`
- `.github/workflows/integration-daily.yml` — jobs `integration` (suíte de rede real) e
  `e2e` (offline/determinístico, cache semeada, PIDs registrados em `.e2e_backend.pid`/
  `.e2e_webapp.pid` + teardown `always()`), cron diário (`0 12 * * *` UTC) + dispatch
- Jobs Python usam `astral-sh/setup-uv@v5` (uv 0.12.x, Python 3.13) + `uv sync --locked`;
  jobs webapp/e2e usam `actions/setup-node@v4` (Node 24 LTS)
- Dependências atualizadas **manualmente** (dependabot desativado em 2026-12; sem PRs semanais) — pip via `uv lock`/`pyproject.toml`, npm via `webapp/package-lock.json`, actions via tags `@vN`
- `docs/ci.md` — como o CI roda + equivalentes locais
