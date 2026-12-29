> **[OBSOLETO — arquivado em 2026-12-28]** Plano válido em 2026-09-20. As fases
> descritas foram concluídas e o estado real mudou: a base tem **5.570 cidades**
> (não 118), `max_route_deviation_factor` já está em **2.0** no
> `config/default_settings.yaml` (não "a mudar"), os 4 scrapers novos
> (QueroPassagem, DeOnibus, Buson, BlaBlaCar) estão prontos e testados, e
> `backend/synthetic_generator.py` não existe mais. Mantido apenas para
> histórico de decisão. Estado atual: `README.md` (seções "Progresso atual" e
> "Arquitetura").

# Expansion Plan: FindBus — Full Scale

**Date**: 2026-09-20
**Status**: In Progress
**Goal**: Expand to 5,571 cities, improve routing, add 4 new scrapers, remove synthetic fallback, implement "The Hydra Scraper"

---

## 1. Current State

### City Database
- **118 cities** in `data/cidades_brazil.json`
- Fields per city: `ibge_id`, `name`, `state`, `lat`, `lon`, `slug_clickbus`, `slug_buser`, `slug_flixbus`, `aliases`
- 7 hub cities in `config/hubs_coordenadas.json`

### Routing Rules (config/default_settings.yaml)
```yaml
rules:
  max_route_deviation_factor: 1.35    # ← TO BE CHANGED TO 2.0
  max_hub_radius_km: 200
  min_savings_percentage: 5.0
  min_savings_brl: 10.0
```

### Active Scrapers (3 + 1 in progress)
| Site | Type | Status |
|------|------|--------|
| ClickBus | Server-rendered (Chrome headless) | ✅ Working |
| Buser | Server-rendered (Chrome headless) | ✅ Working |
| FlixBus | Server-rendered (Chrome headless) | ✅ Working |
| QueroPassagem | Server-rendered (urllib) | 🟡 Basic implementation (needs Playwright upgrade) |

### Synthetic Fallback
- `backend/synthetic_generator.py` generates fake prices when real results < 5
- **User explicitly said: NO synthetic data — remove entirely**

---

## 2. Problems to Solve

1. **118 cities is too small** — need all 5,571 Brazilian municipalities
2. **Routing uses hardcoded hubs** — need dynamic hub discovery per route
3. **Deviation factor 1.35x too strict** — should be 2.0x (longer = cheaper is valid)
4. **No BBOX/filtering** — currently tests ALL 118 cities as hubs for every route
5. **Only 3-4 booking sites** — missing DeOnibus, Buson, BlaBlaCar
6. **Synthetic data lies to users** — fake prices instead of "no results found"
7. **Scraping is not stealth-optimized** — needs advanced anti-detection (The Hydra Scraper)

---

## 3. The Hydra Scraper — Advanced Anti-Detection Architecture

### 3.1. What is The Hydra Scraper?

One browser process, three jobs. Not three tools launching three browsers.

| Layer | Tool | Role | Anti-Detection Benefit |
|-------|------|------|----------------------|
| **Engine** | **Camoufox** | The only browser that starts | Firefox patched at engine level — hides webdriver/fingerprint without JS patches |
| **Driver** | **Scrapling** | Controls that same process via CDP | Clicks, scrolls, sessions, retries, Cloudflare. Does **not** launch Chromium |
| **Extraction** | **Crawl4AI** | Parses HTML already rendered | `JsonCssExtractionStrategy` on `raw://html` — no second browser, no LLM on the hot path |

**Hard rule:** if Scrapling calls `StealthyFetcher.fetch()` without `cdp_url`, it opens a second Chromium and the combo is fake.

### 3.2. Why This Stack?

- **Camoufox** solves "Playwright bruto" — Cloudflare flags stock Chromium in seconds
- **Scrapling** already exposes `cdp_url`, sessions, `hide_canvas`, `block_webrtc`, `solve_cloudflare`, `proxy` / `proxy_rotator`
- **Crawl4AI CSS schema** extracts price/company/time deterministically. LLM is banned on the request path (same reason as no synthetic prices)

### 3.3. Architecture Diagram

