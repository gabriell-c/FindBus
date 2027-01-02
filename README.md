<p align="center">
  <img src="https://raw.githubusercontent.com/gabriell-c/FindBus/main/webapp/public/logo/findbus-logo-dourado.png" width="150" alt="FindBus" />
</p>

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

- Raspa preços de **8 operadoras** (ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson, BlaBlaCar, BusBud)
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
| **Scraping** | BFF direta via HTTP (ClickBus, Buser, FlixBus, DeOnibus, Buson, BusBud, QueroPassagem, BlaBlaCar — 8/8) + fallback browser stealth (Chromium p/ ClickBus e Buser; Camoufox Firefox p/ FlixBus, DeOnibus, Buson, BusBud e BlaBlaCar) |
| **HTTP com fingerprint** | curl_cffi (TLS de navegador — BFF direta de ClickBus, Buser, FlixBus, DeOnibus, Buson, BusBud, QueroPassagem e BlaBlaCar) |
| **Banco de dados** | SQLite (cache de resultados, TTL configurável) |
| **Rotas** | NetworkX (grafo de hubs) + distância Haversine |
| **Cidades** | `data/cidades_brazil.json` com slugs normalizados por operadora |

---

## Arquitetura do projeto

```
findbus/
├── backend/                  # API FastAPI (rotas da API)
│   ├── main.py               # fino (O20, split 2027-01): app + middlewares/security + includes; RE-EXPORTA pipeline+endpoints (as suítes importam de backend.main)
│   ├── pipeline.py           # O20: safe_search/_execute_search/fan-out/_results_cache/get_enabled_scrapers — o pipeline de busca (+ O2 evento SSE 'start', O3 hubs-parcial, O4 orçamento global ida&volta)
│   ├── endpoints.py          # O20: as rotas FastAPI (/api/search, /api/search/stream SSE, /api/sources, /api/searches (M1), /api/events (M1), /api/prices/history+calendar, /api/watches, /api/cities/search, /api/health; roda em 127.0.0.1:8000)
│   ├── security.py           # DE-2 + T30: middleware opcional 100% stdlib (rate-limit por IP, auth X-API-Key, security headers; deploy público via env: CORS/limite de corpo/HSTS/proxy confiável)
│   ├── run_server.bat        # atalho Windows (PYTHONPATH + python backend/main.py)
│   ├── run_server.sh         # atalho Linux/Mac
│   └── scripts/              # scripts de coleta/diagnóstico versionados (fetch_cities*, generate_major_cities.py, diagnose_scrapers.py; probes ad-hoc `probe_*.py` ficam gitignored)
├── src/
│   ├── main.py               # CLI operacional (subcomandos: findbus doctor / findbus prewarm / findbus prime / findbus status / findbus report / findbus cities / findbus wipe)
│   │                         #   o modo interativo de busca foi removido (Fase 3); status/report/cities e prime --smart chegaram em 2027-01
│   ├── config.py             # Settings (YAML + env)
│   ├── utc.py                # relógio central (UT-1/UT-2): expirações em UTC-epoch; datas de usuário = data de calendário local; horas mudas do pacer seguem BRT
│   ├── core/
│   │   ├── models.py         # City, TripSegment (campos aditivos 2027-01: amenities/terminal/original_price_brl/seats_available), RouteOption
│   │   ├── distance.py       # Haversine, hubs, BBOX pré-filtrado + desvio de rota
│   │   └── graph.py          # Cálculo de rotas (combinação de trechos)
│   ├── scrapers/
│   │   ├── base.py           # Cache-first + contrato dos scrapers
│   │   ├── clickbus.py       # BFF direta (curl_cffi) + browser stealth + formulário humano
│   │   ├── buser.py          # NUXT/DOM via browser stealth + formulário humano
│   │   ├── flixbus.py / flixbus_bff.py         # BFF direta (global.api v4/search) + Camoufox fallback
│   │   ├── deonibus.py / deonibus_bff.py       # BFF direta (plataforma10 SearchBusTickets) + Camoufox fallback
│   │   ├── buson.py / buson_bff.py              # BFF direta (BusBud napi v3 c/ poll) + Camoufox fallback
│   │   ├── busbud.py / busbud_bff.py             # BFF direta (napi v3 do domínio-mae, reexporta o parser do Buson) + Camoufox fallback (2027-01, T14)
│   │   ├── blablacar.py / blablacar_bff.py     # BFF via página SSR (v9 cache embutida) + Camoufox fallback
│   │   ├── queropassagem.py / queropassagem_bff.py # BFF reativada (GET /search/<jwt> — 2027-01, T15) + POST HTML legado de fallback
│   │   ├── operadora.py / operadora_bff.py        # R1 (2027-01): BFF genérica p/ operadoras regionais por config (jcatlm JCA/Wemobi, ClickBus white-label, Strapi catalog) — ainda FORA do fan-out do /api/search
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
│   │       ├── fingerprint.py        # shape_fingerprint (núcleo T1) + fábricas O18 (make_shape_fingerprint/make_bff_missing_keys) — exportado pelos módulos BFF
│   │       ├── bff_limits.py         # O1: teto COMUM de timeout HTTP das BFFs (lido do settings.scraping.timeout_seconds, clamp [10,45])
│   │       ├── napi_shared.py        # O5/O8: poll napi c/ teto wall-clock 30s + bootstrap guest c/ TTL + NAPI_CITY_ID_CACHE compartilhado (Buson+BusBud)
│   │       └── slugify.py
│   └── cache/
│       └── sqlite_cache.py   # cache SQLite c/ TTL (expiração UTC-epoch) + WAL + busy_timeout (O14, 1 commit/scrape via record_scrape) + GC 365d/índice (O15) + tabelas price_history (T7) e watches (T11), cobertas pelo findbus wipe
├── .github/
│   └── workflows/            # CI: fast, fast-windows e webapp (PR) + integration e e2e offline (diário)
├── webapp/                   # Frontend Next.js (PWA offline, i18n pt/en, CSP em produção; env em webapp/.env.example)
├── docs/
│   ├── ci.md                 # como o CI roda + equivalentes locais
│   ├── recon_*.md            # R1 (2027-01): vereditos de BFF por operadora (Expresso do Sul / Viação 1001 / Cometa / Guairá / Águia Branca / Costa Verde)
│   └── archive/              # obsoletos (expansion-plan.md arquivado em 2026-12-28; demo.py em 2026-12-30)
├── config/
│   ├── default_settings.yaml # seções app:, scraping:, stealth:, rules:, sources:, operadoras: (R1)
│   └── hubs_coordenadas.json # hubs de escala e coordenadas
├── data/
│   ├── cidades_brazil.json   # base de cidades com slugs (5.555)
│   ├── scraper_cache.db      # cache SQLite de resultados (gerado; WAL + sidecars .db-wal/.db-shm — O14; semeado no e2e offline)
│   ├── stealth_state/        # estado do stealth (gerado, não versionado)
│   │   └── rotation_events.jsonl  # histórico de rotações (gerado)
│   └── browser_profile/      # perfis por identidade (gerado, não versionado)
├── scripts/                  # one-shots versionados (dedup_cities.py, probes _probe_*.py, qa_manual_simulation.py, run_browser_test.py)
└── tests/                    # suíte rápida (690, inclui os 19 do test_e2e.py hermético) + 6 `integration` (rede/browser) + 5 e2e manuais de browser; a webapp tem 163 testes próprios em 21 arquivos em `webapp/test/` (Vitest)
```

