# FindBus — Buscador Inteligente de Passagens de Ônibus

> Encontre a melhor viagem de ônibus no Brasil. Compare preços entre operadores e descubra rotas com escala que custam **muito menos** que a viagem direta.

## 📋 Sumário

- [O que é](#o-que-é)
- [Como funciona](#como-funciona)
- [Tecnologias usadas](#tecnologias-usadas)
- [Arquitetura do projeto](#arquitetura-do-projeto)
- [Sistema anti-detecção](#sistema-anti-detecção-100-grátis-construído-do-zero)
- [Privacidade & LGPD](#privacidade--lgpd)
- [Requisitos](#requisitos)
- [Instalação](#instalação)
- [Uso](#uso)
- [Testes](#testes)
- [Progresso atual](#progresso-atual)
- [Melhorias futuras](#melhorias-futuras)
- [Contribuindo](#contribuindo)

---

## O que é

**FindBus** é um buscador de passagens de ônibus local-first que:

- Raspa preços de **7 operadoras** (ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson, BlaBlaCar)
- Calcula **rotas com escala** para encontrar economias de até 80%
- Tem **sistema anti-detecção 100% grátis** construído do zero — nenhum proxy pago, VPN ou API de scraping
- Funciona **offline** para o cálculo de rotas — só consulta as operadoras quando precisa de dados novos
- Tem **interface web** (Next.js) e **API** (FastAPI)

### Principais funcionalidades

- Busca por origem, destino e data
- Comparação de preços entre múltiplas operadoras
- Sugestão automática de rotas com escala (hubs como São Paulo, Campinas, Belo Horizonte)
- Cálculo de economia em relação à viagem direta
- Filtros por preço, horário e operadora
- Ordenação por menor preço, duração ou economia

---

## Como funciona

```
Usuário digita: Ribeirão Preto → Curitiba, 25/12/2026
         ↓
[1] Resolve as cidades (nome + estado)
         ↓
[2] Verifica o cache local (buscas repetidas não saem pra rede)
         ↓
[3] Calcula a distância direta (Haversine) e hubs possíveis
         ↓
[4] Dispara os scrapers em paralelo — cada um através do
    sistema anti-detecção (par IP + identidade + ritmo humano)
         ↓
[5] Combina trechos (A→Hub + Hub→B) e calcula a economia
         ↓
[6] Ordena por preço e exibe os resultados
```

| Rota | Direto | Com escala | Economia |
|------|--------|------------|----------|
| Ribeirão Preto → Curitiba | R$ 180,00 | R$ 142,00 (via São Paulo) | **-R$ 38,00 (21%)** |
| São Paulo → Belo Horizonte | R$ 95,00 | R$ 78,00 (via Barreiro) | **-R$ 17,00 (18%)** |

---

## Tecnologias usadas

| Camada | Tecnologia |
|--------|------------|
| **Backend** | FastAPI + Python 3.11+ (CI roda com 3.13) |
| **Frontend** | Next.js 16 + React 19 + TypeScript 6 + Tailwind CSS 4 |
| **Scraping** | Patchright (Chromium stealth — ClickBus, Buser) + Camoufox (Firefox stealth — FlixBus) |
| **HTTP com fingerprint** | curl_cffi (TLS de navegador, usado na BFF direta do ClickBus) |
| **Banco de dados** | SQLite (cache de resultados, TTL configurável) |
| **Rotas** | NetworkX (grafo de hubs) + distância Haversine |
| **Cidades** | `data/cidades_brazil.json` com slugs normalizados por operadora |

---

## Arquitetura do projeto

```
findbus/
├── backend/                  # API FastAPI (rotas da API)
│   ├── main.py               # Endpoints /api/search, /api/cities, /api/cities/search (roda em 127.0.0.1:8000)
│   ├── run_server.bat        # atalho Windows (PYTHONPATH + python backend/main.py)
│   ├── run_server.sh         # atalho Linux/Mac
│   └── scripts/              # scripts de coleta/diagnóstico versionados (fetch_cities*, generate_major_cities.py, diagnose_scrapers.py; probes ad-hoc `probe_*.py` ficam gitignored)
├── src/
│   ├── main.py               # CLI do stealth (subcomandos: findbus doctor / findbus prewarm / findbus wipe)
│   │                         #   o modo interativo de busca foi removido (Fase 3)
│   ├── config.py             # Settings (YAML + env)
│   ├── core/
│   │   ├── models.py         # City, TripSegment, RouteOption
│   │   ├── distance.py       # Haversine, hubs, BBOX pré-filtrado + desvio de rota
│   │   └── graph.py          # Cálculo de rotas (combinação de trechos)
│   ├── scrapers/
│   │   ├── base.py           # Cache-first + contrato dos scrapers
│   │   ├── clickbus.py       # BFF direta (curl_cffi) + browser stealth + formulário humano
│   │   ├── buser.py          # NUXT/DOM via browser stealth + formulário humano
│   │   ├── flixbus.py        # Camoufox + identidade + formulário
│   │   ├── queropassagem.py / deonibus.py / buson.py / blablacar.py
│   │   │                     # scrapers próprios (Fase 4b sem o pacote hydra — removido)
│   │   ├── stealth/          # ★ Sistema anti-detecção
│   │   │   ├── exit_pool.py       # pool de saídas IP grátis (colhe/valida/pune/GC)
│   │   │   ├── identity.py        # identidades sintéticas coerentes
│   │   │   ├── block_detector.py  # sinais de bloqueio + score EWMA por IP
│   │   │   ├── orchestrator.py    # pares IP↔identidade, cooldown, fallback, auditoria
│   │   │   ├── prewarm.py         # pré-aquece o pool (python -m ...prewarm)
│   │   │   ├── doctor.py          # diagnóstico (findbus doctor / python -m ...doctor)
│   │   │   ├── audit.py           # histórico de rotações em JSONL
│   │   │   └── captcha.py         # resolução opcional (2captcha via env)
│   │   └── utils/
│   │       ├── stealth.py            # pacer (ritmo/ciclo) + BFF + comportamento humano
│   │       └── slugify.py
│   └── cache/
│       └── sqlite_cache.py   # cache SQLite com TTL
├── .github/
│   └── workflows/            # CI: fast, fast-windows e webapp (PR) + integration e e2e offline (diário)
├── webapp/                   # Frontend Next.js (env em webapp/.env.example)
├── docs/
│   ├── ci.md                 # como o CI roda + equivalentes locais
│   └── archive/              # obsoletos (expansion-plan.md arquivado em 2026-12-28; demo.py em 2026-12-30)
├── config/
│   ├── default_settings.yaml # seções app:, scraping:, stealth:, rules:, sources:
│   └── hubs_coordenadas.json # hubs de escala e coordenadas
├── data/
│   ├── cidades_brazil.json   # base de cidades com slugs (5.555)
│   ├── scraper_cache.db      # cache SQLite de resultados (gerado; semeado no e2e offline)
│   ├── stealth_state/        # estado do stealth (gerado, não versionado)
│   │   └── rotation_events.jsonl  # histórico de rotações (gerado)
│   └── browser_profile/      # perfis por identidade (gerado, não versionado)
├── scripts/                  # one-shots versionados (dedup_cities.py, probes _probe_*.py, qa_manual_simulation.py, run_browser_test.py)
└── tests/                    # suíte rápida (246, inclui o test_e2e.py hermético) + 4 `integration` (rede) + 5 e2e manuais de browser; a webapp tem 42 testes próprios em `webapp/test/` (Vitest)
```

---

## Sistema anti-detecção (100% grátis, construído do zero)

Cada busca sai por um **par (IP de saída, identidade sintética)** que o orquestrador
monta a cada vez, rotaciona automaticamente e pune quem falha. Nenhum componente
pago: o pool de IP é colhido de listas públicas, validado contra o alvo real e
pontuado; as "pessoas" são fingerprints sintéticos coerentes.

| Camada | Arquivo | O que faz |
|---|---|---|
| **ExitManager** | `stealth/exit_pool.py` | Colhe proxies grátis (HTTP+SOCKS), valida contra o alvo, pontua, rotaciona, pune (cooldown/blacklist), GC de mortos, latência no desempate |
| **IdentityManager** | `stealth/identity.py` | Gera "pessoas" com UA/viewport/WebGL/locale/`sec-ch-ua`/hardware coerentes; retira a que queima |
| **BlockDetector** | `stealth/block_detector.py` | Sinais (4xx, challenge, 0 trechos, timeout) → score de suspeita EWMA por IP |
| **RotationPolicy** | `stealth/orchestrator.py` | Pares IP↔identidade, teto aleatório por par, cooldown, retry por IP direto |
| **Pacer** | `utils/stealth.py` | Intervalo 3–8s, teto/hora, **horas mudas** (01–06h: loga e mantém as proteções, cada espera tetada em 120s, **nunca dorme até a janela abrir**) e **pausa de café** (desligável em CI via `FINDBUS_PACING_DISABLED=1`) |
| **Comportamento** | `utils/stealth.py` | Chega **pela home** (`warm_up_home`), mouse + scroll (`simulate_human_activity`) |
| **Captcha** | `stealth/captcha.py` | Opcional: resolve reCAPTCHA/Turnstile via 2captcha (chave na env) |

**Fluxo de uma busca:** pacer (ritmo + ciclo diário) → escolher saída (proxy válido
ou IP direto) → identidade pareada → `SearchSession` (mesmo IP no browser e no HTTP,
mesma "cara") → home + deep-link + interação → ler sinais → sucesso decai suspeita /
falha cooldownia o IP / challenge em N IPs queima a identidade.

**Regra de ouro:** a identidade só volta a existir com o mesmo IP. Se o IP muda, a
"pessoa" muda — o padrão "mesmo cookie em IP novo" é o que denuncia VPN.

**Detalhes que fecham os vazamentos mais comuns:**

- **`sec-ch-ua` casado com o UA** — o header client-hints bate com a versão e a
  plataforma do User-Agent (divergência é um dos sinais mais fáceis de bot).
- **Coerência de hardware** — `deviceMemory`/`hardwareConcurrency`/`WebGL`
  combinam entre si e com o SO declarado.
- **Cara determinística na BFF** — `fp-cb`/`st-cb-px` derivam do seed da
  identidade: a mesma "pessoa" apresenta o mesmo fingerprint em toda busca dela.
- **Teto aleatório por par** — cada par esgota em 3–7 usos aleatórios
  (número fixo também é fingerprint de robô).
- **GC do pool** — saídas mortas há mais de `max_pool_age_hours` são varridas;
  latência desempata a rotação (saída mais rápida primeiro).

### Operação do sistema stealth

O sistema anti-detecção expõe três comandos operacionais (sem precisar de
origem/destino/data):

```bash
# 1. Diagnóstico: quantas saídas estão vivas, quais identidades estão em uso,
#    IP direto está limpo?, últimas rotações. Sobe/consome a saída (exit 0 = ok)
python -m src.scrapers.stealth.doctor          # leitura
python -m src.scrapers.stealth.doctor --json   # máquina

# 2. Pré-aquecer o pool de saídas ANTES de uma busca em massa
#    (move o custo da 1ª colheita do dia pra cá; --force = refresh imediato)
python -m src.scrapers.stealth.prewarm         # respeita o prazo
python -m src.scrapers.stealth.prewarm --force # colhe agora

# 3. Histórico de rotações (audit trail) — quem saiu por quê
tail data/stealth_state/rotation_events.jsonl

# 4. Apagar o estado local (LGPD: canal de eliminação) — pede confirmação
#    (ou --yes): remove data/stealth_state/, data/browser_profile/,
#    data/*.db (caches), data/*.html + data/*.log (artefatos de debug)
#    e data/malhas_cache.json (cache de malhas IBGE dos scripts de coleta)
findbus wipe
```

Também acessíveis pela CLI principal: `findbus doctor` e `findbus prewarm`.

**Como o prewarm ajuda:** a 1ª busca do dia, com pool vazio, pagaria o custo
completo da colheita+validação (até ~90s) dentro do próprio fluxo de busca.
Rodar `findbus prewarm` antes deixa o pool quente e a busca sai rápida.

### Configuração — seção `stealth:` (config/default_settings.yaml)

| Chave | Padrão | Efeito |
|---|---|---|
| `pool_size` | 40 | alvo de saídas válidas no pool |
| `min_valid_pool` | 4 | mínimo antes de colhar de novo |
| `pair_max_uses` | 5 | centro do teto aleatório (3–7) por par |
| `cooldown_minutes` | 10 | punição da 1ª falha de uma saída |
| `blacklist_minutes` | 60 | punição da 2ª falha consecutiva |
| `suspicious_threshold` | 0.6 | score EWMA que marca saída como suspeita |
| `identity_retire_challenges` | 3 | challenges em saídas diferentes que queimam a identidade |
| `max_pool_age_hours` | 48 | idade máxima de saída morta antes do GC |
| `direct_ip_fallback` | true | usar o IP da máquina quando o pool não tem saída limpa |
| `headed` | false | `true` = browser com janela visível (mais difícil de detectar) |
| `captcha_solver` | `""` | `"2captcha"` + env `CAPTCHA_API_KEY` = resolve challenge; vazio = só detecta e rotaciona |

### Ritmo e ciclo diário — seção `scraping:`

| Chave | Padrão | Efeito |
|---|---|---|
| `human_delay_min/max_seconds` | 3 / 8 | intervalo mínimo entre buscas da mesma fonte |
| `max_searches_per_hour` | 30 | teto por fonte |
| `quiet_hours_start/end` | 1 / 6 | janela muda (iguale os dois para desligar) |
| `coffee_break_every` | 8 | buscas por rajada antes da pausa |
| `coffee_break_min/max_minutes` | 2 / 5 | duração aleatória da pausa de café |

### Avisos e riscos (leia antes de usar)

FindBus é um **projeto pessoal local-first** — os riscos abaixo são do usuário:

- **ToS das operadoras**: os sites-alvo (ClickBus, Buser, FlixBus e demais) proíbem
  automatização/scraping em seus termos de uso. Use com moderação e por sua conta
  e risco; não transforme o fluxo em produto comercial.
- **Proxies públicos não autenticados**: as saídas do pool vêm de listas públicas
  de proxies abertos. **O seu IP de origem é visível para o relé**, que pode
  registrá-lo e usá-lo livremente — não encaminhe dados sensíveis por esse caminho.
- **Risco de bloqueio do IP residencial**: sem saída limpa no pool, a busca sai
  pelo IP direto da sua máquina (`direct_ip_fallback`). As operadoras podem
  **bloquear esse IP**, afetando inclusive seu uso normal dos sites.
- **Dependências JS do webapp**: o front consome o ecossistema Next/React/ESLint
  (hoje Next 16.5.3, React 19.3.1, TypeScript 6.0.3, Tailwind 4.3.5, conforme
  `webapp/package-lock.json`). O TypeScript fica em 6.0.3 de propósito: o TS 7
  (nativo) foi testado e passou no build, mas o peer do `eslint-config-next`
  ancora `typescript <6.1.0` — quando esse teto sair, basta subir. `npm audit`
  em `webapp/` está zerado (0 vulnerabilidades, verificado na migração p/ Next 16).

---

## Privacidade & LGPD

**Leio rápido:**

- **Aviso de privacidade** — webapp: página [`/privacidade`](webapp/pages/privacidade.tsx)
  (link no rodapé do front). Documental: [`docs/privacy.md`](docs/privacy.md)
  (aviso completo + política de retenção + direitos do titular).
- **O que fica no seu disco:** tudo em `data/` — cache de resultados
  (`data/*.db`, TTL 6h), estado anti-detecção (`data/stealth_state/`),
  perfis de browser (`data/browser_profile/`), artefatos de debug
  (`data/*.html`, `data/*.log`) e cache de malhas IBGE
  (`data/malhas_cache.json`). Nenhum dado de contato é
  coletado; a webapp não usa cookies nem rastreadores.
- **IP público:** com o pool de proxies grátis ativo, **seu IP de origem é
  visível para os relés** (terceiros). Alternativa de baixo rastreamento:
  `stealth.enabled: false` em `config/default_settings.yaml` (modo "direct" —
  a busca sai pelo seu IP, sem relés; trade-off documentado em
  [`docs/privacy.md`](docs/privacy.md) §3).
- **Retenção:** cache 6h / saídas mortas 48h; estado stealth e perfis,
  recomenda-se apagar a cada ~30 dias sem uso.
- **Esquecimento (LGPD art. 18):** `findbus wipe` apaga estado stealth + perfis +
  caches + artefatos de debug (`data/*.html`, `data/*.log`) + cache de malhas
  (`data/malhas_cache.json`) em um comando (nada está em nuvem; o
  esquecimento é imediato e local).

---

## Requisitos

- **Python 3.11+** (o CI roda com 3.13)
- **Node.js 20.9+** (exigência do Next.js 16; o CI usa Node 24 LTS, alinhado
  com `@types/node` ^24 do `webapp/package.json`)
- **Git**
- Browsers stealth: Patchright (Chromium) e Camoufox (Firefox) — instalados com as dependências

---

## Instalação

### 1. Clone o repositório

```bash
git clone https://github.com/gabriell-c/FindBus.git
cd FindBus
```

### 2. Ambiente Python

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux/Mac:
source .venv/bin/activate

# dependências (pyproject.toml é a fonte da verdade; uv.lock trava as versões)
# o extra `backend` traz fastapi, uvicorn, requests e beautifulsoup4
# (API FastAPI + import na coleta de testes); `dev` traz pytest/ruff/black
uv sync --extra backend      # recomendado (com --extra dev, cobre o CI)
uv sync --locked --extra dev --extra backend   # equivalente exato do CI
# equivalente via pip (sem o lock):
pip install -e ".[dev,backend]"
```

### 3. Browsers

```bash
playwright install chromium
python -m patchright install chromium   # build patcheado (inde detectável)
python -m camoufox fetch               # Firefox stealth
```

### 4. Frontend (opcional)

```bash
cd webapp
npm ci          # usa o package-lock.json commitado
cd ..
```

### 5. Variáveis de ambiente (opcional)

```bash
# Para resolver captcha (free tier do 2captcha)
export CAPTCHA_API_KEY="sua-chave"
# E no config/default_settings.yaml: stealth.captcha_solver: "2captcha"

# Webapp (exemplo em webapp/.env.example; copie para .env.local):
#   API_BASE_INTERNAL     # rewrites do next.config.js (não exposto ao browser) — default http://127.0.0.1:8000
#   (o fetch do browser é relativo /api/* reescrito no servidor — não existe variável NEXT_PUBLIC_)
```

---

## Uso

### CLI (só o stealth — a busca não faz mais parte do CLI)

O modo interativo de busca foi removido (Fase 3). A CLI `findbus` hoje tem
os subcomandos operacionais do anti-detecção + o canal de eliminação (LGPD):

```bash
findbus doctor            # diagnóstico (sair exit 0 = sistema ok; --json p/ máquina)
findbus prewarm          # pré-aquece o pool de saídas (--force = refresh imediato)
findbus wipe            # apaga o estado local (data/stealth_state/, data/browser_profile/, data/*.db, data/*.html, data/*.log, data/malhas_cache.json); --yes pular a confirmação

# equivalentes via módulo (sem instalar o projeto):
python -m src.scrapers.stealth.doctor [--json]
python -m src.scrapers.stealth.prewarm [--force]
```

Rode sem argumento para ver a mensagem que aponta para a API/webapp.

### API (backend)

Requer o extra `backend` (`uv sync --extra backend`).

```bash
uv run uvicorn backend.main:app --port 8000    # API em 127.0.0.1:8000
# ou, direto do projeto, os atalhos:
python backend/main.py          # mesmo servidor, host/porta fixos de dev
backend/run_server.bat         # Windows (PYTHONPATH + python backend/main.py)
backend/run_server.sh          # Linux/Mac

curl -X POST http://127.0.0.1:8000/api/search \
  -H "Content-Type: application/json" \
  -d '{"origin": "São Paulo", "destination": "Curitiba", "date": "2026-12-25"}'
```

Outros endpoints: `GET /api/cities` (todas as cidades),
`GET /api/cities/search?q=...` (busca por nome — usado pelo autocomplete do
front) e `GET /api/health` (sonda de liveness: sempre 200 +
`{"status": "ok"}`; a sonda de "API caída" do webapp aponta para ela).

**Contrato de erro do `/api/search` (BE-7):** falhas — cidade não encontrada,
data inválida, provedor inválido/desabilitado, erro interno — devolvem
**HTTP 200 com corpo `{"error": "..."}`** (nunca 5xx). O webapp consome este
contrato (checa a chave `error` na resposta); integrantes da API devem
fazer o mesmo.
CORS é restrito a `localhost`/`127.0.0.1` nas portas `3000` e `8000`
(`allow_credentials=True`, methods/headers limitados ao que o front usa).

### Web (frontend)

```bash
uv run uvicorn backend.main:app --port 8000        # terminal 1 (API)
cd webapp && npm ci && npm run dev                  # terminal 2 (front em :3000)
# abrir http://localhost:3000
```

O front fala com a API por `rewrites` do Next (`API_BASE_INTERNAL`, default
`http://127.0.0.1:8000`): o fetch do browser é relativo (`/api/*`) e o
servidor do Next faz o proxy para o backend — sem CORS e sem variável
`NEXT_PUBLIC_`. Configurável via `webapp/.env.example`.

Há também a página de **aviso de privacidade** em [`/privacidade`](webapp/pages/privacidade.tsx)
(a versão completa está em [`docs/privacy.md`](docs/privacy.md)).

---

## Testes

O projeto possui **suíte rápida (mocks/lógica + contrato hermético) + 4 testes de integração + 5 testes e2e manuais de browser**, em três níveis. A suíte rápida cresce com o repositório (246 testes em 30/12/2026); as contagens exatas ficam no CI/`docs/ci.md`.

**Suíte rápida** (segundos — mocks e lógica pura; é o que o CI `fast` roda). O `test_e2e.py` (contrato do `/api/search` via TestClient, `safe_search` mockado, sem rede) **entra** nesta suíte; só o `test_e2e_browser.py` fica de fora (precisa de servidores + browser):

```bash
python -m pytest tests/ -q \
  --ignore=tests/test_e2e_browser.py
# o addopts do pyproject já exclui os testes de rede real automaticamente
# (igual ao job `fast` do CI; o browser e2e fica no job diário `e2e`)
```

**Suíte de integração** (rede real — browser + orquestrador + pool de saídas; roda no CI diário):

```bash
python -m pytest tests/ -m integration -q
```

Marcados como `integration` (4 testes): `test_api_search.py` (busca completa via API)
e 3 buscas reais do `test_flixbus_scraper.py`. O restante cobre:

- **Scrapers**: ClickBus, Buser, FlixBus, Buson, BlaBlaCar, DeOnibus, QueroPassagem (mocks)
- **Stealth**: pool de saídas, identidades, block detector, orquestrador, pacer diário, comportamento humano, prewarm, auditoria, doctor, captcha
- **Core**: Graph, Distance (BBOX + desvio de rota), Cache
- **Integração leve**: scraper + cache
- **Seed do e2e**: `test_e2e_seed_cache.py` valida o script que semeia o cache offline

**E2E offline/determinístico** (roda no job diário `e2e` do CI, sem tocar nas OTAs):

```bash
uv run python tests/e2e_seed_cache.py                  # a) semeia data/scraper_cache.db (rotas/datas fixas, ida + pernas de volta)
uv run uvicorn backend.main:app --port 8000 &          # b) API em :8000 (no CI, PID registrado em .e2e_backend.pid)
cd webapp && npm ci && npm run build && npm run start -- -p 3000 &  # c) front em :3000 (.e2e_webapp.pid no CI)
uv run pytest tests/test_e2e.py tests/test_e2e_browser.py tests/e2e_next16_flow_check.py -v   # d) suíte e2e (raiz do repositório)
uv run python tests/e2e_next16_flow_check.py   # e) flow check Next 16 (P32 cancelamento, ida & volta P06, a11y)
```

> No item (c), o `--` é obrigatório: sem ele o npm 11 consome o `-p` como
> seu próprio `--prefix` e falha ("Invalid project directory"). No CI o
> comando é `next start -H 127.0.0.1 -p 3000` (bind local-first, SEC-3).

Os 2 arquivos de e2e (19 testes: 14 no `test_e2e.py`, pipeline hermético via
TestClient + 5 no `test_e2e_browser.py`, fluxo completo no browser). O
`test_e2e_browser.py` é script-style e precisa da API em `:8000` e da webapp
em `:3000` no ar; por isso só ele fica de fora da suíte rápida. O
`test_e2e.py` (14 testes offline, ~3s) **entra** no gate de PR (jobs
`fast`/`fast-windows`), porque o `safe_search` é mockado e não há rede.

**Lint:** `ruff check src/ tests/` (config em `pyproject.toml`, `select = E,F,I,UP,B`). O
CI (jobs `fast` e `fast-windows`) roda a suíte rápida + ruff.

> O job `e2e` diário é **offline/determinístico**: os resultados vêm de um
> cache de scraper semeado (`tests/e2e_seed_cache.py`, rotas de ida **e**
> volta — o fluxo ida & volta também fica offline) — nenhum scraper toca as
> OTAs nem o pool de proxies. Além da suíte pytest (`test_e2e.py` +
> `test_e2e_browser.py` + import do `e2e_next16_flow_check.py`), o job executa
> o flow check Next 16 (`tests/e2e_next16_flow_check.py`, script-style: botão
> "Cancelar busca" P32, ida & volta via DateGrid P06 e a11y). O job registra
> os PIDs dos dois servidores em `.e2e_backend.pid`/`.e2e_webapp.pid` e o
> teardown (`if: always()`) mata **somente** esses PIDs. Detalhes em `docs/ci.md`.

---

## Progresso atual

| Módulo | Status | Observações |
|--------|--------|-------------|
| Base de cidades | ✅ Concluído | 5.555 cidades com slugs normalizados |
| Scraper ClickBus | ✅ Funcional | BFF direta + browser stealth + formulário humano + fallback |
| Scraper Buser | ✅ Funcional | NUXT/DOM via browser stealth + formulário humano + fallback |
| Scraper FlixBus | ✅ Funcional | Camoufox + identidade + formulário |
| Scrapers restantes | ✅ Concluído | QueroPassagem, DeOnibus, Buson e BlaBlaCar ativos (Fase 4b **sem** o pacote hydra — dependência removida; scrapers próprios em `src/scrapers/`) |
| Cálculo de rotas | ✅ Concluído | Haversine + graph + hubs + **BBOX pré-filtrado** + desvio de rota |
| **Anti-detecção** | ✅ Concluído | pool IP + identidades + rotação + ritmo + comportamento + captcha opcional |
| **Operação do stealth** | ✅ Concluído | `doctor` (diagnóstico), `prewarm` (pool quente), `audit` (histórico JSONL) |
| **CLI enxuta** | ✅ Concluído | modo interativo removido (Fase 3); `findbus` = `doctor`/`prewarm`/`wipe` |
| **CI/CD** | ✅ Concluído | GitHub Actions: `fast` + `fast-windows` + `webapp` (PR) e `integration` + `e2e offline` (diário) |
| Cache | ✅ Funcional | SQLite, TTL 6h, cache-first |
| API REST / Frontend | ✅ Funcionais | FastAPI (`backend/`, extra `backend`) + Next.js 16 (`webapp/`), CORS restrito a localhost |

---

## Melhorias futuras

### Stealth (avanço)

- [ ] Proxy residencial de baixo custo (plano free do Mysterium) para reforçar o pool
- [ ] Simulação de digitação no formulário de todos os scrapers (já em ClickBus/Buser/FlixBus)
- [x] Dashboard de status do stealth no terminal — **concluído** (`findbus doctor`)
- [x] Auditoria de rotações — **concluído** (`rotation_events.jsonl`)
- [x] Pré-aquecimento do pool — **concluído** (`findbus prewarm`)

### Produto

- [ ] Machine learning para prever preço
- [ ] Alertas de preço por e-mail/Telegram
- [x] Expansão para as 5.555 cidades brasileiras — **concluído** (`data/cidades_brazil.json`)
- [x] CI/CD com GitHub Actions — **concluído** (`fast`, `fast-windows` e `webapp` no PR; `integration` + `e2e offline` diários; atualizações de dependência manuais — dependabot desativado em 2026-12)
- [ ] Docker (build de deploy do backend + webapp)
- [ ] App mobile (React Native)

---

## Contribuindo

1. Fork o projeto
2. Crie uma branch (`git checkout -b feature/minha-feature`)
3. Commits pequenos no padrão Conventional (`feat:`, `fix:`, `refactor:`)
4. Antes de enviar, rode os gates do CI (equivalentes em `docs/ci.md`):
   - `uv run ruff check src/ tests/`
   - `uv run pytest tests/ -q --ignore=tests/test_e2e_browser.py` (suíte rápida + contrato hermético `test_e2e.py`)
   - `cd webapp && npm ci && npm run build && npm run lint && npm run test` (webapp: build + eslint + Vitest)
5. Abra um Pull Request

---

## Agradecimentos

- [Camoufox](https://github.com/D4Vinci/Camoufox) — Firefox anti-deteção
- [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) — Chromium inde detectável
- [curl_cffi](https://github.com/lexiforest/curl_cffi) — TLS de navegador em Python
- [2captcha](https://2captcha.com/) — resolução de captcha (opcional, free tier)
- Operadoras: ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson, BlaBlaCar

---

**FindBus** — Encontre a melhor passagem. Pague menos. Viaje mais.
