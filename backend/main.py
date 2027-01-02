import sys
from pathlib import Path
# Adiciona a raiz do projeto ao PYTHONPATH
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

# Configurar logging para stdout
import logging
logging.basicConfig(level=logging.INFO, format='%(levelname)s:%(name)s:%(message)s')
logging.getLogger().setLevel(logging.INFO)

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import src.cache.sqlite_cache as cache_module
from src.config import settings
from src.core.distance import CityRepository

from backend.security import CORS_ALLOWED_ORIGINS, SecurityMiddleware

logger = logging.getLogger(__name__)

app = FastAPI(title="FindBus API - Enhanced")

# CORS: default = origens locais (front em dev roda em :3000; API em :8000).
# allow_credentials=True é inválido por spec em combinação com "*", por isso a
# lista é explícita e restrita; methods/headers limitados ao que o front usa.
# As origens vêm do backend/security.py (CORS_ALLOWED_ORIGINS — fonte única;
# T30: resolvida da env FINDBUS_CORS_ORIGINS quando setada, senão default
# local): o SecurityMiddleware (mais externo) ecoa a MESMA lista nos rejeitos
# 401/429 (SEC-1), que pulam este CORSMiddleware interno.
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(CORS_ALLOWED_ORIGINS),
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["content-type", "authorization", "x-api-key"],
)

# DE-2: camada externa de segurança (rate limit por IP + auth X-API-Key opcional
# + security headers). Envios lidos POR PEDIDO (FINDBUS_RATE_LIMIT/FINDBUS_API_KEY);
# sem a chave, o auth fica desligado e nada muda em relação ao comportamento antigo.
app.add_middleware(SecurityMiddleware)

city_repo = CityRepository()

# ======================================================================
# Item 20 — split do monolito (antes ~1.900 linhas neste arquivo):
# o pipeline de busca vive em backend/pipeline.py e as rotas FastAPI em
# backend/endpoints.py. main.py segue fino: app + middlewares/security +
# city_repo + os re-exports abaixo.
#
# Os re-exports são CARGA (load-bearing): tests/, a CLI (src/main.py,
# src/cli_watch.py) e os scripts importam de backend.main, e a suíte
# patcheia atributos AQUI (main.safe_search, main._execute_search,
# main._pick_hubs, main.get_enabled_scrapers, main._CACHE_TTL_SECONDS,
# main._CACHE_MAX_ENTRIES, main.ROUND_TRIP_COMBO_DEADLINE_S,
# main.CALENDAR_FANOUT_DEADLINE_S, main._AUDIT_EVENTS_PATH,
# main._last_success_per_source, ...). pipeline/endpoints resolvem esses
# nomes através deste módulo em tempo de CHAMADA — patchear main segue
# mudando o comportamento de produção (zero mudança de comportamento).
# ======================================================================
from backend.pipeline import (
    BROWSER_SOURCES,
    HUB_SEARCH_DEADLINE_S,
    PRICE_CONFLICT_THRESHOLD,
    PROVIDER_CLASSES,
    PROVIDER_NAMES,
    ROUND_TRIP_COMBO_DEADLINE_S,
    ROUND_TRIP_WINDOW_DAYS,
    SEARCH_LOG_MAXLEN,
    SearchRequest,
    WatchRequest,
    WATCHES_MAX,
    CALENDAR_FANOUT_DEADLINE_S,
    _AUDIT_EVENTS_PATH,
    _AUDIT_RATE_WINDOW,
    _BROWSER_SEMAPHORE,
    _CACHE_MAX_ENTRIES,
    _CACHE_TTL_SECONDS,
    _ROUTE_CONTRACT_KEYS,
    _SEARCH_LOG,
    _api_sources_summary,
    _audit_metrics_per_source,
    _build_search_response,
    _cache_key,
    _dedupe_routes,
    _direct_booking_url,
    _execute_search,
    _fanout_day_searches,
    _fanout_deadline_s,
    _finalize_routes,
    _format_direct_trips,
    _get_cached,
    _home_url_for,
    _hub_legs_in_cache,
    _last_success_per_source,
    _mark_best_price,
    _mark_price_conflict,
    _min_route_price,
    _pick_hubs,
    _price_history_city_key,
    _results_cache,
    _resolve_cities_or_404,
    _route_contract_shape,
    _route_providers,
    _search_return_leg,
    _set_cache,
    _sort_routes,
    _sse_frame,
    _sse_start_payload,
    _success_rate_per_source,
    build_real_booking_url,
    filter_valid_trips,
    get_enabled_scrapers,
    record_search,
    safe_search,
    search_log,
)
from backend.endpoints import (
    audit_events,
    delete_watch_endpoint,
    health,
    list_watches_endpoint,
    price_history,
    prices_calendar,
    prices_round_trip,
    recent_searches,
    search_cities,
    search_stream,
    search_trips,
    sources,
    upsert_watch_endpoint,
)

__all__ = [
    "app", "city_repo", "settings", "cache_module", "logger",
    # pipeline
    "BROWSER_SOURCES", "HUB_SEARCH_DEADLINE_S", "PRICE_CONFLICT_THRESHOLD",
    "PROVIDER_CLASSES", "PROVIDER_NAMES", "ROUND_TRIP_COMBO_DEADLINE_S",
    "ROUND_TRIP_WINDOW_DAYS", "SEARCH_LOG_MAXLEN", "SearchRequest", "WatchRequest", "WATCHES_MAX",
    "CALENDAR_FANOUT_DEADLINE_S", "_AUDIT_EVENTS_PATH", "_AUDIT_RATE_WINDOW",
    "_BROWSER_SEMAPHORE", "_CACHE_MAX_ENTRIES", "_CACHE_TTL_SECONDS",
    "_ROUTE_CONTRACT_KEYS", "_SEARCH_LOG", "_api_sources_summary", "_audit_metrics_per_source",
    "_build_search_response", "_cache_key", "_dedupe_routes", "_direct_booking_url",
    "_execute_search", "_fanout_day_searches", "_fanout_deadline_s",
    "_finalize_routes", "_format_direct_trips", "_get_cached", "_home_url_for",
    "_hub_legs_in_cache", "_last_success_per_source", "_mark_best_price",
    "_mark_price_conflict", "_min_route_price", "_pick_hubs",
    "_price_history_city_key", "_results_cache", "_resolve_cities_or_404",
    "_route_contract_shape", "_route_providers", "_search_return_leg",
    "_set_cache", "_sort_routes", "_sse_frame", "_sse_start_payload",
    "_success_rate_per_source", "build_real_booking_url", "filter_valid_trips",
    "get_enabled_scrapers", "record_search", "safe_search", "search_log",
    # endpoints
    "audit_events", "delete_watch_endpoint", "health", "list_watches_endpoint",
    "price_history", "prices_calendar", "prices_round_trip", "recent_searches",
    "search_cities", "search_stream",
    "search_trips", "sources", "upsert_watch_endpoint",
]


if __name__ == "__main__":
    # Servidor de desenvolvimento local — run_server.bat/sh chamam
    # `python backend/main.py` (que antes definia a app e saía sem servir).
    # Host/porta fixos do dev: o front espera a API em 127.0.0.1:8000 (ver CORS acima).
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