**Relógio e fusos (UT-1/UT-2, `src/utc.py`):** as expirações de cache,
config e seed do e2e são estocadas em **UTC-epoch** (`time.time()`) —
independente do fuso da máquina/CI, reproduzível em qualquer runner. As
datas de usuário continuam sendo **DATA de calendário local** (o "hoje" do
viajante, BRT) e a janela de horas mudas do pacer segue BRT — é regra de
negócio, não dado de expiração, por isso não foi migrada.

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
#    data/*.db (+ sidecars .db-wal/.db-shm do WAL), data/*.html + data/*.log (artefatos de debug)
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
# pré-requisito: instalar o uv (uma vez)
winget install astral-sh.uv    # Windows — ou: pip install uv (qualquer OS)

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
uv run playwright install chromium
uv run python -m patchright install chromium   # build patcheado (inde detectável)
uv run python -m camoufox fetch                # Firefox stealth
```

> **Windows + caminho do projeto com caracteres acentuados** (ex.: `Área de
> Trabalho`): o fallback Camoufox quebra no fingerprint do fpgen — a extensão
> nativa `indexed_zstd` não abre o `values.dat.zst` em caminho não-ASCII
> (`ValueError: Unable to create a ZSTDSeekContext`). Rode o fix, que
> descomprime **só** o `values.dat` (hash conferido contra o pin do camoufox;
> os `.zst` ficam intactos):
>
> ```bash
> uv run python -m src.scrapers.stealth.camoufox_fpgen
> ```
>
> Reaplicar após `uv sync`/recriação do venv — a seção **"Caminho browser"**
> do `findbus doctor` (texto ou `--json`) mostra o estado real e avisa se
> regrediu. Alternativa estrutural: mover o projeto para um caminho ASCII.
> O smoke de evidência (browser real) vive em `tests/test_camoufox_fpgen_integration.py`
> (marcado `integration` — roda no CI diário/manual, fora da suíte rápida).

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

# Segurança da API (opcional; ver .env.example e backend/security.py):
#   FINDBUS_RATE_LIMIT    # req/min por IP (default 120) — estouro devolve 429
#   FINDBUS_API_KEY       # ao definir, exige o header X-API-Key (saem abertos /api/health e /api/cities/search)
```

---

## Uso

### CLI (operacional — a busca não faz mais parte do CLI)

O modo interativo de busca foi removido (Fase 3). A CLI `findbus` hoje tem
os subcomandos operacionais do anti-detecção + pré-estocagem de top rotas
(`prime`) + o canal de eliminação (LGPD):

