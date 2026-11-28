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
- **Core**: `src/core/graph.py` (cálculo de rotas), `src/core/distance.py` (distâncias)
- **Scrapers**: `src/scrapers/` (ClickBus, Buser, FlixBus)
- **Anti-detecção (100% grátis, do zero)**: `src/scrapers/stealth/`
  - `exit_pool.py` — pool de proxies grátis (colheita + validação + pontuação + rotação + GC)
  - `identity.py` — identidades sintéticas (UA/viewport/WebGL/locale/sec-ch-ua/hardware coerentes)
  - `block_detector.py` — score EWMA de suspeita por IP de saída + detecção de challenge
  - `orchestrator.py` — pares (IP, identidade), cooldown, retirada de identidade queimada, fallback IP direto
  - `captcha.py` — resolução opcional (2captcha via `CAPTCHA_API_KEY`); sem chave, só detecta e rotaciona
  - `src/scrapers/utils/stealth.py` — pacer (ritmo humano + horas mudas + pausa de café) + BFF direta via curl_cffi
  - Comportamento humano: `warm_up_home` (chega pela home) + `simulate_human_activity` (mouse/scroll)
- **Cache**: `src/cache/sqlite_cache.py`
- **Config**: `config/default_settings.yaml` (inclui as seções `stealth:` e `scraping:` de ritmo)
- **Dados**: `data/cidades_brazil.json` (118 cidades), `data/nominatim_cache.json`
- **Estado stealth**: `data/stealth_state/` (pool/identidades/suspeitas/pares) + `data/browser_profile/` (perfis por identidade)

> Stealth é 100% grátis e construído do zero. Para rodar interativo/mais
> difícil de detectar: `stealth.headed: true`. Para resolver captcha:
> `stealth.captcha_solver: "2captcha"` + env `CAPTCHA_API_KEY`.

## Plano de Expansão (Fases)
1. Fase 1: Expandir DB de cidades (5.571 cidades)
2. Fase 2: Melhorias no routing (BBOX + desvio)
3. Fase 3: Remover fallback sintético
4. Fase 4a: Scraper QueroPassagem, DeOnibus
5. Fase 4b: Hydra Scraper (Buson, BlaBlaCar)
6. Fase 5: Atualizar testes

## Hooks Configurados
- **SessionEnd**: Roda testes core ao final de cada sessão
- **PreToolUse**: Verifica testes antes de commits git
- **Stop**: Verifica se o pedido foi 100% concluído antes de finalizar

## Qualidade
- Testes core: `test_graph.py`, `test_cache.py`, `test_scraper_cache_integration.py`
- Testes anti-detecção: `test_stealth_system.py` (pool, identidades, pacer diário, captcha)
- Testes de scrapers: `test_clickbus_scraper.py`, `test_buser_scraper.py`, `test_flixbus_scraper.py`
- Total: 103 testes, em dois níveis:
  - **Rápida (padrão, ~6s)**: `python -m pytest tests/ -q --ignore=tests/test_e2e.py --ignore=tests/test_e2e_browser.py`
    (o `addopts` no pyproject já exclui `integration` automaticamente)
  - **Integration (rede real, CI)**: `python -m pytest tests/ -m integration -v`
    (4 testes: `test_api_search.py` + 3 buscas reais do flixbus; lentos por rede/pacing)
- A suíte RÁPIDA deve passar antes de considerar qualquer tarefa concluída
