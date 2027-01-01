# FindBus — CI

GitHub Actions pipelines for FindBus. Files:

| File | Triggers | Purpose |
|---|---|---|
| `.github/workflows/ci.yml` | push / PR to `main` | Fast gates: lint + no-network test suite (linux + windows) + webapp build + component tests (vitest) |
| `.github/workflows/integration-daily.yml` | daily cron (`0 12 * * *` UTC) + manual dispatch | Real-network tests (`-m integration`) + offline/deterministic browser e2e + cobertura pytest-cov com artifact `coverage-report` (CV-1, movido p/ cá no T29/2027-01) |
| — | — | Dependency updates are **manual** (dependabot desativado em 2026-12; sem PRs semanais) |

## Design principles

- **One Python version (3.13).** The repo requires `>=3.11`; a matrix buys
  nothing and burns minutes.
- **Locked dependencies.** `uv sync --locked` installs exactly what
  `uv.lock` pins; the job fails if the lock file is out of sync with
  `pyproject.toml`. The `backend` extra (fastapi, uvicorn, requests,
  beautifulsoup4 — the API server and its test imports) is declared in
  `pyproject.toml` and resolved through the same `uv.lock`.
- **Windows parity.** The fast gates run on both `ubuntu-latest`
  (`fast`) and `windows-latest` (`fast-windows`): development happens on
  Windows, so platform-specific failures must surface in CI.
- **No `continue-on-error`.** A failed gate fails the run.
- **Cheap by default.** No unnecessary matrix; uv's cache (keyed on
  `uv.lock`) makes installs fast; the nightly integration job is the only
  one allowed to be slow (`timeout-minutes: 60`, network included).
- **Least privilege.** All fast/integration jobs run with
  `permissions: read-all` — the repo only reads itself and runs checks.

## Jobs: `fast`, `fast-windows`, `webapp` (ci.yml)

Run on every push/PR to `main` (in-flight `fast`/`fast-windows` runs on the
same ref are cancelled by newer pushes).

### `fast` (ubuntu-latest) / `fast-windows` (windows-latest)

Passos 1–3 valem para os dois jobs. **O passo antigo 4 (cobertura) foi
removido daqui no T29 (2027-01)** — o 2º passe instrumentado (`--cov=src`)
agora roda no job diário `integration` (integration-daily.yml) para manter o
gate de PR enxuto; ver "Cobertura (CV-1)" abaixo (localização + minutos
medidos).

1. `astral-sh/setup-uv@v10.4.2` (uv `0.12.x`, Python `3.13`, `enable-cache: true` keyed
   on `uv.lock`), then `uv sync --locked --extra dev --extra backend` —
   locked env + dev extras
   (pytest, ruff, black) + backend extra (fastapi & friends). Needed even at
   collection time: `tests/test_api_search.py` imports `fastapi` (the test
   itself is marker-excluded from the fast suite, but pytest still imports
   the module).
2. **Lint gate:** `ruff check src/ tests/` — uses the repository's
   `[tool.ruff]` configuration (`select = E,F,I,UP,B` + curated ignore
   list). The full configured rule set is clean locally; the old narrowed
   `--select "E9,F821,F63"` subset was removed with it.
3. **Fast test suite:**
   `pytest tests/ -q --ignore=tests/test_e2e_browser.py`
   — everything except real-network tests (excluded by the
   `-m 'not integration'` addopt in `pyproject.toml`) and the browser e2e
   script `test_e2e_browser.py` (script-style; needs both running servers
   and a browser). `test_e2e.py` **is** in the gate: it is the hermetic
   TestClient contract suite (safe_search monkeypatched, no network, ~2s),
   so regressions in the `/api/search` contract block PRs instead of
   waiting for the nightly job (BE-5). The hermetic `test_e2e.py` (14
   contract tests, ~2s) is now part of the PR gate; the
   `integration`-marked tests (real network) and `test_e2e_browser.py`
   (needs servers + a browser) keep running in the nightly job instead.
   The fast suite stays seconds on a runner (the test count grows with
   the repo — 302 at the time of writing, plus 4 `integration`-marked
   tests deselected by the addopt).