```bash
findbus doctor            # diagnóstico (sair exit 0 = sistema ok; --json p/ máquina)
findbus prewarm          # pré-aquece o pool de saídas (--force = refresh imediato)
findbus prime           # pré-estoca as top rotas no cache SQLite (data padrão: AMANHÃ;
                        #   padrão: SP→Rio de Janeiro/Curitiba/Belo Horizonte/Fortaleza/Porto Alegre;
                        #   --routes 'São Paulo -> Rio de Janeiro,Curitiba -> BH' / --date YYYY-MM-DD /
                        #   --days N / --force; T6: --smart [--top N] = rotas do histórico REAL de uso)
findbus status          # status operacional agregado (T5/T28): pool de saídas + frescor do cache
                        #   por fonte + estado das 8 fontes + resumo de alertas (incl. bff_drift) +
                        #   estimativa de capacidade diária (teto/hora × horas mudas × pair_max_uses × pool);
                        #   --json p/ máquina
findbus report          # relório da auditoria do stealth (T26): agrega rotation_events.jsonl
                        #   (challenges por fonte/saída, identidades aposentadas, sucessos/falhas, pool);
                        #   default 7 dias, --md p/ Markdown
findbus cities          # diff do catálogo local vs municípios IBGE (T27): --check (1 probe real),
                        #   --refresh explícito p/ regenerar o catálogo
findbus watch           # alertas de preço locais (T11, fechamento): add ORIGEM DESTINO DATA --below R$X /
                        #   list [--json] / check [ID...] [--refresh] [--json] (exit 1 = disparou) / remove ID;
                        #   check --refresh re-rode a busca cache-first (mesmo pipeline do prime; extra backend)
findbus wipe            # apaga o estado local (data/stealth_state/, data/browser_profile/, data/*.db + sidecars .db-wal/.db-shm, data/*.html, data/*.log, data/malhas_cache.json); --yes pular a confirmação

# equivalentes via módulo (sem instalar o projeto):
python -m src.scrapers.stealth.doctor [--json]
python -m src.scrapers.stealth.prewarm [--force]
```

O `prime` não tem equivalente via módulo: ele roda o MESMO pipeline da API
(`backend.safe_search` → `scraper.search()` com cache), por FONTE — pula a
fonte cuja entrada está fresca, `--force` purga o expirado antes — e exige o
extra `backend` instalado (`uv sync --extra backend`). `--routes`/`--date`
são opcionais (default: as 5 rotas SP acima, na data de amanhã).
`--days N` semeia N datas a partir da base; `--smart` (T6) troca as 5 rotas
fixas pelas mais usadas no histórico de preço real (`price_history`, por
recência) — sem histórico, cai nas fixas com um aviso.

`findbus status`/`report`/`cities` (T5/T26/T27) também não têm equivalente
via módulo: agregam estado local (pool, cache, fontes, alertas e a
capacidade diária estimada de T28; auditoria em JSONL; e o diff do catálogo
de cidades contra o IBGE, com um único probe real e `--refresh` explícito
para regenerar).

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

Outros endpoints: `GET /api/cities/search?q=...` (busca por nome — usado
pelo autocomplete do front), `GET /api/health` (sonda de liveness: sempre 200 +
`{"status": "ok"}` — minimal de propósito; o resumo das fontes ficou no
`/api/sources` abaixo) e `GET /api/sources`.

**Novos endpoints da onda 2027-01 (T7–T12):**
- `GET /api/prices/history` (T7) — histórico de preços **local** (tabela
  append-only `price_history` no cache SQLite; postura local documentada:
  só o que já passou pelo cache local entra aí).
- `GET /api/prices/calendar?origin&dest&days=N` (T8) — min-preço por dia,
  fan-out cache-first (N ≤ 14, deadline global respeitado; alimenta o
  calendário de min-preço do webapp).
- Combo ida & volta (T9) — par mais barato (dia de ida × dia de volta) em
  ±3 dias, bloco **aditivo** na resposta do `/api/search` (reusa o cache;
  zero rede quando quente).
- `SearchRequest.passengers` (T10) — nº de passageiros (default 1; BFFs já
  aceitam); chave de cache **aditiva** (sufixo `_pN` só p/ >1).
- `GET/POST/DELETE /api/watches` (T11) — alertas de preço **locais** em
  SQLite (mesmo db do cache, coberto pelo `findbus wipe`), teto de 10
  watches, 1 por (origem, destino, data). A metade CLI (`findbus watch
  add/list/check/remove`, em `src/cli_watch.py`) foi completada na onda de
  fechamento — `check --refresh` re-rode a busca cache-first (mesmo
  pipeline do `prime`) e sai com exit 1 quando algum dispara.
- `price_conflict` (T12) — quando o mesmo (empresa, horários) tem preços
  divergentes acima do threshold, o dedupe **não** funde em silêncio:
  marca aditiva `price_conflict` (preco_min/max + por_fornecedor) no
  contrato.

**Novos endpoints da onda M1 — monitor ao vivo (02/01/2027):**
- `GET /api/searches?limit=N` (M2) — histórico **efêmero** das buscas
  finalizadas (POST e SSE passam pelo mesmo registro): ring buffer **em
  memória** da API (últimas 50; `limit` clampado a [1, 50]) — **some no
  restart/reload** (postura local documentada, mesma filosofia do T7;
  zero dado em disco; `findbus wipe` intacto). Cada entrada carrega a
  origem/destino **crú do usuário** + data canônica + `n_total` (ida,
  pós-dedupe) + `por_fonte` — status por fonte da fase de diretas no
  vocabulário dos partials (`ok`/`zero`/`erro`/`timeout`/`pulada` +
  `n_rotas` + `duracao_s`) — a resposta à dúvida "achei 1 resultado: os
  outros provedores falharam ou de fato não tinha?". Aditivos:
  `cache_hit` (HIT ⇒ `por_fonte=[]`, nenhuma operadora chamada),
  `return_date`/`return_total` (combo ida&volta) e `erro` (validação ou
  falha interna — as MESMAS mensagens do POST). 200 sempre; `[]` honesto
  quando vazio. Fora de `OPEN_PATHS` (com `FINDBUS_API_KEY` ativa, exige
  `X-API-Key` — é ferramenta local de monitoramento).