```
┌─────────────────────────────────────────────────────────────┐
│              ONE PROCESS  (not three browsers)              │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│  1. Camoufox starts (Firefox stealth)                       │
│     └── exposes CDP endpoint                                │
│             ↓                                               │
│  2. Scrapling attaches via cdp_url                          │
│     ├── persistent user_data_dir (cookies)                  │
│     ├── human jitter (move / scroll / delay)                │
│     ├── optional proxy from config (off by default)         │
│     └── returns fully rendered HTML                         │
│             ↓                                               │
│  3. Crawl4AI JsonCssExtractionStrategy                      │
│     ├── input: raw HTML (raw://) — does not navigate        │
│     ├── schema per site (price, company, times)             │
│     └── JSON — no LLM, no invented prices                   │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

### 3.4. Glue (how the three actually talk)

```python
# 1. Start Camoufox ONCE, keep it alive for the search
from camoufox.sync_api import Camoufox

camoufox = Camoufox(headless=True, geoip=True)
browser = camoufox.start()
cdp_url = browser.ws  # or the CDP URL Camoufox prints

# 2. Scrapling drives THAT browser — does not launch Chromium
from scrapling.fetchers import StealthyFetcher

html = StealthyFetcher.fetch(
    search_url,
    cdp_url=cdp_url,                    # attach, don't spawn
    user_data_dir=".browser_sessions/buson",
    hide_canvas=True,
    block_webrtc=True,
    solve_cloudflare=True,
    network_idle=True,
    locale="pt-BR",
    timezone_id="America/Sao_Paulo",
    proxy=settings.hydra.proxy_url or None,  # hook only
    page_action=simulate_human,
).html

# 3. Crawl4AI extracts from HTML — does not open a page
from crawl4ai import AsyncWebCrawler, CrawlerRunConfig
from crawl4ai.extraction_strategy import JsonCssExtractionStrategy

schema = {
    "name": "Trips",
    "baseSelector": ".trip-card",  # per-site, versioned in code
    "fields": [
        {"name": "price", "selector": ".price", "type": "text"},
        {"name": "company", "selector": ".company", "type": "text"},
        {"name": "departure", "selector": ".departure", "type": "text"},
        {"name": "arrival", "selector": ".arrival", "type": "text"},
    ],
}

result = await crawler.arun(
    url="raw://" + html,
    config=CrawlerRunConfig(
        extraction_strategy=JsonCssExtractionStrategy(schema),
    ),
)
trips = json.loads(result.extracted_content)
```

LLM is allowed **once, offline**, via Crawl4AI `generate_schema()` to draft selectors from a saved HTML dump. Production uses the frozen schema. If a selector breaks, the scraper returns empty — never a guessed price.

### 3.5. Proxy (gancho, not a dependency)

Fingerprint without a residential IP is not "blindado". We do not buy a provider in this phase.

- Scrapling already accepts `proxy` / `proxy_rotator`
- Config: `hydra.proxy_url` optional, default `null`
- Without proxy: Camoufox + session + delay still beats current Playwright-chromium
- With proxy later: set the URL, no redesign
- BlaBlaCar 403 likely stays 403 until a residential proxy exists — Hydra still ships without it

### 3.6. Integration with Existing Scrapers

```python
# src/scrapers/hydra/base.py
class HydraBaseScraper:
    """One Camoufox process + Scrapling CDP + CSS extraction."""

    SCHEMA: dict  # per scraper, frozen CSS schema

    def search(self, origin, dest, date):
        with CamoufoxProcess() as cdp_url:
            html = StealthyFetcher.fetch(
                self.build_url(origin, dest, date),
                cdp_url=cdp_url,
                page_action=self.interact,  # fill form / click search
                **HYDRA_STEALTH,
            ).html
        return extract_css(html, self.SCHEMA)  # Crawl4AI, no LLM
```

Phase 4a scrapers (QueroPassagem, DeOnibus) stay on current Scrapling/HTTP. They do not need Hydra.

### 3.7. Phase 4 split

#### Phase 4a: Quick Wins (server-rendered)
1. **QueroPassagem** — POST form, simple HTML
2. **DeOnibus** — form submit or browser click

#### Phase 4b: Hydra (SPA + anti-bot)
3. **Buson** — SPA, Camoufox + CDP + CSS schema
4. **BlaBlaCar** — 403; full Hydra; proxy hook ready, enabled only when configured

---

## 4. Multi-Source Expansion: New Scrapers

### Site Probing Results (2026-09-20)

#### ✅ QueroPassagem — Server-Rendered (EASY)
- **Search URL**: `POST https://www.queropassagem.com.br/onibus?search=true`
- **Form fields**: `origem`, `destino`, `data_ida` (YYYY-MM-DD)
- **Response**: Full HTML with trip results
- **HTML structure**:
  - Companies found as text after "Viação" or in `width="110"` img tags
  - Sample companies: Cometa, Catarinense, Expresso Guanabara, Reunidas Paulista, UTIL, 1001
  - Price format: `R$ X.XXX,XX` (Brazilian format)
  - HTML class for price: `price d-flex itens-center direction-row justify-space-between`