4. **Cobertura — movido para o job diário (T29, 2027-01):** este passo não
   existe mais em `ci.yml`. O 2º passe instrumentado da suíte rápida
   (`--cov=src`, artifact `coverage-report`) rodou no PR a cada push/PR
   (~1–3 min de job extra medidos); a cobertura é observada e **não é
   gate**, então o custo de PR não se justificava. Ele agora roda no job
   diário `integration` (`integration-daily.yml`), ANTES da suíte de rede
   real (uma falha de rede não afasta o artifact de cobertura). Ver a
   seção "Cobertura (CV-1)" — lá está a localização nova + a medição de
   minutos por job.

### `webapp` (ubuntu-latest)

Node 24 LTS runner (alinhado com `@types/node` ^24 do `webapp/package.json`;
Next.js `engines` floor: `>=20.9.0`):

1. `npm ci` in `webapp/` — installs against the committed
   `webapp/package-lock.json` (npm cache keyed on that file).
2. `npm run build` — production Next.js build (`next build`).
3. `npm run lint` — `eslint .` (ESLint 9 flat config in
   `webapp/eslint.config.mjs`). The `lint` script is present in
   `webapp/package.json`, so this step runs for real; a `typecheck`
   script (`tsc --noEmit`) also exists but is not part of the CI gate.
4. `npm run test` — component tests (Vitest + @testing-library/react +
   jsdom, configured in `webapp/vitest.config.mts`; tests live in
   `webapp/test/` — 65 testes em 11 arquivos em 31/12/2026). No JS test
   runner existed before the FE-1 QA wave — the webapp gate was build +
   lint only. The `test` script is `vitest run` (single pass, CI-friendly).

## Job: `integration` (integration-daily.yml)

Runs nightly at 12:00 UTC and on manual dispatch (`workflow_dispatch`).
The daily cron is isolated from the PR flow so a push never cancels an
in-flight nightly run (different concurrency groups).

1. `uv sync --locked --extra dev --extra backend` — same environment as the
   fast jobs.
2. Browser binaries for the stealth orchestrator's fallbacks (job pinned to
   `ubuntu-24.04`: on ubuntu-latest/26.04 the plain `libasound2` no longer
   resolves — the apt list uses `libasound2t64`):
   - `python -m patchright install-deps chromium` (system libraries)
   - `python -m patchright install chromium` (chromium binary)
   - `python -m camoufox fetch` (Camoufox, a stealth Firefox build)
   - apt packages for Firefox-family runtime libs on the headless runner
3. `pytest tests/ -m integration -q` — only the tests explicitly marked
   `integration` (currently: the real API search in `test_api_search.py`
   and three real FlixBus cases). `timeout-minutes: 60` because this hits
   the real network through the scrapers; a single red daily run does not
   block merges. The job sets `FINDBUS_PACING_DISABLED=1` so the human
   pacer (quiet-hours/coffee/cap waits) does not block the suite for hours
   when the run lands in the quiet window (01–06); production default is
   unchanged (flag off).

### `e2e` job — offline/deterministic browser flow

`tests/test_e2e_browser.py` is a script-style browser test that drives the
Next.js frontend (`webapp/`) against `http://localhost:3000` while the
backend API is up on `:8000`. It runs on the **same daily cron + manual
dispatch** as `integration`, but it is **offline and deterministic**: no
scraper touches the real OTAs and the proxy pool is never burned.

The e2e job also sets `FINDBUS_PACING_DISABLED=1` (defensive: the cached
path skips the pacer, but any cache miss would run a real scrape).

How it stays offline — the search results come from a **seeded scraper
cache** (`data/scraper_cache.db`), not from the network:

1. `uv run python tests/e2e_seed_cache.py` inserts deterministic
   `TripSegment`s for the routes/dates the browser test exercises
   (`São Paulo → Curitiba` and `São Paulo → Rio de Janeiro`, plus their
   return legs `Curitiba → São Paulo` and `Rio de Janeiro → São Paulo` —
   the round-trip flow, P06, `return_date`, stays offline), for *today*
   and *tomorrow* — the front defaults its departure date to "today" via
   `new Date()`, and the extra day covers a runner that rolls over UTC
   midnight). Timestamps are written "now", so they are fresh within the
   cache TTL (`settings.scraping.cache_ttl_hours`, 6h). The seed covers
   direct legs for every enabled provider **and** the legs of the top hub
   (the API only checks the closest hub once it has ≥15 direct trips, and
   the seed provides 21), so even the combined-route path is a cache hit.