- `GET /api/events?limit=N` (M3) — cauda do JSONL de auditoria do stealth
  (`data/stealth_state/rotation_events.jsonl`): eventos de rotação
  (`pair_selected`/`success`/`failure`/`direct_retry`/`identity_retired`/
  `refresh`/`bff_drift`), mais novo primeiro, linhas **verbatim**
  (campo opcional ausente segue ausente). Reusa o leitor existente
  (`RotationAudit.tail`, o mesmo do `findbus doctor`/`/api/sources`) —
  so-leitura, sem lock de escrita; arquivo ausente → `[]`. `limit`
  clampado a [1, 200]. 200 sempre; postura local de leitura (nenhum tick
  dispara busca de operadora nem consome slot do pacer).

**`GET /api/sources` — saúde das 8 fontes:** por fonte devolve `name`,
`enabled`/`priority` (da config), `last_success` (ISO-UTC da última linha do
cache SQLite por fonte) e `success_rate` (janela recente da auditoria do
stealth) + `summary` (total/habilitadas). `last_success`/`success_rate` são
`null` honestas quando o estado ainda não existe — sem métrica inventada.
A onda 2027-01 (T2) adiciona `path_bff_ratio` (fração das buscas que saíram
por BFF direta, da auditoria) e `p50_latency_s` (latência mediana da fonte)
— também `null` honestas quando a auditoria ainda não tem eventos. O front
consome este endpoint no `SourcesPanel`.

**`GET /api/search/stream` — streaming SSE da busca (ST-1):** o MESMO
pipeline do POST /api/search, emitido como `text/event-stream` (o front usa
`EventSource`, que só suporta GET — por isso o endpoint é um GET à parte;
o **POST /api/search segue intacto** como fallback/rollback). Contrato exato:

- `partial` → `{"source": nome_da_fonte, "routes": [...]}` — um por fonte da
  fase de diretas, na ordem de conclusão (paralelo) ou da fila (sequencial);
  pode vir com `"routes": []` (fonte completou sem trechos válidos); no
  cache HIT não há `partial`;
- `done` → payload final **IDÊNTICO** ao corpo do POST /api/search
  (`routes`/`total`/`page`/`pageSize`/`return_routes`/`return_total`);
- `error` → `{"error": mensagem}` (mesmas validações do POST).

O stream sempre termina em EXATAMENTE um evento final (`done` OU `error`) e,
se o cliente corta a conexão, a busca por trás é cancelada.

**Segurança opcional (DE-2) — `backend/security.py`, 100% stdlib:**
middleware ativo em toda resposta com três frentes, todas lidas POR PEDIDO
via env (exemplo em `.env.example` — ajustar não exige restart do servidor):

- **Rate-limit em memória** por IP (token bucket): env `FINDBUS_RATE_LIMIT`
  (req/min; default 120, generoso p/ dev; valor inválido/<1 cai no default).
  Estouro → 429 + `Retry-After`.
- **Auth opcional:** com `FINDBUS_API_KEY` definida, o header `X-API-Key`
  passa a ser obrigatório em todos os endpoints, **exceto** os abertos
  (`/api/health` e `/api/cities/search` — sonda e referência de
  cidades, sem dado sensível). Sem a env, nada muda em relação ao
  comportamento antigo.
