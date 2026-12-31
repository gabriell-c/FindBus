# examples/

O antigo `examples/demo.py` (demo de uso direto dos scrapers) ficou **obsoleto**
(async chamada síncrona, `requirements.txt`/porta/endpoint inexistentes, menção
ao pacote Scrapling — removido) e foi arquivado em
[`docs/archive/demo.py`](../docs/archive/demo.py) (header OBSOLETO, 2026-12-30).

## Fluxo atual (o que o demo tentava fazer hoje)

A busca de passagens **não** roda mais pelo CLI nem por uso direto dos
scrapers — sai pela API + webapp (o modo interativo foi removido na Fase 3):

```bash
# 1. Dependências (pyproject.toml é a fonte da verdade; uv.lock trava as versões)
uv sync --extra backend

# 2. API em 127.0.0.1:8000
uv run uvicorn backend.main:app --port 8000

# 3. Busca (a API é o ponto único — cache-first + orquestrador stealth por dentro)
curl -X POST http://127.0.0.1:8000/api/search \
  -H "Content-Type: application/json" \
  -d '{"origin": "São Paulo", "destination": "Curitiba", "date": "2026-12-25"}'
```

Ou, pela interface: `cd webapp && npm ci && npm run dev` → `http://localhost:3000`
com a API acima rodando. Operação do stealth (diagnóstico/pool): `findbus doctor`
e `findbus prewarm`.
