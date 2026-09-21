# CLAUDE.md - FindBus Project

## Projeto
FindBus: Buscador local-first de passagens de ônibus com escala mais baratas.

## Arquitetura Atual
- **Core**: `src/core/graph.py` (cálculo de rotas), `src/core/distance.py` (distâncias)
- **Scrapers**: `src/scrapers/` (ClickBus, Buser, FlixBus)
- **Cache**: `src/cache/sqlite_cache.py`
- **Config**: `config/default_settings.yaml`
- **Dados**: `data/cidades_brazil.json` (118 cidades), `data/nominatim_cache.json`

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

## Qualidade
- Testes core: `test_graph.py`, `test_cache.py`, `test_scraper_cache_integration.py`
- Todos devem passar antes de considerar tarefa concluída