2. Both servers start: `uvicorn backend.main:app` on `:8000` and
   `next start -H 127.0.0.1` on `:3000` (SEC-3: `next start` binds
   0.0.0.0 by default — the explicit `-H` keeps the app local-first and
   stops the runner's whole network from hitting the expensive,
   unauthenticated scraper rewrites), each with its PID registered in
   `.e2e_backend.pid` / `.e2e_webapp.pid` and a short curl health retry.
3. `uv run pytest tests/test_e2e.py tests/test_e2e_browser.py tests/e2e_next16_flow_check.py -v`
   runs the hermetic TestClient pipeline test plus the full browser flow.
   `tests/e2e_next16_flow_check.py` is versioned (exception
   `!tests/e2e_next16_flow_check.py` in `.gitignore`, next to
   `e2e_seed_cache.py`) and sits in the pytest list so its module-level
   import is exercised at collection — but it is **script-style**
   (a `main()` with verdicts, no `test_*` functions), so pytest collects 0
   tests from it.
4. `uv run python tests/e2e_next16_flow_check.py` runs the flow checks
   themselves: (a) valid search produces results, (b) the "Cancelar busca"
   button (P32) is visible during loading and the cancel leads to the
   "Busca cancelada" state, (c) ida & volta (P06) via DateGrid with a
   non-empty `return_routes` in the JSON, (d) a11y (combobox/aria-expanded,
   labeled selects, `role=dialog` modal). Screenshots land in
   `screenshots/` (gitignored; the runner is ephemeral).
5. An `always()` teardown kills **only** the two registered PIDs.

Job steps: check out → `astral-sh/setup-uv@v10.4.2` (Python 3.13, same pattern
as the fast job) → `uv sync --locked --extra dev --extra backend` →
Playwright
Chromium (`install-deps` + `install`) → seed → backend → webapp
(`npm ci` + `npm run build` + `next start -H 127.0.0.1 -p 3000`) → e2e
suite (pytest with `test_e2e.py`, `test_e2e_browser.py` and the
`e2e_next16_flow_check.py` module import) → Next 16 flow check
(`uv run python tests/e2e_next16_flow_check.py`) → teardown.

## Action runtimes (Node 24)

Em 2026-12 o runtime **Node.js 20** dos runners foi deprecated: ações
que rodam em `node20` passaram a emitir o warning "Node.js 20 is
deprecated" em todo run. Todos os `uses:` dos dois workflows foram
subidos para majors que rodam em **node24** (CI-1, 2026-12):

| Ação | Antes | Agora | Runtime verificado |
|---|---|---|---|
| `actions/checkout` | `@v4` | `@v7` | node24 |
| `actions/setup-node` | `@v4` | `@v7` | node24 |
| `astral-sh/setup-uv` | `@v5` | `@v10.4.2` (pin exato) | node24 |
| `actions/upload-artifact` | (não usávamos) | `@v7` (novo, step de coverage) | node24 |

**Como foi verificado:** o campo `runs.using` do `action.yml` de cada
tag (fontes: `github.com/<repo>/releases` e o `action.yml` de cada tag,
confere-se 2026-12-31):

- `actions/checkout`: `v5`/`v6`/`v7` = `node24`; `v4` = `node20` (deprecated).
- `actions/setup-node`: `v5`/`v6`/`v7` = `node24`; `v4` = `node20` (deprecated).
- `astral-sh/setup-uv`: `v7`+ = `node24`; **`v6` e abaixo = `node20`** — por
  isso o bump é p/ major 7+, não p/ "a menor tag mais alta".
- `actions/upload-artifact`: `v6`/`v7` = `node24`; `v5` = `node20`.

**Decisões:**

- `setup-uv` parou de publicar tag "crua" de major depois de `v7`
  (só existem `v4`…`v7` sem sufixo; `v8`/`v9`/`v10` existem apenas
  como `vX.Y.Z`). O workflow usa o **pin exato `@v10.4.2`** (tag mais
  recente do repo): reproduzível, alinhado com a filosofia
  `uv sync --locked`. Atualização futura: trocar o número exato.
- Inputs em uso continuam estáveis nos majors escolhidos:
  `version`/`python-version`/`enable-cache` (setup-uv),
  `node-version`/`cache`/`cache-dependency-path` (setup-node),
  `name`/`path` (upload-artifact).
