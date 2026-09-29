# FindBus — Buscador Inteligente de Passagens de Ônibus

> Encontre a melhor viagem de ônibus no Brasil. Compare preços entre operadores e descubra rotas com escala que custam **muito menos** que a viagem direta.

## 📋 Sumário

- [O que é](#o-que-é)
- [Como funciona](#como-funciona)
- [Tecnologias usadas](#tecnologias-usadas)
- [Arquitetura do projeto](#arquitetura-do-projeto)
- [Requisitos](#requisitos)
- [Instalação](#instalação)
- [Uso](#uso)
- [Estrutura de pastas](#estrutura-de-pastas)
- [Testes](#testes)
- [Contribuindo](#contribuindo)

---

## O que é

**FindBus** é um buscador de passagens de ônibus 100% local que:
- Rasta preços de **7 operadoras** (ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson, BlaBLaCar)
- Calcula **rotas com escala** para encontrar economias de até 80%
- Funciona **offline** — não depende de APIs externas pagas
- Tem **interface web** responsiva e rápida

### Principais funcionalidades

- Busca por origem, destino e data
- Comparação de preços em tempo real entre múltiplas operadoras
- Sugestão automática de rotas com escala (hubs como São Paulo, Campinas, Belo Horizonte)
- Cálculo de economia em relação à viagem direta
- Filtros por preço, horário e operadora
- Ordenação por menor preço, duração ou economia

---

## Como funciona

1. **Busca**: Você informa origem, destino e data
2. **Scraping**: O sistema consulta 7 operadoras simultaneamente
3. **Cálculo de rotas**: Se não houver preço viável direto, o sistema calcula rotas com escala usando hubs estratégicos
4. **Comparação**: Todos os resultados são consolidados, ordenados e apresentados
5. **Rezerva**: Links diretos para cada operadora com a melhor oferta

---

## Tecnologias usadas

| Camada | Tecnologia |
|--------|------------|
| **Backend** | FastAPI + Python 3.11+ |
| **Frontend** | Next.js 14 + TypeScript + Tailwind CSS |
| **Scraping** | Playwright (ClickBus, Buser) + Camoufox (FlixBus, Buson, BlaBLaCar) |
| **Banco de dados** | SQLite (cache de rotas) |
| **Rotas** | Graph algorithm com Haversine distance |
| **Cidades** | 5.570 cidades brasileiras com slugs normalizados |

---

## Arquitetura do projeto

```
findbus/
├── backend/           # FastAPI (rotas da API)
│   └── main.py       # Endpoint /search
├── src/
│   ├── core/         # Graph (rotas), Distance (cálculos)
│   ├── scrapers/     # 7 scrapers (ClickBus, Buser, FlixBus, etc.)
│   ├── cache/        # SQLite cache para performance
│   └── main.py       # Orchestrator (safe_search)
├── webapp/           # Next.js frontend
│   ├── pages/        # Páginas da UI
│   ├── components/   # Componentes React
│   └── public/       # Arquivos estáticos
├── config/           # Configurações YAML
├── data/             # Cidades brasileiras (JSON)
├── tests/            # Testes unitários e integração
└── cache/            # Cache SQLite (não comitável)
```

---

## Requisitos

- **Python 3.11+**
- **Node.js 18+**
- **Playwright** (instalado automaticamente pelo projeto)
- **Git**

---

## Instalação

### 1. Clone o repositório

```bash
git clone https://github.com/seu-usuario/findbus.git
cd findbus
```

### 2. Configure o ambiente Python

```bash
# Criar ambiente virtual
python -m venv .venv

# Ativar
# Windows:
.venv\Scripts\activate
# Linux/Mac:
source .venv/bin/activate

# Instalar dependências
pip install -r requirements.txt
# ou se usar uv:
uv pip install -r requirements.txt
```

### 3. Configure o frontend

```bash
cd webapp
npm install
cd ..
```

### 4. Configure variáveis de ambiente (opcional)

```bash
cp .env.example .env
# Edite o .env se precisar de configurações específicas
```

---

## Uso

### Iniciar o backend

```bash
# No diretório raiz do projeto:
.venv/Scripts/python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```

O backend estará disponível em: `http://localhost:8000`

- `GET /` —health check
- `POST /search` — busca de passagens

### Iniciar o frontend

```bash
cd webapp
npm run dev
```

O frontend estará disponível em: `http://localhost:3000`

### Testar a API manualmente

```bash
# Buscar passagens São Paulo → Rio de Janeiro
curl -X POST http://localhost:8000/search \
  -H "Content-Type: application/json" \
  -d '{
    "origin": "são paulo",
    "destination": "rio de janeiro",
    "date": "2025-12-25"
  }'
```

### Testes

```bash
# Rodar todos os testes
python -m pytest tests/ -v

# Rodar testes específicos
python -m pytest tests/test_graph.py -v
python -m pytest tests/test_clickbus_scraper.py -v
```

---

## Estrutura de pastas

| Pasta | Descrição |
|-------|-----------|
| `backend/` | API FastAPI com endpoint de busca |
| `src/core/` | Lógica de graph e distância |
| `src/scrapers/` | Scrapers de cada operadora |
| `src/cache/` | Cache SQLite para performance |
| `webapp/` | Frontend Next.js |
| `config/` | Configurações YAML |
| `data/` | Banco de cidades brasileiras |
| `tests/` | Testes unitários e integração |

---

## Testes

O projeto possui **82 testes unitários** que cobrem:

- **Scrapers**: ClickBus (18), Buser (6), FlixBus (6), Buson (7), BlaBLaCar (8), DeOnibus (6), QueroPassagem (3)
- **Core**: Graph (4), Distance (10), Cache (2)
- **Integração**: API search (1), E2E (1), Scraper cache (1)

### Executar testes

```bash
# Todos os testes
python -m pytest tests/ -v

# Somente scrapers
python -m pytest tests/test_*_scraper.py -v

# Somente core
python -m pytest tests/test_graph.py tests/test_distance.py tests/test_cache.py -v
```

---

## Contribuindo

1. Fork o projeto
2. Crie uma branch (`git checkout -b feature/MinhaFeature`)
3. Commit (`git commit -m 'feat: Adiciona nova feature'`)
4. Push (`git push origin feature/MinhaFeature`)
5. Abra um Pull Request

---

## Agradecimentos

- [Scrapling](https://github.com/D4Vinci/scrapling) — biblioteca de scraping
- [Camoufox](https://github.com/D4Vinci/Camoufox) — anti-deteção
- [Crawl4AI](https://github.com/unclecode/crawl4ai) — extração semântica
- Operadoras: ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson, BlaBLaCar

---

**FindBus** — Encontre a melhor passagem. Pague menos. Viaje mais.

1. **Busca em tempo real** nos principais sites de venda de passagens (ClickBus, Buser, FlixBus, QueroPassagem).
2. **Calcula rotas com escala** para encontrar combinações mais baratas que a passagem direta.
3. **Mostra economia** em tempo real — "Ganhe R$ 85,00 viajando de Ribeirão Preto → São Paulo → Curitiba".

### Diferenciais

- ✅ **Dados reais** — usa scraping autêntico, sem dados sintéticos.
- ✅ **Rotas com escala** — calcula hubs intermediários para economizar dinheiro.
- ✅ **100% local** — nenhum dado de viagem é enviado para servidores externos (exceto os sites de ônibus que você já acessa).
- ✅ **Anti-deteção** — usa Camoufox e técnicas avançadas para evitar bloqueios.
- ✅ **Cache inteligente** — resultados são cacheados para evitar requisições repetidas.

---

## Como funciona

### Fluxo de busca

```
Usuário digita: Ribeirão Preto → Curitiba, 25/12/2026
         ↓
[1] Sistema resolve as cidades (busca por nome + estado)
         ↓
[2] Calcula distância direta entre as cidades
         ↓
[3] Identifica cidades-hub possíveis (Ribeirão Preto → SP → Curitiba)
         ↓
[4] Dispara scrapers em paralelo (ClickBus, Buser, FlixBus, QueroPassagem)
         ↓
[5] Combina trechos (A→Hub + Hub→B) e calcula economia
         ↓
[6] Ordena por preço e exibe resultados
```

### Exemplo prático

| Rota | Preço direto | Preço com escala | Economia |
|------|-------------|-----------------|----------|
| Ribeirão Preto → Curitiba | R$ 180,00 | R$ 142,00 (via São Paulo) | **-R$ 38,00 (21%)** |
| São Paulo → Belo Horizonte | R$ 95,00 | R$ 78,00 (via Barreiro) | **-R$ 17,00 (18%)** |

---

## Tecnologias usadas

### Backend (Python)

| Tecnologia | Versão | Uso |
|-----------|--------|-----|
| **Playwright** | >=1.40.0 | Automação de navegador para scraping |
| **Scrapling** | >=0.2.0 | Benchmark de scraping async |
| **Camoufox** | v0.5.6 | Anti-deteção (camouflages o Chrome como humano) |
| **Crawl4AI** | latest | Extração semântica avançada (planejado) |
| **Pydantic** | >=2.6.0 | Validação de dados |
| **NetworkX** | >=3.2.1 | Cálculo de rotas e grafos |
| **FastAPI** | — | API REST (backend) |
| **SQLite** | nativo | Cache de resultados |
| **PyYAML** | >=6.0.1 | Configuração |

### Frontend (React + Next.js)

| Tecnologia | Versão | Uso |
|-----------|--------|-----|
| **Next.js** | 13.5.6 | Framework React |
| **React** | 18.2.0 | UI |
| **Tailwind CSS** | 3.3.3 | Estilização |
| **TypeScript** | — | Tipagem |

---

## Arquitetura do projeto

```
findbus/
├── src/                        # Backend Python
│   ├── main.py                 # Entry point CLI
│   ├── config.py               # Configuração e settings
│   ├── core/
│   │   ├── models.py           # Modelos de dados (City, TripSegment, RouteOption)
│   │   ├── distance.py         # Cálculos geográficos (haversine, hubs)
│   │   └── graph.py            # Álgebra de rotas (combinação de trechos)
│   ├── scrapers/
│   │   ├── base.py             # Classe base para scrapers
│   │   ├── clickbus.py         # Scraper ClickBus
│   │   ├── buser.py            # Scraper Buser
│   │   ├── flixbus.py          # Scraper FlixBus
│   │   └── queropassagem.py    # Scraper QueroPassagem
│   └── cache/
│       └── sqlite_cache.py     # Cache SQLite
├── backend/
│   ├── main.py                 # API FastAPI
│   └── scripts/
│       └── fetch_cities.py     # Atualiza base de cidades
├── webapp/                     # Frontend Next.js
│   ├── pages/
│   │   └── index.tsx           # Página principal
│   └── components/
│       ├── Input.tsx           # Input com autocompletar
│       ├── Button.tsx          # Botão estilizado
│       ├── ResultCard.tsx      # Card de resultado
│       ├── DateGrid.tsx        # Seletor de datas
│       └── Modal.tsx           # Modal de detalhes
├── tests/                      # Testes
│   ├── test_distance.py
│   ├── test_graph.py
│   ├── test_cache.py
│   └── test_e2e*.py
├── config/
│   └── default_settings.yaml   # Configurações YAML
├── data/
│   └── cidades_brazil.json     # Base de cidades (118 cidades hub)
├── cache/
│   └── scraper_cache.db        # Cache SQLite (gerado)
├── docs/
│   └── expansion-plan.md       # Plano de expansão
├── pyproject.toml              # Dependências Python
├── webapp/package.json         # Dependências Node.js
└── README.md                   # Este arquivo
```

---

## Requisitos

- **Python 3.11+**
- **Node.js 18+**
- **Playwright browsers** (instalados automaticamente)
- **Git**

---

## Instalação

### 1. Clonar o repositório

```bash
git clone https://github.com/gabriell-c/FindBus.git
cd findbus
```

### 2. Configurar ambiente Python

```bash
# Criar ambiente virtual
python -m venv .venv

# Ativar
# Windows:
.venv\Scripts\activate
# Linux/Mac:
source .venv/bin/activate

# Instalar dependências
pip install -e ".[dev]"
```

### 3. Instalar browsers do Playwright

```bash
playwright install
```

### 4. Configurar variáveis de ambiente

```bash
cp .env.example .env
# Edite .env conforme necessário
```

### 5. Instalar frontend

```bash
cd webapp
npm install
cd ..
```

---

## Uso

### Modo CLI (terminal)

```bash
# Executar busca
python -m src.main

# Digite:
# 1. Cidade de origem (ex: Ribeirão Preto)
# 2. Cidade de destino (ex: Curitiba)
# 3. Data (YYYY-MM-DD)
```

### Modo API (backend)

```bash
# Iniciar servidor
python -m uvicorn backend.main:app --reload --port 8000
```

Testar endpoint:
```bash
curl -X POST http://localhost:8000/api/search \
  -H "Content-Type: application/json" \
  -d '{"origin": "São Paulo", "destination": "Curitiba", "date": "2026-12-25"}'
```

### Modo Web (frontend)

```bash
# Iniciar backend em um terminal
python -m uvicorn backend.main:app --reload --port 8000

# Iniciar frontend em outro terminal
cd webapp
npm run dev
```

Abrir: http://localhost:3000

---

## Estrutura de pastas

### `src/` — Backend principal
- `main.py`: Interface CLI com o usuário
- `config.py`: Carrega configurações do YAML
- `core/`: Lógica de negócios (distâncias, rotas, grafos)
- `scrapers/`: Scrapers para cada operadora
- `cache/`: Sistema de cache SQLite

### `backend/` — API FastAPI
- `main.py`: Servidor HTTP com endpoints REST
- `scripts/`: Scripts utilitários (busca de cidades, probes)

### `webapp/` — Frontend Next.js
- `pages/`: Páginas da aplicação
- `components/`: Componentes React reutilizáveis

### `tests/` — Testes
- Testes unitários para.distance e graph
- Testes E2E com Playwright
- Testes de integração com cache

### `config/` — Configurações
- `default_settings.yaml`: Parâmetros ajustáveis (timeout, radius, pop)

### `data/` — Dados
- `cidades_brazil.json`: Base de cidades com coordenadas e slugs

---

## Progresso atual

| Módulo | Status | Observações |
|--------|--------|-------------|
| Base de cidades | ✅ Concluído | 118 cidades hub com slugs para scrapers |
| Scraper ClickBus | ✅ Funcional | Busca direta e combinações |
| Scraper Buser | ✅ Funcional | Versão corrigida e estável |
| Scraper FlixBus | ✅ Funcional | Com fallback |
| Scraper QueroPassagem | 🔄 Em desenvolvimento | Probes iniciais realizados |
| Cálculo de rotas | ✅ Concluído | Haversine + graph + hubs |
| API REST | ✅ Funcional | FastAPI com endpoints completos |
| Frontend | ✅ Funcional | Next.js + Tailwind, busca e exibição |
| Cache | ✅ Funcional | SQLite, TTL configurável |
| Tests | 🔄 Parcial | Unitários OK, E2E em ajuste |

### Melhorias implementadas

- ✅ Remoção de dados sintéticos (agora usa apenas dados reais)
- ✅ Sistema de cache com TTL
- ✅ Hubs inteligentes com BBOX filtering
- ✅ Anti-deteção com Camoufox
- ✅ Timeout e resiliência nos scrapers

---

## Melhorias futuras

### Fase 1 — Expansão de fontes
- [ ] Finalizar scraper QueroPassagem
- [ ] Adicionar Buson e DeOnibus
- [ ] Suporte a BlaBlaCar (rodoviário)

### Fase 2 — Inteligência
- [ ] Machine learning para prever preço
- [ ] Alertas de preço por e-mail/Telegram
- [ ] Recomendação de melhores horários

### Fase 3 — Escala
- [ ] Expansão para todas as 5.571 cidades brasileiras
- [ ] Docker para deploy simplificado
- [ ] CI/CD com GitHub Actions

### Fase 4 — UX
- [ ] App mobile (React Native)
- [ ] Mapa interativo de rotas
- [ ] Comparador lado a lado

---

## Testes

### Rodar testes unitários

```bash
pytest tests/ -v
```

### Rodar testes E2E

```bash
# Iniciar servidor primeiro
python -m uvicorn backend.main:app --port 8000

# Em outro terminal
pytest tests/test_e2e_browser.py -v --headed
```

### Cobertura

```bash
pytest --cov=src --cov-report=html tests/
```

---

## Licença

MIT License — veja [LICENSE](LICENSE) para detalhes.

---

## Contribuindo

1. Fork o projeto
2. Crie uma branch (`git checkout -b feature/MinhaFeature`)
3. Commit (`git commit -m 'feat: Adiciona nova feature'`)
4. Push (`git push origin feature/MinhaFeature`)
5. Abra um Pull Request

---

## Agradecimentos

- [Scrapling](https://github.com/D4Vinci/scrapling) — biblioteca de scraping
- [Camoufox](https://github.com/D4Vinci/Camoufox) — anti-deteção
- [Crawl4AI](https://github.com/unclecode/crawl4ai) — extração semântica
- Operadoras: ClickBus, Buser, FlixBus, QueroPassagem

---

**FindBus** — Encontre a melhor passagem. Pague menos. Viaje mais.
