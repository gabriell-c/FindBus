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
- **Scrapers**: `src/scrapers/` (ClickBus, Buser, FlixBus, +4)
  - ClickBus/Buser: BFF direta + browser stealth + **formulário humano** (digitação) com fallback deep-link
  - FlixBus: Camoufox + identidade + formulário
- **Anti-detecção (100% grátis, do zero)**: `src/scrapers/stealth/`
  - `exit_pool.py` — pool de proxies grátis (colheita + validação + pontuação + rotação + GC)
  - `identity.py` — identidades sintéticas (UA/viewport/WebGL/locale/sec-ch-ua/hardware coerentes)
  - `block_detector.py` — score EWMA de suspeita por IP de saída + detecção de challenge
  - `orchestrator.py` — pares (IP, identidade), cooldown, retirada de identidade queimada, fallback IP direto, auditoria
  - `prewarm.py` — pré-aquece o pool (`python -m src.scrapers.stealth.prewarm [--force]`)
  - `doctor.py` — diagnóstico do sistema (`python -m src.scrapers.stealth.doctor [--json]`)
  - `audit.py` — histórico de rotações em JSONL (`data/stealth_state/rotation_events.jsonl`)
  - `captcha.py` — resolução opcional (2captcha via `CAPTCHA_API_KEY`); sem chave, só detecta e rotaciona
  - `src/scrapers/utils/stealth.py` — pacer (ritmo humano + horas mudas + pausa de café) + BFF direta + comportamento (home, digitação, mouse/scroll)
- **Cache**: `src/cache/sqlite_cache.py`
- **Config**: `config/default_settings.yaml` (seções `stealth:` e `scraping:` de ritmo)
- **Dados**: `data/cidades_brazil.json` (5.570 cidades), `data/nominatim_cache.json`
- **Estado stealth**: `data/stealth_state/` (pool/identidades/suspeitas/pares/eventos) + `data/browser_profile/`
- **CI/CD**: `.github/workflows/` (`fast` no PR + `integration` diário), `docs/ci.md`

> Stealth é 100% grátis e construído do zero. CLI: `findbus doctor` (diagnóstico) e
> `findbus prewarm` (pool quente). Para rodar interativo/mais difícil de detectar:
> `stealth.headed: true`. Para resolver captcha: `stealth.captcha_solver: "2captcha"` +
> env `CAPTCHA_API_KEY`.

## Plano de Expansão (Fases)
1. ✅ Fase 1: Expandir DB de cidades — **concluído** (`data/cidades_brazil.json` tem 5.570 cidades)
2. ✅ Fase 2: Melhorias no routing — **concluído** (BBOX pré-filtrado + desvio de rota em `distance.py`)
3. Fase 3: Remover fallback sintético
4. Fase 4a: Scraper QueroPassagem, DeOnibus
5. Fase 4b: Hydra Scraper (Buson, BlaBlaCar)
6. ✅ Fase 5: Atualizar testes — **concluído** (125 testes + marker `integration` + ruff)

**Adicionados nesta onda:**
- Operação do stealth: `doctor`, `prewarm`, `audit` (JSONL)
- CI/CD: GitHub Actions (`fast` + `integration` diário) + dependabot
- Ruff como padrão de lint (`[tool.ruff]` no `pyproject.toml`)

## Hooks Configurados
- **SessionEnd**: Roda testes core ao final de cada sessão
- **PreToolUse**: Verifica testes antes de commits git
- **Stop**: Verifica se o pedido foi 100% concluído antes de finalizar

## Qualidade
- Testes core: `test_graph.py`, `test_cache.py`, `test_scraper_cache_integration.py`
- Testes anti-detecção: `test_stealth_system.py` (pool, identidades, pacer diário, prewarm, auditoria, doctor, captcha)
- Testes de scrapers: `test_clickbus_scraper.py`, `test_buser_scraper.py`, `test_flixbus_scraper.py`
- **Total: 125 testes (rápidos) + 4 marcados `integration` (rede real)**
  - Rápida: `python -m pytest tests/ -q` (o `addopts` do pyproject já exclui `integration`)
  - Integração (CI): `python -m pytest tests/ -m integration -v`
- **Lint**: `python -m ruff check src/ tests/` (config em `pyproject.toml`)
- A suíte rápida + ruff devem passar antes de considerar qualquer tarefa concluída

## CI
- `.github/workflows/ci.yml` — job `fast` (push/PR): ruff + suíte rápida
- `.github/workflows/integration-daily.yml` — job `integration` (cron diário + dispatch): suíte de rede real
- `.github/dependabot.yml` — atualizações semanais (pip + github-actions)
- `docs/ci.md` — como o CI roda + equivalentes locais

## CI
- `.github/workflows/ci.yml` (job `fast`, a cada push/PR) + `integration-daily.yml` (cron diário)
- `.github/dependabot.yml` (pip + actions, semanal)
- `docs/ci.md` documenta os equivalentes locais