- **Slug convention**: `{city-lowercase-no-accents}-{state}`

#### ⚠️ DeOnibus — Server-Rendered (MEDIUM)
- **Homepage**: `https://www.deonibus.com.br/`
- **POST to `/` returns 405** — needs different approach
- **Form**: Uses `origem`, `destino`, `data de ida` fields
- **Next step**: Use StealthyFetcher to click search button in browser

#### ❌ Buson — SPA (HARD)
- Returns **500 error** on POST
- React SPA — needs headless browser with JavaScript rendering
- Form inputs: `origin`, `destination`

#### ❌ BlaBlaCar — SPA + Blocked (HARD)
- Returns **403 Forbidden** — anti-bot protection
- React SPA
- May need authenticated session or more sophisticated stealth

### Implementation Order
1. **QueroPassagem** — server-rendered, POST form works (Phase 4a)
2. **DeOnibus** — server-rendered, may need browser click (Phase 4a)
3. **Buson** — SPA, needs Camoufox + Crawl4AI (Phase 4b)
4. **BlaBlaCar** — hardest, needs full Hydra stack (Phase 4b)

---

## 5. Implementation Phases

### Phase 1: Expand City Database (FOUNDATION)

**Do not geocode 5,571 cities on Nominatim as the primary path.** Localidades has no lat/lon and no population. Nominatim is 1 req/s (~1h30) and collides on homonyms.

**Create `backend/scripts/fetch_cities.py` — three official sources, Nominatim as fallback only:**

1. **Names + UF:** IBGE Localidades  
   `https://servicodados.ibge.gov.br/api/v1/localidades/municipios`  
   Fields: `id`, `nome`, UF nested under `microrregiao.mesorregiao.UF.sigla` (not `muni["UF"]`).
2. **Coordinates:** IBGE Malhas v3 GeoJSON per município  
   `https://servicodados.ibge.gov.br/api/v3/malhas/municipios/{id}?formato=application/vnd.geo+json`  
   Derive centroid from the polygon (mean of rings). No OSM rate limit. Official geometry.
3. **Population:** SIDRA tabela 4714 (Censo 2022), join on `ibge_id`.  
   Store `population` on each city. Hub filter `population >= 60000` is impossible without this — Localidades does not include inhabitants.
4. Generate slugs for each scraper.
5. Nominatim **only** if malha centroid fails for that id. Cache hits in `data/nominatim_cache.json`.
6. Save to `data/cidades_brazil.json` with `population` added.

**Slug Conventions:**
```python
# ClickBus: {city-lower}-{state}
# e.g., "ribeirao-preto-sp", "sao-paulo-sp-todos"

# Buser: {city-lower}-{state}  
# e.g., "ribeirao-preto-sp", "sao-paulo-sp"

# FlixBus: {city-lower} (no state suffix)
# e.g., "ribeirao-preto", "sao-paulo"

# QueroPassagem: {city-lower}-{state}
# e.g., "sao-paulo-sp", "curitiba-pr"
```

**Population tier minimum: 60k inhabitants** (confirmed by user) — sourced from SIDRA, not guessed.

---

### Phase 2: Improve Routing Logic

**Update `src/core/distance.py`:**
```python
def filter_viable_hubs(
    origin: City, 
    destination: City, 
    all_cities: List[City],
    min_population: int = 60_000
) -> List[City]:
    """
    Filter hub candidates using:
    1. BBOX: only cities within 200km of the origin-destination line
    2. State adjacency: prefer cities in same/adjacent states
    3. Population: skip cities < 60k inhabitants
    """
    # Implementation...
```

**Update `config/default_settings.yaml`:**
```yaml
rules:
  max_route_deviation_factor: 2.0    # Increased from 1.35
  max_hub_radius_km: 200
  min_population_for_hub: 60000      # NEW: filter small cities
```

---

### Phase 3: Remove Synthetic Fallback

**Update `backend/main.py`:**
- Remove all calls to `generate_synthetic_segments_expanded()`
- Change message when no results: `"Nenhuma viagem encontrada para esta rota"`
- Update `get_enabled_scrapers()` to include new scrapers

**Delete `backend/synthetic_generator.py`**

---

