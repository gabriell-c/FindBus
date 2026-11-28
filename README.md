# FindBus — Buscador Inteligente de Passagens de Ônibus

> Encontre a melhor viagem de ônibus no Brasil. Compare preços entre operadores e descubra rotas com escala que custam **muito menos** que a viagem direta.

## 📋 Sumário

- [O que é](#o-que-é)
- [Como funciona](#como-funciona)
- [Tecnologias usadas](#tecnologias-usadas)
- [Arquitetura do projeto](#arquitetura-do-projeto)
- [Sistema anti-detecção](#sistema-anti-detecção-100-grátis-construído-do-zero)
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
| **Backend** | FastAPI + Python 3.11+ |
| **Frontend** | Next.js + TypeScript + Tailwind CSS |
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
│   └── main.py               # Endpoints /search
├── src/
│   ├── main.py               # CLI + orquestração (safe_search)
│   ├── config.py             # Settings (YAML + env)
│   ├── core/
│   │   ├── models.py         # City, TripSegment, RouteOption
│   │   ├── distance.py       # Haversine, hubs, BBOX
│   │   └── graph.py          # Cálculo de rotas (combinação de trechos)
│   ├── scrapers/
│   │   ├── base.py           # Cache-first + contrato dos scrapers
│   │   ├── clickbus.py       # BFF direta (curl_cffi) + browser stealth
│   │   ├── buser.py          # NUXT/DOM via browser stealth
│   │   ├── flixbus.py        # Camoufox + formulário
│   │   ├── queropassagem.py / deonibus.py / buson.py / blablacar.py
│   │   ├── stealth/          # ★ Sistema anti-detecção
│   │   │   ├── exit_pool.py       # pool de saídas IP grátis (colhe/valida/pune)
│   │   │   ├── identity.py        # identidades sintéticas coerentes
│   │   │   ├── block_detector.py  # sinais de bloqueio + score EWMA por IP
│   │   │   ├── orchestrator.py    # pares IP↔identidade, cooldown, fallback
│   │   │   └── captcha.py         # resolução opcional (2captcha via env)
│   │   └── utils/
│   │       ├── stealth.py            # pacer (ritmo/ciclo diário) + BFF + comportamento
│   │       └── slugify.py
│   └── cache/
│       └── sqlite_cache.py   # cache SQLite com TTL
├── webapp/                   # Frontend Next.js
├── config/
│   └── default_settings.yaml # seção scraping: + stealth: + sources:
├── data/
│   ├── cidades_brazil.json   # base de cidades com slugs
│   ├── stealth_state/        # estado do stealth (gerado, não versionado)
│   └── browser_profile/      # perfis por identidade (gerado, não versionado)
└── tests/                    # 103 testes (unit + integração)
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
| **Pacer** | `utils/stealth.py` | Intervalo 3–8s, teto/hora, **horas mudas** (01–06h) e **pausa de café** |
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

### Forçar um refresh do pool de saídas

```python
from src.scrapers.stealth.orchestrator import orchestrator
orchestrator.refresh_pool(force=True)   # colhe + valida saídas grátis
```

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

---

## Requisitos

- **Python 3.11+**
- **Node.js 18+**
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
uv sync                      # recomendado
# ou:
pip install -e ".[dev]"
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
npm install
cd ..
```

### 5. Variáveis de ambiente (opcional)

```bash
# Para resolver captcha (free tier do 2captcha)
export CAPTCHA_API_KEY="sua-chave"
# E no config/default_settings.yaml: stealth.captcha_solver: "2captcha"
```

---

## Uso

### CLI

```bash
python -m src.main
# 1. Cidade de origem (ex.: Ribeirão Preto)
# 2. Cidade de destino (ex.: Curitiba)
# 3. Data (AAAA-MM-DD)
```

### API (backend)

```bash
python -m uvicorn backend.main:app --reload --port 8000
```

```bash
curl -X POST http://localhost:8000/api/search \
  -H "Content-Type: application/json" \
  -d '{"origin": "São Paulo", "destination": "Curitiba", "date": "2026-12-25"}'
```

### Web (frontend)

```bash
python -m uvicorn backend.main:app --port 8000   # terminal 1
cd webapp && npm run dev                          # terminal 2
# abrir http://localhost:3000
```

---

## Testes

O projeto possui **103 testes** (exceto E2E), em dois níveis:

**Suíte rápida** (~6s, roda sempre — mocks e lógica pura):

```bash
python -m pytest tests/ -q
# o addopts do pyproject já exclui os testes de rede real automaticamente
```

**Suíte de integração** (rede real — browser + orquestrador + pool de saídas; roda no CI):

```bash
python -m pytest tests/ -m integration -v
```

Marcados como `integration` (4 testes): `test_api_search.py` (busca completa via API)
e 3 buscas reais do `test_flixbus_scraper.py`. O restante cobre:

- **Scrapers**: ClickBus, Buser, FlixBus, Buson, BlaBlaCar, DeOnibus, QueroPassagem (mocks)
- **Stealth**: pool de saídas, identidades, block detector, orquestrador, pacer diário, comportamento humano, captcha
- **Core**: Graph, Distance, Cache
- **Integração leve**: scraper + cache

> E2E (`tests/test_e2e*.py`) abre navegador real — rode à parte.

---

## Progresso atual

| Módulo | Status | Observações |
|--------|--------|-------------|
| Base de cidades | ✅ Concluído | slugs normalizados por operadora |
| Scraper ClickBus | ✅ Funcional | BFF direta + browser stealth + fallbacks |
| Scraper Buser | ✅ Funcional | NUXT/DOM via browser stealth |
| Scraper FlixBus | ✅ Funcional | Camoufox + formulário |
| Scrapers restantes | 🔄 Em desenvolvimento | QueroPassagem, DeOnibus, Buson, BlaBlaCar |
| Cálculo de rotas | ✅ Concluído | Haversine + graph + hubs |
| **Anti-detecção** | ✅ Concluído | pool IP + identidades + rotação + ritmo + captcha opcional |
| Cache | ✅ Funcional | SQLite, TTL 6h, cache-first |
| API REST / Frontend | ✅ Funcionais | FastAPI + Next.js |

---

## Melhorias futuras

### Stealth (avanço)

- [ ] Proxy residencial de baixo custo (plano free do Mysterium) para reforçar o pool
- [ ] Simulação de digitação no formulário (hoje: home + deep-link + interação)
- [ ] Dashboard de status do stealth (pool, identidades, suspeitas) no terminal

### Produto

- [ ] Machine learning para prever preço
- [ ] Alertas de preço por e-mail/Telegram
- [ ] Expansão para as 5.571 cidades brasileiras
- [ ] Docker + CI/CD com GitHub Actions
- [ ] App mobile (React Native)

---

## Contribuindo

1. Fork o projeto
2. Crie uma branch (`git checkout -b feature/minha-feature`)
3. Commits pequenos no padrão Conventional (`feat:`, `fix:`, `refactor:`)
4. Rode `python -m pytest tests/ -v` antes de enviar
5. Abra um Pull Request

---

## Agradecimentos

- [Scrapling](https://github.com/D4Vinci/scrapling) — biblioteca de scraping
- [Camoufox](https://github.com/D4Vinci/Camoufox) — Firefox anti-deteção
- [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) — Chromium inde detectável
- [curl_cffi](https://github.com/lexiforest/curl_cffi) — TLS de navegador em Python
- [2captcha](https://2captcha.com/) — resolução de captcha (opcional, free tier)
- Operadoras: ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson, BlaBlaCar

---

**FindBus** — Encontre a melhor passagem. Pague menos. Viaje mais.