- **Security headers** em toda resposta (inclusive o streaming SSE):
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: strict-origin-when-cross-origin`,
  `Cache-Control: no-store`.

**Hardening de deploy público (T30, 2027-01) — mesmo `backend/security.py`,
100% stdlib:** quatro frentes extras, todas **opcionais por env** (sem
nenhuma env o comportamento local continua EXATAMENTE o de dev — testado
explicitamente):

- `FINDBUS_CORS_ORIGINS` — origens liberadas (default local = 4 origens
  localhost/127.0.0.1 em 3000/8000). Lida no **import** (o CORSMiddleware é
  construído uma vez — ajustar exige restart, ao contrário das demais).
- `FINDBUS_MAX_BODY_BYTES` — limite de corpo nos POSTs (default 64 KB;
  estouro → 413 no middleware, antes de rate limit/auth/rede; `0` desliga).
- `FINDBUS_HSTS_MAX_AGE` — header `Strict-Transport-Security`, só quando N > 0.
- `FINDBUS_TRUSTED_PROXY` — com a env set, o rate limit passa a usar o 1º
  hop **não-confiado** de `X-Forwarded-For`. **DOCUMENTADO: só é seguro
  atrás de um proxy controlado que REESCREVE o XFF** — um cliente que bate
  direto no app forja o header à vontade.

(exemplos comentados em `.env.example`, seção T30.)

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

**Recursos da onda P5 (31/12/2026):**

- **Render progressivo** — a busca sai por `EventSource` no
  `GET /api/search/stream`: o evento `partial` mostra os lotes por fonte
  enquanto o stream corre (substituindo o skeleton), `done` entrega o
  payload final e `error` de transporte cai no **fallback POST /api/search**
  (mesmo caminho sem `EventSource` — jsdom, browsers antigos).
- **CSP em produção** — headers `Content-Security-Policy` restritos
  (`script-src 'self'`, sem `'unsafe-inline'`) aplicados **só** no
  `next start` (em dev o Next injeta scripts inline — lá, sem CSP). O build
  de produção é **forçado para webpack** (`npm run build` =
  `next build --webpack`): o Turbopack injeta um bootstrap inline que
  violaria a CSP e quebraria a hidratação — a decisão está documentada em
  `webapp/next.config.js`.
- **PWA offline** — `public/manifest.webmanifest` + service worker
  (`public/sw.js`): estáticos do build em **cache-first**, `/api/*` em
  **network-first** com fallback de cache (offline ⇒ JSON de erro honesto) e
  página "você está offline" em pt-BR. Caches com **teto por nome**
  (50 entradas em `API_CACHE` / 200 em `STATIC_CACHE`; excedendo, evicta
  as mais antigas) e o stream SSE `GET /api/search/stream` **nunca é
  cacheado** (replay offline exibiria um stream velho — SW-SSE). O
  **registro só acontece em
  produção** (`webapp/lib/pwa.ts` + `_document.tsx` omitem a tag em dev).
- **i18n pt/en sem dependência nova** (`webapp/i18n/` + seletor de idioma):
  SSR e 1ª hidratação sempre em pt (default); o idioma salvo em
  `localStorage` é aplicado pós-mount. Só as frases da UI são traduzidas —
  **dados** (preços BRL, cidades, horários) não são.
- **Painel de saúde das fontes** — `SourcesPanel` (roda na home, abaixo dos
  resultados) consome `GET /api/sources` e **se oculta** quando o endpoint
  não existe (builds antigos do backend), sem erro na UI.

**Recursos da onda 2027-01 (T18–T25):**

- **Estado da busca na URL** (T18) — share/reload/deep-link; encode seguro
  (`webapp/lib/url-state.ts`).
- **Favoritos / chips de busca salva** (T19) — em `localStorage`
  (`webapp/lib/favorites.ts`), reusando o padrão do theme e com guarda p/
  modo privado.
- **Calendário de min-preço por dia** (T20) — a grade de datas consome
  `GET /api/prices/calendar` (T8) e mostra o menor preço por dia;
  **fallback silencioso** se o endpoint não existe (padrão SourcesPanel).
- **A11y do streaming** (T21) — `aria-live=polite` no contador do SSE +
  gate de `prefers-reduced-motion` nos handlers de `MagneticButton`/`Spotlight`.
- **Export `.ics` do itinerário** (T22) — botão no card do resultado,
  gerado **client-side** (`webapp/lib/ics.ts`): 1 `VEVENT` por perna, UTC
  correto, escape RFC 5545 (CRLF + fold 75 octets), link de booking por
  perna, download via `Blob` (local-first).
- **Banner "só o mínimo"** (T23) — faixa no topo dos resultados
  (`ResultsSummary`): menor preço, nº de opções e via qual fonte.
- **Code-split do chunk inicial** (T24) — `next/dynamic` para reduzir o
  bundle inicial; **mediu o tamanho antes/depois e reportou os números**
  (artefatos em `data/debug_bundle_*.txt`, gitignored) sem regredir CSP/PWA.
- **`SourcesPanel` estendido** (T25) — mostra `path_bff_ratio` +
  `p50_latency_s` (T2) quando presentes; senão oculta, como hoje.

**Recursos da onda 2027-01b (dashboard + Camoufox-dev, 01/01/2027):**

- **Dashboard de preço local** (D1–D5, `webapp/components/PriceHistory.tsx`)
  — abaixo dos resultados, para a perna IDA: min-preço por dia em **barras
  SVG puras** (zero dependência de chart) com hover/tooltip, "menor na
  janela" + "viagem mais barata registrada" + delta vs mediana e tendência 7d de
  coleta (chip escondido quando faltam dados). Consome
  `GET /api/prices/history` (T7 — histórico LOCAL append-only, postura
  documentada: "dados locais das suas buscas", não cotação de mercado).
  Fallback silencioso (janela vazia / 404 / build antigo → painel oculto;
  o fluxo de busca nunca quebra), a11y (`aria-busy`, `role="img"`,
  valores em texto visível) e i18n pt/en (dados BRL nunca traduzidos).
  O rewrite de `/api/prices/history` em `next.config.js` é obrigatório
  para o painel funcionar atrás do servidor Next.
- **Camoufox em caminho não-ASCII** (C1) — o fallback de browser
  que quebrava ANTES de qualquer rede na máquina de dev (venv sob
  `Área de Trabalho`): fix de **descompressão seletiva do `values.dat`**
  em `src/scrapers/stealth/camoufox_fpgen.py` (hash validado contra o pin
  do camoufox; os `.zst` ficam intactos; zero dependência nova;
  reaplicar após `uv sync`). A seção **"Caminho browser"** do
  `findbus doctor` vigia a regressão e o smoke de browser real
  (`tests/test_camoufox_fpgen_integration.py`, marcado `integration`)
  executa 1 busca FlixBus de verdade como evidência.

**Recursos da onda M1 — monitor ao vivo (02/01/2027):**

- **Página `/monitor`** (`webapp/pages/monitor.tsx`) — responde à dúvida
  "achei 1 resultado: os outros provedores falharam, ou de fato não
  tinha?". Chrome no padrão da 2ª página (Head pt-BR + `applySavedTheme`
  pós-mount + card `rounded-2xl` com tokens de tema + link de voltar),
  com link **"Monitor"** no header da home (pill discreta) e 3 painéis
  code-split (`next/dynamic`, padrão T24), CADA UM com fallback
  silencioso próprio (T20: 404/endpoint ausente/shape quebrado → o
  painel se oculta; a página nunca quebra):
  - **Provedores ao vivo** (`MonitorProviderBoard`) — `GET /api/sources`
    com auto-refresh ~15s (AbortController por tick + cleanup em
    unmount): tabela semântica com status por **texto** (colorblind-
    safe), última coleta em tempo relativo, success rate, p50 e BFF
    ratio ('—' quando o campo vem `null` — postura honesta).
  - **Buscas recentes** (`MonitorRecentSearches`) — `GET /api/searches`
    (M2, ring buffer em memória) com auto-refresh ~10s + botão de
    refresh manual: ORIGEM → DESTINO + data + tempo relativo + total,
    EXPANDÍVEL por fonte (`<button aria-expanded>`) com chips de status
    ok/zero/erro/timeout/pulada + n_rotas + duração; `cache_hit` →
    selo "atendida do cache local — nenhuma operadora chamada"; `erro`
    → mensagem da linha; `[]` → linha vazia honesta (histórico em
    memória, some no restart da API).
  - **Eventos ao vivo** (`MonitorLiveEvents`) — `GET /api/events` (M3,
    cauda do JSONL da auditoria do stealth) com auto-refresh ~30s:
    tipo + fonte + tempo relativo + resumo curto (saída, caminho
    bff/browser, duração, challenge, chaves faltantes/drift).
- **Regressão zero**: rewrites novos de `/api/searches` e `/api/events`
  no `next.config.js` (lição D1 — sem rewrite o fetch relativo 404a no
  servidor Next e o painel se esconderia para sempre), tempo relativo
  compartilhado em `webapp/lib/relative-time.ts`, i18n pt/en completo e
  a11y T21 (status por texto, tabela semântica, `aria-live` só no
  contador). Zero dependência nova.

**Recursos da onda R1 — cobertura de operadoras (02/01/2027):**

- **Módulo genérico de operadoras** (`src/scrapers/operadora.py` +
  `operadora_bff.py`) — responde à "cobertura gigantesca": as OTAs (as 8
  fontes acima) NÃO carregam as rotas regionais curtas de interior; a
  onda traz 1 código, N operadoras por config (seção `operadoras:` no
  `config/default_settings.yaml`), zero dependência nova:
  - **Expresso do Sul / Viação 1001 / Cometa** — plataforma white-label
    JCA Holding/Wemobi (`api.jcatlm.com.br`, 1 API por `company_id`;
    auth em 2 passos `client_credentials` público com cache de token;
    e-commerce completo no site);
  - **Guairá** (Viação Danúbio Azul, Grupo Vida) — portal white-label da
    ClickBus (`clientId` 10810, slugs ClickBus);
  - **Águia Branca** — catálogo JSON unauth (Strapi): min-preço/duração/
    distância por rota SEM horários — entra como cobertura de rota
    (`segments: false`, critério CR-1 da casa; trechos completos só do
    motor HTML, pendente p/ R2);
  - **Costa Verde** — veredito `sem_venda_online` documentado
    (`docs/recon_costa_verde.md`): domínio registrado mas nunca no ar —
    fora do escopo de propósito.
  - Cada operadora sai BFF em 1º, Camoufox intacto de fallback e
    sentinela `bff_drift` T1; os 6 recons (descoberta offline do bundle
    + probes) estão em `docs/recon_*.md`.
  - **Estado honesto:** o módulo ainda está FORA do fan-out do
    `/api/search` (as 8 OTAs seguem inalteradas, `PROVIDER_CLASSES`
    intacto) — a incorporação das operadoras na busca da casa fica
    pendente para a próxima onda.
- **Suíte**: rápida 711 → **753** (752 passing + 1 skip; +42 em
  `test_operadora.py`/`test_operadora_bff.py`) e `integration` 6 → **8**
  (2 fumaças de rede real: handshake jcatlm ao vivo + autocomplete
  Guairá).

Há também a página de **aviso de privacidade** em [`/privacidade`](webapp/pages/privacidade.tsx)
(a versão completa está em [`docs/privacy.md`](docs/privacy.md)).

---

## Testes

O projeto possui **suíte rápida (mocks/lógica + contrato hermético) + 8 testes de integração + 5 testes e2e manuais de browser** — três níveis — mais **179 testes de componente da webapp (Vitest, em 22 arquivos)**. A suíte rápida cresce com o repositório (**753** testes em 02/01/2027, depois da onda R1 — cobertura de operadoras; antes era 711 na onda M1 — monitor ao vivo, 690 na onda 2027-01b, 683 na onda de otimizações O1–O20, 638 na onda T1–T31, e 386 antes disso); as contagens exatas ficam no CI/`docs/ci.md`.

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

- **Scrapers**: ClickBus, Buser, FlixBus, Buson, BlaBlaCar, DeOnibus, QueroPassagem, BusBud (mocks)
- **Stealth**: pool de saídas, identidades, block detector, orquestrador, pacer diário, comportamento humano, prewarm, auditoria, doctor, captcha
- **Core**: Graph, Distance (BBOX + desvio de rota), Cache
- **Integração leve**: scraper + cache
- **Seed do e2e**: `test_e2e_seed_cache.py` valida o script que semeia o cache offline

**E2E offline/determinístico** (roda no job diário `e2e` do CI, sem tocar nas OTAs):

```bash
uv run python tests/e2e_seed_cache.py                  # a) semeia data/scraper_cache.db (rotas/datas fixas, ida + pernas de volta; cobre as 8 providers — 448 registros; T14 adicionou o BusBud)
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

> **Reprodutibilidade entre fusos/máquinas (UT-1/UT-2):** as expirações
> (cache SQLite, config, seed do e2e) são estocadas em **UTC-epoch**
> (`src/utc.py` — `time.time()`, independente do fuso local), então a suíte
> e o e2e offline reproduzem em qualquer runner/máquina. O que **não** migrou:
> datas de usuário (DATA de calendário local — o "hoje" do viajante, BRT) e
> a janela de horas mudas do pacer (regra de negócio, segue BRT).

---

## Progresso atual

| Módulo | Status | Observações |
|--------|--------|-------------|
| Base de cidades | ✅ Concluído | 5.555 cidades com slugs normalizados |
| Scraper ClickBus | ✅ Funcional | BFF direta + browser stealth + formulário humano + fallback |
| Scraper Buser | ✅ Funcional | NUXT/DOM via browser stealth + formulário humano + fallback |
| Scraper FlixBus | ✅ Funcional | BFF direta (global.api v4/search) + Camoufox como fallback |
| Scrapers restantes | ✅ Concluído | DeOnibus/Buson/BlaBlaCar com BFF direta + browser fallback (onda BFF); **QueroPassagem reativada via BFF** (T15, 2027-01); **BusBud adicionado** (T14, 8ª fonte) |
| Cálculo de rotas | ✅ Concluído | Haversine + graph + hubs + **BBOX pré-filtrado** + desvio de rota |
| **Anti-detecção** | ✅ Concluído | pool IP + identidades + rotação + ritmo + comportamento + captcha opcional + **validador multi-alvo (T13)** |
| **Operação do stealth** | ✅ Concluído | `doctor` (diagnóstico), `prewarm` (pool quente), `audit` (histórico JSONL) |
| **CLI enxuta** | ✅ Concluído | modo interativo removido (Fase 3); `findbus` = `doctor`/`prewarm`/`prime`/`status`/`report`/`cities`/`wipe` |
| **CI/CD** | ✅ Concluído | GitHub Actions: `fast` + `fast-windows` + `webapp` (PR) e `integration` + `e2e offline` (diário); **cobertura CV-1 movida p/ o diário (T29)**; actions em Node 24 |
| **API P4** | ✅ Concluído | streaming SSE `GET /api/search/stream` (partial/done/error; POST intacto = fallback) + `GET /api/sources` + segurança opcional DE-2 (`backend/security.py`: rate-limit em memória, auth `X-API-Key`, security headers — 100% stdlib) |
| **Webapp P5** | ✅ Concluído | render progressivo (EventSource + fallback POST), CSP em produção (build forçado p/ webpack), PWA offline (registro só em produção), i18n pt/en sem dep nova, `SourcesPanel` |
| **UTC (UT-1/UT-2)** | ✅ Concluído | expirações em UTC-epoch (`src/utc.py`) — reprodutível entre fusos/máquinas; datas de usuário e horas mudas do pacer seguem BRT |
| **Cobertura (CV-1)** | ✅ Concluído | passo instrumentado (`--cov=src`) **no job diário `integration` (T29, 2027-01)** + artifact `coverage-report` — medida observada, **não** gate |
| **Onda BFF** | ✅ Concluído | 7/7 fontes com caminho BFF: FlixBus, DeOnibus, Buson e BlaBlaCar (módulos `*_bff.py` com curl_cffi, BFF 1ª + fallback browser intacto; ClickBus/Buser já tinham BFF; QueroPassagem já era HTTP direto); suíte rápida 302 → 386 |
| **Onda T1–T31** | ✅ Concluído | **8/8 fontes BFF** (BusBud T14 + qpx BFF T15 reativada); dados aditivos `TripSegment` (T3) + guard FlixBus (T4); sentinela de drift BFF (T1) + métricas por fonte (T2) + validador multi-alvo do pool (T13); `price_history` (T7) / `prices/calendar` (T8) / combo ida&volta (T9) / `passengers` (T10) / `watches` (T11) / `price_conflict` (T12); CLI `status`/`report`/`cities` + `prime --smart` (T5/T6/T26/T27/T28); webapp URL state/favoritos/calendário/a11y/.ics/summary/code-split/`SourcesPanel`+métricas (T18–T25); hardening de deploy público (T30); cobertura no CI diário (T29); higiene hermeticidade (T31). Suíte rápida 386 → **638**; webapp 65 → **134** |
| **Onda O1–O20 (otimizações)** | ✅ Concluído | Otimizações 2027-01: teto comum de timeout BFF (O1) + poll napi 30s (O5) + caches de processo (O6/O8) + reuso de sessão DataDome (O7); evento SSE `start` (O2) + hubs parciais no timeout (O3) + orçamento global ida&volta (O4); webapp: Poppins enxuta −54% de woff2 (O9), SW quota-isolado (O10), `memo(ResultCard)` (O11), retry transitório SSE (O12); dados: malhas 1 load/save (O13), SQLite WAL + 1 commit/scrape + GC 365d (O14/O15), singleton de `CityRepository` nas CLIs (O16); débito técnico: booking URL de fonte única (O17), fábrica de sentinela T1 (O18), `_bff_first_search` em `base.py` (O19); split do `backend/main.py` em `pipeline.py`+`endpoints.py` (O20). Suíte rápida 638 → **683**; webapp 134 → **141** |
| **Onda 2027-01b (dashboard + Camoufox-dev)** | ✅ Concluído | **Dashboard de preço local** (D1–D5, `PriceHistory`): min-preço/dia em SVG puro com hover/tooltip + "menor na janela"/"viagem mais barata registrada"/tendência 7d — consome `GET /api/prices/history` (T7, dado LOCAL), fallback silencioso, a11y, i18n pt/en; rewrite do endpoint no `next.config.js`. **Camoufox em caminho não-ASCII** (C1): fix de descompressão seletiva do `values.dat` (`camoufox_fpgen.py`, hash validado pelo pin, `.zst` intactos, zero dep nova) + seção "Caminho browser" no `findbus doctor` + evidência de browser real (`test_camoufox_fpgen_integration.py`, `integration`; screenshots em `data/debug_camoufox_smoke/`). Suíte rápida 683 → **690**; webapp 141 → **162**; `integration` 4 → **6** |
| **L1 — logo da casa (2027-01)** | ✅ Concluído | Branding: logo do usuário em 3 variantes (preto/dourado/branco, fundo transparente) em `webapp/public/logo/` — header troca preto/branco por tema (CSS-puro `[data-theme]`, padrão W-2); a dourada (accent `--gold`) gera favicon 64, apple-touch 180 e ícones PWA 192/512 (`public/icons/`, resampler stdlib, zero dep nova) + banner do README. Anteriores: favicon SVG genérico + ícones de `generate_icons.py` (script fica só de referência). Webapp 162 → **163** |
| **Onda M1 — monitor ao vivo (2027-01)** | ✅ Concluído | Dashboard ao vivo "achei 1 resultado, os outros provedores falharam?": **M1/M2** `GET /api/searches` (ring buffer em memória das buscas finalizadas, POST+SSE pelo mesmo registro; status por fonte ok/zero/erro/timeout/pulada + `cache_hit`/`return_total`/`erro`; efêmero por design, zero disco, 200 sempre); **M3** `GET /api/events` (cauda do JSONL da auditoria via `RotationAudit.tail`, verbatim, `[]` honesto se ausente); **M4** página `/monitor` com 3 painéis (Provedores ao vivo ~15s / Buscas recentes ~10s + manual / Eventos ao vivo ~30s), fallback silencioso por painel, rewrites novos (`/api/searches` + `/api/events`), link "Monitor" no header, `lib/relative-time.ts`, i18n pt/en, a11y T21. Ambos os endpoints fora de `OPEN_PATHS` (X-API-Key quando ativa). Suíte rápida 690 → **711**; webapp 163 → **179** |
| **Onda R1 — cobertura de operadoras (2027-01)** | ✅ Concluído | **Cobertura "gigantesca" de rotas regionais**: 6 recons de dica em `docs/recon_*.md` (Expresso do Sul / Viação 1001 / Cometa — JCA/Wemobi `jcatlm` `bff_viavel`; Guairá — ClickBus white-label; Águia Branca — Strapi catalog sem horários, `segments: false`; Costa Verde — `sem_venda_online`) + **módulo genérico orientado a config** (`src/scrapers/operadora.py` + `operadora_bff.py`, seção `operadoras:` do yaml — 5 operadoras, 1 código N marcas, zero dep nova, BFF 1º + Camoufox + sentinela T1). **Ainda FORA do fan-out do `/api/search`** (as 8 OTAs inalteradas — incorporação pendente). Suíte rápida 711 → **753**; `integration` 6 → **8** |
| Cache | ✅ Funcional | SQLite (WAL + busy_timeout, GC de `price_history` 365d), TTL 6h, cache-first (expiração estocada em UTC-epoch) + tabelas aditivas `price_history`/`watches` |
| API REST / Frontend | ✅ Funcionais | FastAPI (`backend/`, extra `backend`) + Next.js 16 (`webapp/`), CORS restrito a localhost (T30: abrível por env em deploy público) |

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
- [ ] Alertas de preço por e-mail/Telegram (o **watch local de preço** já existe — T11, `GET/POST/DELETE /api/watches`; o canal de notificação por e-mail/Telegram é que falta)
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
- Operadoras: ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson, BlaBlaCar, BusBud

---

**FindBus** — Encontre a melhor passagem. Pague menos. Viaje mais.