### Phase 4: Add New Scrapers

#### Phase 4a: Quick Wins (Server-Rendered Sites)

**New files to create:**
```
src/scrapers/
├── queropassagem.py    # POST form scraper (basic)
└── deonibus.py         # Browser-based scraper (basic)
```

**Update `src/scrapers/__init__.py`:**
```python
from src.scrapers.clickbus import ClickBusScraper
from src.scrapers.buser import BuserScraper
from src.scrapers.flixbus import FlixBusScraper
from src.scrapers.queropassagem import QueroPassagemScraper
from src.scrapers.deonibus import DeOnibusScraper
```

#### Phase 4b: Hydra Integration (SPA + Anti-Bot Sites)

**Create Hydra architecture:**
```
src/scrapers/
├── hydra/
│   ├── __init__.py
│   ├── camoufox_engine.py      # Stealth browser initialization
│   ├── scrapling_driver.py     # Driver with human simulation
│   └── crawl4ai_extractor.py   # Semantic extraction engine
├── buson.py                    # SPA scraper (Hydra-powered)
└── blablacar.py                # Anti-bot scraper (Hydra-powered)
```

**Update `src/scrapers/__init__.py`:**
```python
from src.scrapers.clickbus import ClickBusScraper
from src.scrapers.buser import BuserScraper
from src.scrapers.flixbus import FlixBusScraper
from src.scrapers.queropassagem import QueroPassagemScraper
from src.scrapers.deonibus import DeOnibusScraper
from src.scrapers.buson import BusonScraper               # Phase 4b
from src.scrapers.blablacar import BlaBlaCarScraper       # Phase 4b
from src.scrapers.hydra import HydraBaseScraper           # Phase 4b
```

**Update `config/default_settings.yaml`:**
```yaml
sources:
  clickbus:
    enabled: true
    priority: 1
  buser:
    enabled: true
    priority: 2
  flixbus:
    enabled: true
    priority: 3
  queropassagem:
    enabled: true
    priority: 4
  deonibus:
    enabled: true
    priority: 5
  buson:          # Phase 4b
    enabled: true
    priority: 6
  blablacar:      # Phase 4b (optional)
    enabled: false
    priority: 7

# NEW: Hydra Scraper Configuration
hydra:
  enabled: true
  engine: "camoufox"           # only browser process; Scrapling attaches via cdp_url
  extraction: "css_schema"     # Crawl4AI JsonCssExtractionStrategy — never LLM on hot path
  stealth_mode: true
  human_simulation: true
  retry_count: 3
  retry_delay_seconds: 2.0
  session_persistence: true
  session_dir: "./.browser_sessions"
  proxy_url: null              # optional residential proxy; hook only, off by default
```

---

### Phase 5: Update Tests

- Update `tests/test_distance.py` for new filtering logic
- Update `tests/test_graph.py` for 2.0x deviation factor
- Add tests for new scrapers (mock HTTP responses)
- Update E2E tests to expect "no results" message instead of synthetic data

---

## 6. Files to Modify

### Phase 1: City Database
| File | Action | Description |
|------|--------|-------------|
| `data/cidades_brazil.json` | **Replace** | 5,571 cities: coords from malhas centroid, `population` from SIDRA, slugs |
| `backend/scripts/fetch_cities.py` | **CREATE** | Localidades + Malhas v3 + SIDRA 4714; Nominatim only as fallback |

### Phase 2: Routing Logic
| File | Action | Description |
|------|--------|-------------|
| `src/core/distance.py` | **Update** | Add BBOX + perpendicular distance + population filtering |
| `config/default_settings.yaml` | **Update** | Add deviation factor 2.0, min_population_for_hub |

### Phase 3: Remove Synthetic Fallback
| File | Action | Description |
|------|--------|-------------|
| `backend/main.py` | **Update** | Remove synthetic calls, add new scrapers |
| `backend/synthetic_generator.py` | **DELETE** | No more fake data |

### Phase 4a: Quick Win Scrapers
| File | Action | Description |
|------|--------|-------------|
| `src/scrapers/queropassagem.py` | **UPDATE** | Upgrade to StealthyFetcher |
| `src/scrapers/deonibus.py` | **CREATE** | Browser-based scraper |
| `src/scrapers/__init__.py` | **Update** | Export new scrapers |