- Breaking changes conferidas nos majors pulados:
  - `setup-uv` v9.0.0: default de `prune-cache` → `false` (o save do
    cache retém versões de Python não usadas — só o tamanho do cache
    muda, não a correção).
  - `setup-uv` v10.0.0: cache automático desligado em "sensitive
    events" (medida de segurança) — não afeta `push` em `main` nem o
    cron (ambos usam `enable-cache: true` de propósito).
  - `checkout` v7.0.0: bloqueia checkout de PR de fork em
    `pull_request_target`/`workflow_run` (supply-chain) — nossos
    triggers são `push`/`pull_request`, fora do alcance; e o workflow
    não consome secrets (`permissions: read-all`).
- **Regra de manutenção:** se a tag mais recente de alguma ação ainda
  não rodar em node24, mantém-se a tag atual e documenta-se o motivo
  aqui (sem "fingir" um bump).

## Cobertura (CV-1)

- `pytest-cov` entrou no extra `dev` do `pyproject.toml` (floor
  `pytest-cov>=7.0.0`; o `uv.lock` resolve `pytest-cov 7.1.0` +
  `coverage 7.18.1`). A suíte padrão **segue sem `--cov`**: o
  `[tool.pytest] addopts` continua apenas `-m 'not integration'` —
  o gate rápido (passo 3 acima) não paga overhead de medição e
  cobertura **não é floor/gate**: o % é observado, não bloqueante.
- **T29 (2027-01): localização atual do alvo explícito.** O 2º passe
  instrumentado (`--cov=src`) foi **removido do job `fast` de PR**
  (`ci.yml`) e movido para o job diário **`integration`**
  (`integration-daily.yml`), rodando **antes** da suíte de rede real
  (uma falha de rede não afasta o artifact). O artifact continua
  `coverage-report` (o mesmo nome, agora sob o run diário) via
  `actions/upload-artifact@v7`.

**Medição de custo por job (T29 — `gh api`, leitura de ~10 runs por
workflow, 2027-01-01):**

| Job (workflow) | min | mediana | máx | n |
|---|---|---|---|---|
| `fast` (ci.yml) | 0.5 | 0.7 | 1.2 | 10 |
| `fast-windows` (ci.yml) | 0.9 | 1.1 | 1.4 | 10 |
| `webapp` (ci.yml) | 0.4 | 0.6 | 0.7 | 10 |
| `integration` (diário) | 7.6 (sucesso) | 8.8 | 16.7 | 10 |
| `e2e` (diário) | 1.7 | 2.1 | 2.3 | 8 |

- O job `fast` ubuntu (0.5–1.2 min, mediana 0.7) era medido COM o 2º
  passe instrumentado incluído; a API não expõe duração por passo
  (`steps` chega vazio), então a economia por PR fica da ordem de um
  passe extra da suíte rápida (a referência antiga citava ~1–3 min no
  runner; o job medido total ~0.7 min sugere bem menos na prática com
  o cache do uv). A referência nova sai no primeiro run diário pós-T29.
- O job diário `integration` (mediana ~9 min, rede real; 2 runs de
  falha <0.2 min e 1 cancelado a 30 min na janela medida) ganha o passe
  de cobertura dentro do orçamento `timeout-minutes: 60` com folga.

**Como ler o artifact** (em qualquer run diário do `integration`, 12:00 UTC):

1. Na página do run, seção *Artifacts* → baixar **`coverage-report`**
   (contém `coverage.json`).
2. `coverage.json` é o formato padrão da coverage.py:
   - `% global` → `totals.percent_covered`;
   - `% por arquivo/módulo` → `files["src/..."].summary.percent_covered`
     (arquivos com 100% podem sumir do relatório `term` — o `skip-covered`
     lista só o que cobre abaixo de 100%).
3. Atalho num terminal:
   - % global:
     `python -c "import json; print(json.load(open('coverage.json'))['totals']['percent_covered'], '%')" `
   - 5 piores módulos:
     ```bash
     python - <<'EOF'
     import json
     files = json.load(open('coverage.json'))['files']
     worst = sorted(files.items(), key=lambda kv: kv[1]['summary']['percent_covered'])
     for path, info in worst[:5]:
         print(f"{info['summary']['percent_covered']:5.1f}%  {path}")
     EOF
     ```