### Phase 4b: Hydra Architecture
| File | Action | Description |
|------|--------|-------------|
| `src/scrapers/hydra/__init__.py` | **CREATE** | Hydra package init |
| `src/scrapers/hydra/camoufox_engine.py` | **CREATE** | Camoufox stealth browser |
| `src/scrapers/hydra/scrapling_driver.py` | **CREATE** | Human-like driver with retries |
| `src/scrapers/hydra/crawl4ai_extractor.py` | **CREATE** | CSS schema extraction (`raw://` HTML, no LLM, no second browser) |
| `src/scrapers/hydra/base.py` | **CREATE** | Base hybrid scraper class |
| `src/scrapers/buson.py` | **CREATE** | SPA scraper (Hydra-powered) |
| `src/scrapers/blablacar.py` | **CREATE** | Anti-bot scraper (Hydra-powered) |
| `src/scrapers/__init__.py` | **Update** | Export Hydra scrapers |
| `config/default_settings.yaml` | **Update** | Add hydra config section |

---

## 7. Expected Results

| Before | After |
|--------|-------|
| 118 hardcoded cities | 5,571 Brazilian municipalities |
| 3 booking sites | 7 booking sites (4 new) |
| 1.35x max deviation | 2.0x max deviation |
| Synthetic fallback for empty results | Honest "no trips found" message |
| All 118 cities tested as hubs | BBOX-filtered ~200-800 hubs per route |
| ~30-60 routes per search | ~50-150 routes per search (more sources) |

---

## 8. Risks & Mitigations

| Risk | Mitigation |
|------|-------------|
| Nominatim 1 req/sec / homonyms | Primary path is Malhas centroid; Nominatim only if a município has no geometry |
| Localidades has no population | Join SIDRA tabela 4714 (Censo 2022) on `ibge_id` |
| IBGE API downtime | Cached JSON + retry with exponential backoff |
| Large JSON file (~5MB) | Compress or split by state if needed |
| Slug mismatch with real sites | Most cities will have no scraper results → honest "no trips found" |
| BBOX misses valid hubs | 200km margin + adjacent states covers most cases |
| Three browsers spawned as "Hydra" | Hard rule: Scrapling must use `cdp_url` of the Camoufox process |
| LLM invents a ticket price | Production extraction is CSS schema only; LLM offline for `generate_schema()` |
| Buson/BlaBlaCar blocking | Hydra (Camoufox + CDP + CSS). BlaBlaCar 403 may still need residential proxy |
| No proxy provider yet | `hydra.proxy_url` hook, default null — do not block Phase 4b on buying IPs |
| DeOnibus POST 405 | Browser click instead of raw POST |
| Camoufox install complexity | Setup note in README; fallback: Scrapling stealth Chromium (weaker, still one process) |

---

## 9. User Decisions (Confirmed)

1. ✅ **Population minimum**: 60k inhabitants for hub candidates
2. ✅ **Deviation factor**: 2.0x (user rationale: "600km → 1200km is acceptable if cheaper")
3. ✅ **No synthetic data**: User explicitly said "nao pode ter esse fallback mentiroso inventando preço"
4. ✅ **BBOX filtering**: Confirmed — only test hubs in corridor, not entire country
5. ✅ **Expand to 5,571 cities**: All Brazilian municipalities
6. ✅ **Add 4 new scrapers**: QueroPassagem, DeOnibus, Buson, BlaBlaCar
7. ✅ **The Hydra Scraper**: One Camoufox process + Scrapling via `cdp_url` + Crawl4AI CSS schema (no LLM on hot path, proxy hook optional)

---

## 10. Implementation Order

**Start with Phase 1** (city database) because everything else depends on it.

Then proceed in order:
1. Phase 1: City database expansion
2. Phase 2: Routing improvements (BBOX + deviation factor)
3. Phase 3: Remove synthetic fallback
4. Phase 4a: Add basic scrapers (QueroPassagem, DeOnibus)
5. Phase 4b: Implement Hydra architecture + SPA scrapers (Buson, BlaBlaCar)
6. Phase 5: Update tests

---

## 11. Questions for Review

1. **BBOX margin**: 200km perpendicular margin — acceptable?
2. **Slug convention**: Is `{city}-{state}` good enough for all scrapers?
3. **BlaBlaCar priority**: Should we implement now or defer if too hard?
4. **Parallel scraping**: Should new scrapers run in parallel with existing ones?
5. **Camoufox setup**: Install Camoufox now for 4b, or ship 4a on current Scrapling and add Camoufox when Buson/BlaBlaCar start?
6. **Crawl4AI LLM**: Closed — CSS schema in production. LLM only offline to draft schemas.