**Medida de referência local (2026-12-31, suíte de 302 testes verde):**
TOTAL **76%** (2849 stmts, 694 missed); piores módulos:
`src/scrapers/clickbus.py` 49%, `src/scrapers/stealth/doctor.py` 51%,
`src/scrapers/stealth/captcha.py` 52%, `src/scrapers/buser.py` 54%,
`src/scrapers/stealth/exit_pool.py` 58% — os primeiros são esperados
(`clickbus` tem o formulário-humano com fallbacks que só a suíte de
integração exercita de verdade; `src/main.py` está a 89% após o PR-1
com `findbus prime`).

## Local equivalents

```bash
# 1. Environment (mirrors the CI setup)
uv sync --locked --extra dev --extra backend

# 2. Lint gate (repo [tool.ruff] config)
uv run ruff check src/ tests/

# 3. Fast suite (hermetic test_e2e.py in; browser e2e out)
uv run pytest tests/ -q --ignore=tests/test_e2e_browser.py

# 3b. Coverage (CV-1 — T29: alvo diário no job `integration` de
#     integration-daily.yml, não mais no `fast` de PR; escreve
#     coverage.json na raiz do repo: artifact gerado, revise os
#     números e apague — não commite)
uv run pytest tests/ --cov=src --cov-report=term:skip-covered --cov-report=json:coverage.json -q --ignore=tests/test_e2e_browser.py

# 4. Webapp build + component tests
cd webapp && npm ci && npm run build && npm run lint && npm run test

# 5. Integration suite (needs network; browsers optional but recommended)
uv run python -m patchright install chromium   # if available locally
uv run python -m camoufox fetch
uv run pytest tests/ -m integration -q

# 6. Offline/deterministic e2e (mirrors the `e2e` CI job, no real network):
#    seed the cache, start both servers, then run the suite.
uv run python tests/e2e_seed_cache.py                      # a) deterministic seed
uv run uvicorn backend.main:app --host 127.0.0.1 --port 8000 &  # b) API on :8000
cd webapp && npm ci && npm run build && npm run start -- -p 3000 & # c) front on :3000
uv run python -m playwright install chromium   # one-time (browser half)
uv run pytest tests/test_e2e.py tests/test_e2e_browser.py tests/e2e_next16_flow_check.py -v  # d) suite (repo root)
uv run python tests/e2e_next16_flow_check.py  # e) flow check Next 16 (P32/P06/a11y; exit 0 = ok)
# The CI job registers the two server PIDs in `.e2e_backend.pid` /
# `.e2e_webapp.pid` and an `always()` teardown kills only those PIDs.
#
# Two pitfalls that caused FALSE failures on a runner (E2E-1 / E2E-2):
#  * (E2E-2) the `--` after `npm run start` is mandatory: without it,
#    npm 11 consumes `-p` as its own `--prefix` and fails with
#    "Invalid project directory". Only `npm run start -- -p 3000`
#    reaches `next start`.
#  * (E2E-1) make sure the build is FRESH before starting: a stale
#    `.next` (interrupted build, OneDrive sync) makes the manifests
#    (_buildManifest/_ssgManifest/_clientMiddlewareManifest) 404 and two
#    browser tests fail for nothing — a rebuild
#    (`cd webapp && npm run build`, or `rm -rf .next && npm run build`)
#    fixes it. The CI never sees this because it always builds.
```

## Dependabot (desativado)

Dependabot foi **desativado de propósito** em 2026-12 (`.github/dependabot.yml`
foi removido; os PRs semanais de atualização pararam). Não há mais PRs
automáticos de dependência.

Dependências são atualizadas **manualmente**, quando necessário:
- **pip** — `pyproject.toml` (deps core + extra `backend`: fastapi, uvicorn,
  requests, beautifulsoup4). Após mudar versão: `uv lock` (o `uv.lock` é a
  fonte da verdade; `uv lock --check` no CI garante coerência).
- **npm** — `webapp/package-lock.json` (rodar `npm install <pkg>@<ver>` em `webapp/`).
- **github-actions** — atualizar as tags dos actions nos workflows quando
  quiser: a maioria usa major tag (`@vN`); `astral-sh/setup-uv` usa pin
  exato `@vX.Y.Z` (o repo não publica mais major tag "crua" — ver
  "Action runtimes (Node 24)").

Para reativar atualizações automáticas no futuro: recriar um
`.github/dependabot.yml` com os ecossistemas `pip` (diretório `/`,
`pyproject.toml`), `npm` (diretório `/webapp`) e `github-actions` (diretório `/`).
