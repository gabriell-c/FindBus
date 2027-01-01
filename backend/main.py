import sys
from pathlib import Path
# Adiciona a raiz do projeto ao PYTHONPATH
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

# Configurar logging para stdout
import logging
logging.basicConfig(level=logging.INFO, format='%(levelname)s:%(name)s:%(message)s')
logging.getLogger().setLevel(logging.INFO)

import asyncio
import contextlib
import json
import sqlite3
from datetime import date, datetime, UTC
from time import time as _time
from typing import Any, Awaitable, Callable

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend.security import CORS_ALLOWED_ORIGINS, SecurityMiddleware
import src.cache.sqlite_cache as cache_module
from src.config import settings
from src.core.distance import CityRepository, filter_viable_hubs
from src.core.graph import build_combined_routes
from src.core.models import City, RouteOption, TripSegment
from src.scrapers import (
    BlaBlaCarScraper,
    BuserScraper,
    BusonScraper,
    ClickBusScraper,
    DeOnibusScraper,
    FlixBusScraper,
    QueroPassagemScraper,
)

logger = logging.getLogger(__name__)

app = FastAPI(title="FindBus API - Enhanced")

# Semaphore to limit concurrent browser instances (critical on Windows with multiple Playwright/Camoufox)
_BROWSER_SEMAPHORE = asyncio.Semaphore(2)  # Max 2 concurrent browser operations

# CORS: apenas as origens locais (front em dev roda em :3000; API em :8000).
# allow_credentials=True é inválido por spec em combinação com "*", por isso a
# lista é explícita e restrita; methods/headers limitados ao que o front usa.
# As origens vêm do backend/security.py (CORS_ALLOWED_ORIGINS — fonte única):
# o SecurityMiddleware (mais externo) ecoa a MESMA lista nos rejeitos 401/429
# (SEC-1), que pulam este CORSMiddleware interno.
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

# Cache em memória: chave = (origin_slug, dest_slug, date, providers) -> {"routes": [...], "total": int, "cached_at": timestamp}
# Serve para evitar re-scrapar quando o usuário apenas muda sort/page/filter.
_results_cache: dict[str, dict[str, Any]] = {}
_CACHE_TTL_SECONDS = 300  # 5 minutos (checado na leitura)
_CACHE_MAX_ENTRIES = 256  # bound: acima disso, evict FIFO (ordem de inserção)

# Catálogo único de providers (Q7/BUG-6): nomes aceitos em /api/search e
# instanciadores de cada scraper. Validação de entrada e get_enabled_scrapers
# partem do MESMO dicionário — renomear/alterar provider só aqui.
PROVIDER_CLASSES: dict[str, type] = {
    "clickbus": ClickBusScraper,
    "buser": BuserScraper,
    "flixbus": FlixBusScraper,
    "queropassagem": QueroPassagemScraper,  # desativada no yaml (CR-1: parser sempre vazio)
    "deonibus": DeOnibusScraper,
    "buson": BusonScraper,
    "blablacar": BlaBlaCarScraper,
}
PROVIDER_NAMES: tuple[str, ...] = tuple(PROVIDER_CLASSES)

# Fontes que abrem browser (Playwright/Camoufox) — Q6/PF-1: só estas passam
# pelo _BROWSER_SEMAPHORE. As fontes puras BFF/HTTP (ex.: queropassagem) ganham
# paralelismo total no cache-miss e não empilham na fila dos browsers.
BROWSER_SOURCES: frozenset[str] = frozenset(
    {"clickbus", "buser", "flixbus", "deonibus", "buson", "blablacar"}
)


def _cache_key(origin_name: str, dest_name: str, travel_date: str, providers_filter=None) -> str:
    """Gera chave canônica para cache, incluindo filtro de providers."""
    def slugify(name: str) -> str:
        return name.lower().strip().replace(" ", "-")
    providers_str = "|".join(sorted(providers_filter)) if providers_filter else "all"
    return f"{slugify(origin_name)}|{slugify(dest_name)}|{travel_date}|{providers_str}"


def _get_cached(key: str) -> dict[str, Any] | None:
    """Retorna resultado em cache se ainda válido (TTL); remove entrada expirada."""
    entry = _results_cache.get(key)
    if not entry:
        return None
    if _time() - entry["cached_at"] > _CACHE_TTL_SECONDS:
        _results_cache.pop(key, None)
        return None
    return entry


def _set_cache(key: str, data: dict[str, Any]) -> None:
    """Armazena resultado no cache, evictando os mais antigos se passar do bound.

    Evicção FIFO: a ordem do dict é a de inserção, então o primeiro inserido
    sai primeiro; atualizar uma chave existente não mexe na fila.
    """
    _results_cache[key] = {**data, "cached_at": _time()}
    # dict de inserção ordenada: o primeiro inserido é o mais velho (FIFO).
    # (dict.popitem() é LIFO — por isso se busca a chave mais antiga explicitamente.)
    while len(_results_cache) > _CACHE_MAX_ENTRIES:
        oldest_key = next(iter(_results_cache))
        del _results_cache[oldest_key]


class SearchRequest(BaseModel):
    origin: str
    destination: str
    date: str
    return_date: str | None = None
    providers: list[str] | None = None  # Filtro opcional de provedores


async def safe_search(scraper, origin_city, dest_city, travel_date,
                      timeout: float | None = None, retries: int | None = None) -> list[TripSegment]:
    """Runs scraper with timeout + retries.
    Retries avoid transient network hiccups and give Playwright a chance to load slow sites.
    Uses a semaphore to limit concurrent browser instances (critical on Windows).

    ``timeout``/``retries`` (quando None) vêm de ``settings.scraping``
    (``timeout_seconds``/``retry_count``) — BE-2: editar o yaml muda de
    verdade a latência de /api/search (antes eram 45/2 hardcoded e o yaml
    enganava).

    Usa o método público ``search`` (com cache) em vez do ``_search`` cru:
    trechos já raspados ficam em data/scraper_cache.db (TTL em
    ``settings.scraping.cache_ttl_hours``) e a busca NÃO toca a rede quando
    há entrada válida — é assim que o e2e offline do CI (seed do cache)
    funciona. Cache vazio/expirado segue o caminho original (scrape).
    """
    import inspect
    if timeout is None:
        timeout = float(settings.scraping.timeout_seconds)
    if retries is None:
        retries = int(settings.scraping.retry_count)
    logger.debug("safe_search: starting %s for %s -> %s", scraper.source_name, origin_city.name, dest_city.name)
    # date_obj é constante dentro do loop — definido antes para o lambda da
    # branch sync não capturar variável de loop (B023)
    date_obj = travel_date if isinstance(travel_date, datetime) else datetime.combine(travel_date, datetime.min.time())
    # Q6/PF-1: só fontes de browser (Playwright/Camoufox) disputam o
    # _BROWSER_SEMAPHORE — fontes puras BFF/HTTP rodam em paralelo total,
    # sem empilhar na fila dos browsers.
    semaphore = _BROWSER_SEMAPHORE if scraper.source_name in BROWSER_SOURCES else contextlib.nullcontext()
    for attempt in range(1, retries + 2):  # 1 initial + retries retries
        try:
            # ``search`` é sempre um coroutine (herdado de BaseScraper); a
            # branch sync abaixo é legado para um scraper síncrono hipotético.
            coro = scraper.search(origin_city, dest_city, date_obj)
            if inspect.iscoroutine(coro):
                async with semaphore:
                    logger.debug("safe_search: %s acquired semaphore, running...", scraper.source_name)
                    result = await asyncio.wait_for(coro, timeout=timeout)
                    logger.debug("safe_search: %s returned %d trips", scraper.source_name, len(result))
                    return result
            async with semaphore:
                logger.debug("safe_search: %s acquired semaphore (sync), running...", scraper.source_name)
                result = await asyncio.wait_for(
                    asyncio.to_thread(lambda: scraper.search(origin_city, dest_city, date_obj)),
                    timeout=timeout,
                )
                logger.debug("safe_search: %s returned %d trips (sync)", scraper.source_name, len(result))
                return result
        except TimeoutError:
            if attempt <= retries:
                logger.warning("safe_search: retry %d/%d — %s timed out for %s -> %s", attempt, retries, scraper.source_name, origin_city.name, dest_city.name)
                continue
            logger.error("safe_search: %s exhausted retries (timeout) for %s -> %s", scraper.source_name, origin_city.name, dest_city.name)
            return []
        except Exception as e:
            err_msg = str(e)
            if "429" in err_msg or "anti-bot" in err_msg.lower():
                logger.warning("safe_search: %s blocked (anti-bot/429) for %s -> %s", scraper.source_name, origin_city.name, dest_city.name)
                return []
            if attempt <= retries:
                logger.warning("safe_search: retry %d/%d — %s error for %s -> %s: %.200s", attempt, retries, scraper.source_name, origin_city.name, dest_city.name, err_msg)
                continue
            logger.error("safe_search: %s failed for %s -> %s: %s: %.200s", scraper.source_name, origin_city.name, dest_city.name, type(e).__name__, err_msg)
            return []
    return []


def filter_valid_trips(trips: list[TripSegment], min_price: float = 10.0) -> list[TripSegment]:
    """Filter out trips with fake/zero prices."""
    valid = [t for t in trips if t.price_brl >= min_price]
    if len(valid) < len(trips):
        logger.info("filter_valid_trips: removed %d invalid trips (price < %.2f)", len(trips) - len(valid), min_price)
    return valid


import unicodedata
from urllib.parse import quote


def slugify(text: str) -> str:
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('utf-8')
    return text.lower().replace(' ', '-').replace('/', '-').replace("'", '')


def _slug_ascii(text: str) -> str:
    """Slug só do nome (sem UF) — usado pelo FlixBus (ex.: 'campo-grande')."""
    return slugify(text)


def _slug_with_state(city: City) -> str:
    """Slug com UF (ex.: 'campo-grande-ms') — padrão usado por ClickBus/Buser/DeOnibus."""
    return f"{_slug_ascii(city.name)}-{(city.state or '').lower()}"


def build_real_booking_url(origin: City, destination: City, date_str: str, source: str = "clickbus") -> str:
    """URL de reserva do trecho, NO MESMO padrão que o scraper navega de fato.

    Cada operadora tem slugs e query string próprios — usar um padrão único
    (antigo bug) gerava links que redirecionavam para a home ou dava 404.
    Aqui a fonte de verdade são os slugs autorizados em ``City`` (ou o slug do
    provedor quando disponível) e os parâmetros que cada site aceita.
    """
    src = (source or "").lower()

    if "buser" in src:
        o = origin.slug_buser or _slug_with_state(origin)
        d = destination.slug_buser or _slug_with_state(destination)
        return f"https://www.buser.com.br/onibus/{o}/{d}?data={date_str}"

    if "deonibus" in src:
        o = origin.slug_deonibus or _slug_with_state(origin)
        d = destination.slug_deonibus or _slug_with_state(destination)
        return f"https://deonibus.com/passagens-de-onibus/{o}-todos-para-{d}-todos"

    if "flixbus" in src:
        o = origin.slug_flixbus or _slug_ascii(origin.name)
        d = destination.slug_flixbus or _slug_ascii(destination.name)
        try:
            ride = date.fromisoformat(date_str).strftime("%d.%m.%Y")
        except (ValueError, TypeError):
            ride = date_str
        return f"https://shop.flixbus.com.br/search?departureCity={o}&arrivalCity={d}&rideDate={ride}"

    if "blablacar" in src:
        return (f"https://www.blablacar.com.br/search?fn={quote(origin.name)}"
                f"&tn={quote(destination.name)}&db={date_str}&seats=1"
                f"&search_origin=BUS_HOME&transport_type=BUS")

    if "queropassagem" in src:
        # sem deep-link GET estável — leva à busca do site
        return "https://www.queropassagem.com.br/onibus"

    if "buson" in src:
        return "https://www.buson.com.br/"

    # ClickBus (default): slugs com UF + ?departureDate (é o que o scraper valida)
    o = origin.slug_clickbus or _slug_with_state(origin)
    d = destination.slug_clickbus or _slug_with_state(destination)
    return f"https://www.clickbus.com.br/onibus/{o}/{d}?departureDate={date_str}"


def get_enabled_scrapers(providers_filter=None) -> list[tuple[str, object]]:
    """Scrapers habilitados na config (src/config.yaml), opcionalmente filtrados por nome.

    Q7/BUG-6: o filtro é normalizado (lower/strip) aqui e no endpoint, então
    "ClickBus" e "clickbus" produzem exatamente o mesmo conjunto.
    """
    if providers_filter:
        providers_filter = {p.strip().lower() for p in providers_filter}
    else:
        providers_filter = None
    enabled = []
    for name, scraper_cls in PROVIDER_CLASSES.items():
        src_cfg = getattr(getattr(settings, "sources", None), name, None)
        if src_cfg and src_cfg.enabled:
            # Se providers_filter estiver definido, só inclui os solicitados
            if providers_filter is None or name in providers_filter:
                enabled.append((name, scraper_cls()))
    return enabled


def _sort_routes(routes: list[dict[str, Any]], sort: str) -> None:
    """Ordena rotas in place pelo critério.

    Critério desconhecido (inclusive o vazio) cai para o default: preço ascendente.
    Usado nos DOIS caminhos de cache (HIT e MISS) — P07.
    """
    if sort == "price_desc":
        routes.sort(key=lambda r: r["price_brl"], reverse=True)
    elif sort == "duration":
        routes.sort(key=lambda r: r["duration_minutes"])
    elif sort == "departure":
        routes.sort(key=lambda r: r["departure"])
    elif sort == "departure_desc":
        routes.sort(key=lambda r: r["departure"], reverse=True)
    elif sort == "savings":
        routes.sort(key=lambda r: (r.get("savings_brl") or 0), reverse=True)
    else:
        routes.sort(key=lambda r: r["price_brl"])  # "price" (default) e critérios desconhecidos


def _route_providers(route: dict[str, Any]) -> list[str]:
    """Providers envolvidos em uma rota: ``source`` direto ou "a / b" (escalas)."""
    source = (route.get("source") or "").lower()
    return [p for p in (part.strip() for part in source.split("/")) if p]


# BE-4: chaves contratuais de uma rota na resposta de /api/search (shape
# idêntica nos caminhos HIT e MISS). O raw do cache carrega extras internos
# (origin_city/destination_city/bus_type); no HIT eles são projetados para FORA
# (e a rota é copiada, pois _dedupe/_mark_best_price mutam in place —
# poluir o 'raw' do cache é o que se evita).
_ROUTE_CONTRACT_KEYS: frozenset[str] = frozenset({
    "type", "is_direct", "is_hub", "origin", "destination",
    "departure", "arrival", "duration_minutes", "price_brl",
    "bus_company", "source", "booking_url",
    "legs", "connection", "savings_brl", "savings_pct",
    "direct_reference_price",
})


def _route_contract_shape(route: dict[str, Any]) -> dict[str, Any]:
    """Projeta o shape contratual (BE-4): só chaves de _ROUTE_CONTRACT_KEYS,
    em cópia — nunca devolve o dict do raw do cache."""
    return {k: v for k, v in route.items() if k in _ROUTE_CONTRACT_KEYS}


def _dedupe_routes(routes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Funde rotas com a mesma (empresa+partida+chegada+preço) de providers diferentes — P35.

    Mantém a mais barata por chave (preço igual → a primeira) e adiciona
    ``also_providers``: lista dos providers que ofereceram a rota no grupo
    (lista vazia quando a rota é única).
    """
    winners: dict[tuple, dict[str, Any]] = {}
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for route in routes:
        key = (
            (route.get("bus_company") or "").lower(),
            route["departure"],
            route["arrival"],
            route["price_brl"],
        )
        existing = winners.get(key)
        if existing is None:
            winners[key] = route
            groups[key] = [route]
        else:
            if route["price_brl"] < existing["price_brl"]:
                winners[key] = route
            groups[key].append(route)

    deduped: list[dict[str, Any]] = []
    for key, winner in winners.items():
        providers: list[str] = []
        seen: set[str] = set()
        for route in groups[key]:
            for provider in _route_providers(route):
                if provider not in seen:
                    seen.add(provider)
                    providers.append(provider)
        winner["also_providers"] = providers if len(providers) > 1 else []
        deduped.append(winner)
    return deduped


def _mark_best_price(routes: list[dict[str, Any]]) -> None:
    """Marca as rotas mais baratas (mínimo global, independente do sort)."""
    if not routes:
        return
    cheapest = min(r["price_brl"] for r in routes)
    for r in routes:
        r["is_best_price"] = r["price_brl"] == cheapest


def _finalize_routes(
    routes: list[dict[str, Any]],
    filter_company: str | None,
    sort: str,
) -> list[dict[str, Any]]:
    """Pipeline final de uma perna (usado nos caminhos HIT e MISS do cache):
    filtro de empresa → dedupe P35 → sort (P07) → best price."""
    if filter_company:
        fc_lower = filter_company.strip().lower()
        routes = [
            r for r in routes
            if fc_lower in (r.get("bus_company") or "").lower() or fc_lower in (r.get("source") or "").lower()
        ]
    deduped = _dedupe_routes(routes)
    _sort_routes(deduped, sort)
    _mark_best_price(deduped)
    return deduped


def _hub_legs_in_cache(hub: City, origin: City, dest: City, travel_date: date, keyer,
                       sources: list[str] | None = None) -> bool:
    """PF-2/Q5: as pernas O->H e H->D do hub têm entradas válidas no cache
    SQLite (qualquer fonte)? Perna quente = safe_search vira cache hit —
    sem rede e sem slot de pacer.

    BE-5: quando o filtro de providers está ativo, ``sources`` restringe a
    checagem às fontes efetivamente habilitadas — perna fresca em fonte FORA
    do filtro não conta como quente (o re-run sairia de novo para a rede).
    """
    leg1 = keyer._cache_key(origin, hub, travel_date)
    leg2 = keyer._cache_key(hub, dest, travel_date)
    return (
        cache_module.cache.has_fresh_entries(*leg1, sources=sources)
        and cache_module.cache.has_fresh_entries(*leg2, sources=sources)
    )


def _pick_hubs(hubs: list[City], origin: City, dest: City, travel_date: date, keyer,
               sources: list[str] | None = None) -> list[City]:
    """PF-2/Q5: limita o fan-out de hubs quando as pernas estão frias no cache.

    Com cache frio, cada hub custa 2 x N safe_searchs; com 4 hubs a 8ª busca
    da mesma fonte dispara a pausa de café do pacer (2-5 min) dentro do teto
    de 60s da fase de hubs e TODAS as rotas combinadas são descartadas
    ("using direct routes only"). Regra: se NENHUM hub tiver as duas pernas
    quentes, usa só os 2 hubs mais próximos (ordenados por score em
    ``filter_viable_hubs``); senão, mantém até 4.
    """
    if len(hubs) <= 2 or keyer is None:
        logger.info("[Search] hub fan-out: %d hub(s) — sem limitação", len(hubs))
        return hubs
    warm = [h for h in hubs if _hub_legs_in_cache(h, origin, dest, travel_date, keyer, sources)]
    limit = len(hubs) if warm else 2
    if warm:
        logger.info("[Search] hub fan-out: %d hub(s) com pernas no cache -> mantendo %d hub(s)", len(warm), len(hubs))
    else:
        logger.info("[Search] hub fan-out: nenhum hub com pernas no cache -> limitando a %d hub(s)", limit)
    return hubs[:limit]


def _direct_booking_url(trip: TripSegment, date_str: str) -> str:
    """URL de reserva de um trecho direto (reconstrói quando o scraper devolve
    URL local/intermediária) — mesma regra nos eventos partial do streaming
    e na resposta final."""
    b_url = trip.booking_url
    if (
        not b_url
        or b_url.startswith("http://127.0.0.1")
        or b_url.startswith("http://localhost")
        or "/busca?" in b_url
        or "/autocarro/" in b_url
    ):
        b_url = build_real_booking_url(
            trip.origin_city, trip.destination_city,
            date_str, trip.source or trip.bus_company
        )
    return b_url


def _format_direct_trips(trips: list[TripSegment], date_str: str) -> list[dict[str, Any]]:
    """Formato contratual das rotas diretas (idêntico ao shape do /api/search).

    ST-1: extraído do passo 4 do _execute_search para que os eventos
    ``partial`` do streaming reaproveitem o MESMO formatter — sem duplicar
    a lógica de formatação.
    """
    formatted: list[dict[str, Any]] = []
    for trip in trips:
        formatted.append({
            "type": "direct",
            "is_direct": True,
            "is_hub": False,
            "origin": trip.origin_city.name,
            "destination": trip.destination_city.name,
            "departure": trip.departure.isoformat(),
            "arrival": trip.arrival.isoformat(),
            "duration_minutes": trip.duration_minutes,
            "price_brl": trip.price_brl,
            "bus_company": trip.bus_company,
            "source": trip.source,
            "booking_url": _direct_booking_url(trip, date_str),
        })
    return formatted


async def _execute_search(
    origin_city: City,
    dest_city: City,
    date_str: str,
    travel_date: date,
    sort: str,
    providers_filter: list[str] | None,
    filter_company: str | None,
    on_direct_source_done: Callable[[str, list[dict[str, Any]]], Awaitable[None]] | None = None,
) -> list[dict[str, Any]]:
    """Busca de UMA perna (ida ou volta): cache válido ou scrape + formatação.

    Devolve a lista COMPLETA de rotas (dedupe + filtro + sort + best price),
    sem paginação — o endpoint é quem pagina.

    ST-1: ``on_direct_source_done`` (opcional) é chamado à medida que cada
    fonte da fase de diretas completa, com (nome, rotas diretas formatadas
    daquela fonte) — o streaming /api/search/stream usa isso para os eventos
    ``partial``. Com None (POST /api/search) o comportamento é inalterado.
    """
    cache_key = _cache_key(origin_city.name, dest_city.name, date_str, providers_filter)
    cached = _get_cached(cache_key)
    if cached and (cached.get("raw_routes") or cached.get("combined_routes_raw")):
        # BE-4: CÓPIA projetada no shape contratual — o raw carrega chaves
        # extras (origin_city/destination_city/bus_type) e o _finalize_routes
        # muta in place; devolvê-las por referência deixava o HIT com JSON
        # diferente do MISS (e poluía o raw).
        all_cached_routes: list[dict[str, Any]] = [
            _route_contract_shape(r)
            for r in (cached.get("raw_routes", []) + cached.get("combined_routes_raw", []))
        ]
        # Re-aplicar filtro de providers (defensivo — a chave já o inclui).
        # Q1/BUG-1: checar por perna, não por token — rota combinada tem
        # source "a / b" e a comparação direta descartaria a rota inteira
        # mesmo quando todas as pernas pertencem a providers solicitados.
        if providers_filter:
            allowed = {p.strip().lower() for p in providers_filter}
            all_cached_routes = [
                r for r in all_cached_routes
                if any(p in allowed for p in _route_providers(r))
            ]
        routes = _finalize_routes(all_cached_routes, filter_company, sort)
        logger.info("[Cache HIT] %d routes re-sorted from cache (no scraping)", len(routes))
        return routes

    logger.info("[Cache MISS] No cached routes for %s, starting scrape...", cache_key)
    logger.info("[Search] %s (%s) -> %s (%s) on %s", origin_city.name, origin_city.state, dest_city.name, dest_city.state, date_str)

    enabled_scrapers = get_enabled_scrapers(providers_filter)
    logger.info("[Search] Using %d enabled scrapers (providers: %s)", len(enabled_scrapers), providers_filter or "all")

    # 1. Search direct routes
    all_direct_trips: list[TripSegment] = []

    async def run_direct(name: str, scraper) -> list[TripSegment]:
        logger.debug("[Search] running %s...", name)
        result = await safe_search(scraper, origin_city, dest_city, travel_date)
        logger.debug("[Search] %s: %d trips", name, len(result))
        return result if isinstance(result, list) else []

    # BE-1: prazo global da fase de diretas (config.scraping.search_deadline_seconds).
    # No estouro, devolve as fontes que já completaram + aviso — a busca nunca
    # passa desse teto (antes, o pior caso patológico era ~405s+ de 6 fontes de
    # browser disputando o semaphore).
    deadline_s = settings.scraping.search_deadline_seconds

    if settings.scraping.parallel_sources:
        # Q6/PF-1: cache-miss roda as fontes em paralelo. asyncio.wait (e não
        # gather) para que o prazo global devolva o que JÁ voltou.
        direct_tasks = [asyncio.create_task(run_direct(n, s)) for n, s in enabled_scrapers]
        if on_direct_source_done is not None:
            # ST-1 (streaming): a cada fonte que completa (FIRST_COMPLETED sob
            # o prazo global), emite o lote dela; no estouro, o que já voltou
            # segue no resultado — mesmas semânticas do caminho do POST.
            task_names = {id(t): n for t, (n, _scr) in zip(direct_tasks, enabled_scrapers, strict=True)}
            collected: dict[asyncio.Task, list[TripSegment]] = {}
            pending = set(direct_tasks)
            deadline_ts = _time() + deadline_s
            while pending:
                remaining = deadline_ts - _time()
                if remaining <= 0:
                    break
                finished, pending = await asyncio.wait(
                    pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
                )
                for t in finished:
                    try:
                        res = t.result()
                    except Exception:
                        logger.exception("[Search] source task failed (streaming mode); skipping it")
                        continue
                    collected[t] = res if isinstance(res, list) else []
                    # lote parcial: só os trechos válidos, no shape contratual
                    await on_direct_source_done(
                        task_names[id(t)],
                        _format_direct_trips(filter_valid_trips(collected[t]), date_str),
                    )
            if pending:
                for t in pending:
                    t.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                logger.warning(
                    "[Search] direct phase hit the %ss global deadline; using %d/%d source(s) that completed",
                    deadline_s, len(direct_tasks) - len(pending), len(direct_tasks),
                )
            for t in direct_tasks:
                if t.cancelled() or t not in collected:
                    continue
                all_direct_trips.extend(collected[t])
        else:
            if direct_tasks:
                _, pending = await asyncio.wait(direct_tasks, timeout=deadline_s)
                if pending:
                    for t in pending:
                        t.cancel()
                    # Propaga o cancelamento antes de ler os resultados: t.cancel()
                    # só AGENDA o passo de cancel no event loop — sem este await,
                    # t.cancelled() segue False nas fontes pendentes e o
                    # t.result() logo abaixo levanta InvalidStateError, virando o
                    # log falso de "source task failed" (a fonte só estourou o
                    # prazo; não falhou).
                    await asyncio.gather(*pending, return_exceptions=True)
                    logger.warning(
                        "[Search] direct phase hit the %ss global deadline; using %d/%d source(s) that completed",
                        deadline_s, len(direct_tasks) - len(pending), len(direct_tasks),
                    )
            for t in direct_tasks:
                if t.cancelled():
                    continue
                try:
                    res = t.result()
                except Exception:
                    logger.exception("[Search] source task failed (deadline mode); skipping it")
                    continue
                all_direct_trips.extend(res if isinstance(res, list) else [])
    else:
        # Q6/PF-1: rollback flag — sequencial, como era antes (evita
        # concorrência de Playwright no Windows). O prazo global vale aqui.
        deadline_ts = _time() + deadline_s
        for name, scraper in enabled_scrapers:
            remaining = deadline_ts - _time()
            if remaining <= 0:
                logger.warning("[Search] direct phase exhausted the %ss global deadline; remaining source(s) skipped", deadline_s)
                break
            try:
                res = await asyncio.wait_for(run_direct(name, scraper), timeout=remaining)
            except TimeoutError:
                logger.warning("[Search] direct phase exhausted the %ss global deadline mid-source; remaining source(s) skipped", deadline_s)
                break
            all_direct_trips.extend(res if isinstance(res, list) else [])
            if on_direct_source_done is not None:
                # ST-1: no modo sequencial a fonte completa uma a uma — o
                # partial sai no mesmo instante em que a resposta final usa o
                # lote (mesmo filtro/formatter da fase paralela).
                await on_direct_source_done(
                    name,
                    _format_direct_trips(filter_valid_trips(res if isinstance(res, list) else []), date_str),
                )

    # Filter invalid trips
    all_direct_trips = filter_valid_trips(all_direct_trips)
    logger.debug("[Search] %d valid direct trips after filter", len(all_direct_trips))

    # Sort by price (ordem estável p/ escolha do hub e do direct_cheapest)
    all_direct_trips.sort(key=lambda t: t.price_brl)

    # 2. Find viable hubs
    hub_candidates = city_repo.get_hub_cities()
    hubs = filter_viable_hubs(origin_city, dest_city, hub_candidates)

    # Limit hub search if we already have enough direct routes
    if len(all_direct_trips) >= 15:
        hubs = hubs[:1]  # Only check top hub if we have enough direct options
    logger.info("[Search] Found %d viable hubs: %s", len(hubs), [h.name for h in hubs])

    # PF-2/Q5: fan-out limitado a 2 hubs quando as pernas estão frias no cache
    # BE-5: com filtro de providers ativo, a checagem 'quente' restringe às
    # fontes efetivamente habilitadas (perna fresca em fonte fora do filtro
    # não conta — o re-run sairia para a rede).
    keyer = enabled_scrapers[0][1] if enabled_scrapers else None
    active_sources = [n for n, _ in enabled_scrapers] if providers_filter else None
    hubs = _pick_hubs(hubs, origin_city, dest_city, travel_date, keyer, active_sources)

    # 3. Search hub routes with global timeout
    all_combined_routes: list[RouteOption] = []

    async def search_hubs():
        hub_search_tasks = []

        async def search_single_hub(hub):
            logger.info("[Hub] Searching via %s", hub.name)
            # Search origin -> hub
            hub_tasks_1 = [asyncio.create_task(safe_search(scraper, origin_city, hub, travel_date)) for _, scraper in enabled_scrapers]
            # Search hub -> destination
            hub_tasks_2 = [asyncio.create_task(safe_search(scraper, hub, dest_city, travel_date)) for _, scraper in enabled_scrapers]

            results_1, results_2 = await asyncio.gather(
                asyncio.gather(*hub_tasks_1, return_exceptions=True),
                asyncio.gather(*hub_tasks_2, return_exceptions=True)
            )

            hub_trips_1 = []
            for res in results_1:
                if isinstance(res, list):
                    hub_trips_1.extend(res)
            hub_trips_1 = filter_valid_trips(hub_trips_1)

            hub_trips_2 = []
            for res in results_2:
                if isinstance(res, list):
                    hub_trips_2.extend(res)
            hub_trips_2 = filter_valid_trips(hub_trips_2)

            direct_cheapest = min((t.price_brl for t in all_direct_trips), default=0)
            return build_combined_routes(hub_trips_1, hub_trips_2, hub, direct_cheapest)

        for hub in hubs:
            hub_search_tasks.append(asyncio.create_task(search_single_hub(hub)))

        hub_results = await asyncio.gather(*hub_search_tasks, return_exceptions=True)
        for res in hub_results:
            if isinstance(res, list):
                all_combined_routes.extend(res)

    try:
        await asyncio.wait_for(search_hubs(), timeout=60.0)
    except TimeoutError:
        logger.warning("[Search] Hub search timed out after 60s, using direct routes only")
        all_combined_routes = []

    logger.info("[Search] Found %d combined routes via hubs", len(all_combined_routes))

    # 4. Format direct routes (ST-1: formatter compartilhado com o streaming)
    formatted_routes = _format_direct_trips(all_direct_trips, date_str)

    # 5. Format combined routes
    for route in all_combined_routes:
        legs_data = []
        for leg in route.legs:
            leg_url = leg.booking_url
            if (
                not leg_url
                or leg_url.startswith("http://127.0.0.1")
                or leg_url.startswith("http://localhost")
                or "/busca?" in (leg_url or "")
                or "/autocarro/" in (leg_url or "")
            ):
                leg_url = build_real_booking_url(
                    leg.origin_city, leg.destination_city,
                    date_str, leg.source or leg.bus_company
                )

            legs_data.append({
                "origin": leg.origin_city.name,
                "destination": leg.destination_city.name,
                "departure": leg.departure.isoformat(),
                "arrival": leg.arrival.isoformat(),
                "duration_minutes": leg.duration_minutes,
                "price_brl": leg.price_brl,
                "bus_company": leg.bus_company,
                "source": leg.source,
                "booking_url": leg_url,
            })

        # Fix: Build a direct booking URL from full Origin -> Destination for the main route
        main_url = build_real_booking_url(
            route.legs[0].origin_city, route.legs[-1].destination_city,
            date_str, route.legs[0].source or route.legs[0].bus_company
        )

        connection_data = None
        if route.connection:
            connection_data = {
                "hub_city": route.connection.hub_city.name,
                "arrival_first_leg": route.connection.arrival_first_leg.isoformat(),
                "departure_second_leg": route.connection.departure_second_leg.isoformat(),
                "waiting_minutes": route.connection.waiting_minutes,
            }

        formatted_routes.append({
            "type": "combined",
            "is_direct": False,
            "is_hub": True,
            "origin": route.legs[0].origin_city.name,
            "destination": route.legs[-1].destination_city.name,
            "departure": route.legs[0].departure.isoformat(),
            "arrival": route.legs[-1].arrival.isoformat(),
            "duration_minutes": route.total_duration_minutes,
            "price_brl": route.total_price,
            "bus_company": " / ".join(leg.bus_company for leg in route.legs),
            "source": " / ".join(leg.source for leg in route.legs),
            "booking_url": main_url,
            "legs": legs_data,
            "connection": connection_data,
            "savings_brl": route.savings_brl,
            "savings_pct": route.savings_pct,
            "direct_reference_price": route.direct_reference_price,
        })

    # 6-8. Filtro de empresa + dedupe (P35) + sort (P07) + best price
    routes = _finalize_routes(formatted_routes, filter_company, sort)
    logger.info("[Result] Total routes: %d", len(routes))

    # 9. Cache raw routes for future requests (before sort/pagination)
    raw_routes_for_cache: list[dict[str, Any]] = []
    for trip in all_direct_trips:
        b_url = trip.booking_url
        if (
            not b_url
            or b_url.startswith("http://127.0.0.1")
            or b_url.startswith("http://localhost")
            or "/busca?" in b_url
            or "/autocarro/" in b_url
        ):
            b_url = build_real_booking_url(
                trip.origin_city, trip.destination_city,
                date_str, trip.source
            )
        raw_routes_for_cache.append({
            "type": "direct",
            "is_direct": True,
            "is_hub": False,
            "origin_city": trip.origin_city.name,
            "destination_city": trip.destination_city.name,
            "origin": trip.origin_city.name,
            "destination": trip.destination_city.name,
            "departure": trip.departure.isoformat(),
            "arrival": trip.arrival.isoformat(),
            "duration_minutes": trip.duration_minutes,
            "price_brl": trip.price_brl,
            "bus_company": trip.bus_company,
            "source": trip.source,
            "booking_url": b_url,
            "bus_type": getattr(trip, "bus_type", None),
        })

    for route in all_combined_routes:
        legs_data = []
        for leg in route.legs:
            leg_url = leg.booking_url
            if (
                not leg_url
                or leg_url.startswith("http://127.0.0.1")
                or leg_url.startswith("http://localhost")
                or "/busca?" in (leg_url or "")
                or "/autocarro/" in (leg_url or "")
            ):
                leg_url = build_real_booking_url(
                    leg.origin_city, leg.destination_city,
                    date_str, leg.source or leg.bus_company
                )
            legs_data.append({
                "origin": leg.origin_city.name,
                "destination": leg.destination_city.name,
                "departure": leg.departure.isoformat(),
                "arrival": leg.arrival.isoformat(),
                "duration_minutes": leg.duration_minutes,
                "price_brl": leg.price_brl,
                "bus_company": leg.bus_company,
                "source": leg.source,
                "booking_url": leg_url,
            })

        main_url = build_real_booking_url(
            route.legs[0].origin_city, route.legs[-1].destination_city,
            date_str, route.legs[0].source or route.legs[0].bus_company
        )

        connection_data = None
        if route.connection:
            connection_data = {
                "hub_city": route.connection.hub_city.name,
                "arrival_first_leg": route.connection.arrival_first_leg.isoformat(),
                "departure_second_leg": route.connection.departure_second_leg.isoformat(),
                "waiting_minutes": route.connection.waiting_minutes,
            }

        raw_routes_for_cache.append({
            "type": "combined",
            "is_direct": False,
            "is_hub": True,
            "origin": route.legs[0].origin_city.name,
            "destination": route.legs[-1].destination_city.name,
            "departure": route.legs[0].departure.isoformat(),
            "arrival": route.legs[-1].arrival.isoformat(),
            "duration_minutes": route.total_duration_minutes,
            "price_brl": route.total_price,
            "bus_company": " / ".join(leg.bus_company for leg in route.legs),
            "source": " / ".join(leg.source for leg in route.legs),
            "booking_url": main_url,
            "legs": legs_data,
            "connection": connection_data,
            "savings_brl": route.savings_brl,
            "savings_pct": route.savings_pct,
            "direct_reference_price": route.direct_reference_price,
        })

    _set_cache(cache_key, {
        "raw_routes": raw_routes_for_cache,
        "combined_routes_raw": [],
    })
    logger.info("[Cache] Stored %d routes for %s", len(raw_routes_for_cache), cache_key)

    return routes


async def _search_return_leg(
    origin_city: City,
    dest_city: City,
    return_date: str | None,
    sort: str,
    providers_filter: list[str] | None,
    filter_company: str | None,
) -> tuple[list[dict[str, Any]], int]:
    """Perna de VOLTA (origem/destino invertidos, data=return_date) — P06.

    Usa o MESMO mecanismo safe_search/scrapers e o MESMO cache por chave da
    busca principal. Qualquer falha — data inválida, scrapers caídos, etc. —
    devolve ( [], 0 ) em vez de propagar erro: o contrato não aceita 500 na
    perna de volta.
    """
    if not return_date:
        return [], 0
    try:
        return_travel_date = datetime.strptime(return_date, "%Y-%m-%d").date()
    except ValueError:
        logger.warning("return_date inválido (%r); ignorando perna de volta", return_date)
        return [], 0
    try:
        # Q3/CR-2: chave canônica da perna — "2026-9-27" e "2026-09-27"
        # caem na MESMA entrada de cache em vez de gerar linha dupla.
        return_date_str = return_travel_date.isoformat()
        routes = await _execute_search(
            dest_city, origin_city, return_date_str, return_travel_date,
            sort, providers_filter, filter_company,
        )
        return routes, len(routes)
    except Exception as exc:
        # Guarda-chuva de contrato (com log): a perna de volta nunca derruba a busca principal
        logger.warning(
            "Perna de volta %s -> %s em %s falhou: %s",
            dest_city.name, origin_city.name, return_date, exc,
        )
        return [], 0


@app.post("/api/search")
async def search_trips(
    req: SearchRequest,
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    sort: str = Query("price"),
    filterCompany: str | None = Query(None)
):
    """POST original (rollback): contrato 200 + dict — validações/erros como
    {"error": ...} (o webapp consome a chave 'error'). O corpo da busca foi
    extraído para _build_search_response, compartilhado com o streaming."""
    try:
        return await _build_search_response(
            req.origin, req.destination, req.date, req.return_date,
            req.providers, page, pageSize, sort, filterCompany,
        )
    except HTTPException:
        raise
    except Exception:
        # Q2/BE-1: detalhe completo só no log (logger.exception traz o
        # traceback); o cliente recebe mensagem genérica estática — str(e)
        # vazaria paths locais/SQL para fora do app (CLAUDE.md §16).
        # Status 200 + shape {"error": ...} preservados de propósito: o
        # webapp consome este contrato (checa a chave "error"); mudar para
        # 500 seria breaking e exigiria alinhar o front-end junto.
        logger.exception("Fatal error in /api/search")
        return {"error": "Falha interna na busca. Tente novamente."}


async def _build_search_response(
    origin_name: str,
    destination_name: str,
    date_param: str,
    return_date: str | None,
    providers: list[str] | None,
    page: int,
    page_size: int,
    sort: str,
    filter_company: str | None,
    on_direct_source_done: Callable[[str, list[dict[str, Any]]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """ST-1: pipeline de busca compartilhado entre POST /api/search e o
    streaming GET /api/search/stream — validações, perna de ida, paginação,
    perna de volta e o dict de resposta EXATAMENTE como o POST devolve.

    - Validação (cidade/data/provider) → dict {"error": ...} (o POST devolve
      como 200; o stream o converte no evento ``error`` — mesmas mensagens).
    - Falhas internas propagam (o POST converte para a mensagem genérica; o
      stream, para o evento ``error``).
    """
    origin_city = city_repo.resolve(origin_name)
    dest_city = city_repo.resolve(destination_name)

    if not origin_city:
        return {"error": f"Cidade de origem não encontrada: {origin_name}. Tente: São Paulo, Rio de Janeiro, Curitiba"}
    if not dest_city:
        return {"error": f"Cidade de destino não encontrada: {destination_name}. Tente: São Paulo, Rio de Janeiro, Curitiba"}

    try:
        travel_date = datetime.strptime(date_param, "%Y-%m-%d").date()
    except ValueError:
        return {"error": f"Formato de data inválido. Use YYYY-MM-DD: {date_param}"}
    # Q3/CR-2: chave canônica da busca — "2026-9-20" e "2026-09-20"
    # caem na MESMA entrada de cache em vez de linha dupla + re-scrape.
    date_str = travel_date.isoformat()

    providers_filter: list[str] | None = None
    if providers:
        # Q7/BUG-6: normalização de caixa ("ClickBus" == "clickbus") —
        # sem isso o filtro zera o conjunto de scrapers e o vazio é
        # cachado por 5 min.
        providers_filter = [p.strip().lower() for p in providers]
        unknown = sorted({p for p in providers_filter if p not in PROVIDER_NAMES})
        if unknown:
            return {"error": f"Provedor(es) não suportado(s): {', '.join(unknown)}. "
                             f"Suportados: {', '.join(PROVIDER_NAMES)}."}
        if not get_enabled_scrapers(providers_filter):
            requested = ", ".join(sorted(set(providers_filter)))
            return {"error": f"Nenhum dos provedores solicitados está habilitado ({requested}). "
                             "Verifique sources.<nome>.enabled em config/default_settings.yaml."}

    # Perna da IDA: lista completa (dedupe + sort) — paginação aqui no endpoint
    routes = await _execute_search(
        origin_city, dest_city, date_str, travel_date, sort, providers_filter, filter_company,
        on_direct_source_done=on_direct_source_done,
    )

    total = len(routes)
    start_idx = (page - 1) * page_size
    page_items = routes[start_idx : start_idx + page_size]

    # Perna de VOLTA (P06): sempre presente na resposta; falha → vazio, nunca 500
    return_routes, return_total = await _search_return_leg(
        origin_city, dest_city, return_date, sort, providers_filter, filter_company
    )

    response: dict[str, Any] = {
        "routes": page_items,
        "total": total,
        "page": page,
        "pageSize": page_size,
        "return_routes": return_routes,
        "return_total": return_total,
    }

    # Return honest message if no results
    if total == 0:
        response["message"] = "Nenhuma viagem encontrada. Tente uma data diferente ou uma rota mais popular."

    return response


def _sse_frame(event: str, payload: dict[str, Any]) -> str:
    """ST-1: um quadro SSE = ``event: <tipo>`` + ``data: <json>`` + linha em
    branco (separador de eventos do spec). O P5 (webapp) faz o parse por
    blocos vazios; cada bloco tem exatamente uma linha ``event:`` e uma
    linha ``data:``."""
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


@app.get("/api/search/stream")
async def search_stream(
    origin: str = Query(...),
    destination: str = Query(...),
    date: str = Query(...),
    return_date: str | None = Query(None),
    providers: list[str] | None = Query(None),
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    sort: str = Query("price"),
    filterCompany: str | None = Query(None),
):
    """ST-1: streaming SSE da busca — MESMO pipeline do POST /api/search,
    emitindo eventos à medida que as fontes completam (fase de diretas).

    Contrato exato para o consumidor (webapp/P5):
    - stream = sequência de quadros ``event: <tipo>\\ndata: <json>\\n\\n``
      (``text/event-stream``, UTF-8), sempre terminando em EXATAMENTE um
      evento final: ``done`` (sucesso) OU ``error``.
    - ``partial`` → ``{"source": nome_da_fonte, "routes": [...]}`` — um por
      fonte da fase de diretas, na ORDEM de conclusão (paralelo) ou ordem
      da fila (sequencial). Cada lote usa o MESMO shape contratual das rotas
      do POST, já filtrado (trechos inválidos fora). Pode vir com "routes":
      [] (fonte completou sem trechos válidos). No cache HIT não há partial.
    - ``done`` → payload final IDÊNTICO ao corpo do POST /api/search
      (routes/total/page/pageSize/return_routes/return_total [+message]).
    - ``error`` → ``{"error": mensagem}`` — mesmas validações do POST
      (cidade/data/provider) e mensagem genérica em falha interna.
    """
    async def event_stream() -> Any:
        frames: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def on_direct_source_done(name: str, routes: list[dict[str, Any]]) -> None:
            await frames.put(("partial", {"source": name, "routes": routes}))

        async def run_core() -> None:
            try:
                result = await _build_search_response(
                    origin, destination, date, return_date, providers,
                    page, pageSize, sort, filterCompany,
                    on_direct_source_done=on_direct_source_done,
                )
                if "error" in result:
                    await frames.put(("error", result))
                else:
                    await frames.put(("done", result))
            except Exception:
                # Q2/BE-1: detalhe só no log; evento error com mensagem genérica
                # (mesmo padrão do POST: nunca vazar str(e) para o cliente).
                logger.exception("Fatal error in /api/search/stream")
                await frames.put(("error", {"error": "Falha interna na busca. Tente novamente."}))
            finally:
                # sentinela EXATAMENTE UMA vez, em todo o caminho (sucesso, erro de
                # validação ou exceção interna) — sem ela o gerador do stream
                # ficaria pendurado no próximo frames.get() (deadlock).
                await frames.put(None)

        runner = asyncio.create_task(run_core())
        try:
            while True:
                item = await frames.get()
                if item is None:
                    break
                event, payload = item
                yield _sse_frame(event, payload)
        finally:
            # Client cortou o stream → não deixa a busca rodando escondida.
            if not runner.done():
                runner.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await runner

    return StreamingResponse(event_stream(), media_type="text/event-stream")


def _api_sources_summary() -> dict[str, int]:
    """ST-3: resumo estático das fontes para /api/sources — zero I/O (só a
    config em memória)."""
    total = len(PROVIDER_NAMES)
    enabled = sum(1 for name in PROVIDER_NAMES if getattr(settings.sources, name).enabled)
    return {"total": total, "enabled": enabled}


# ST-3: auditoria do stealth com eventos success/failure por fonte.
_AUDIT_EVENTS_PATH = project_root / "data" / "stealth_state" / "rotation_events.jsonl"
# Janela da taxa 'recente': os últimos N eventos success/failure por fonte.
_AUDIT_RATE_WINDOW = 20


def _last_success_per_source() -> dict[str, str]:
    """ST-3: 'última vez com sucesso' por fonte = MAX(timestamp) da linha do
    cache SQLite (data/scraper_cache.db, escrito só com trechos válidos).

    Leitura em modo read-only num connection próprio — a API pública do cache
    (set/get/has_fresh_entries/purge_expired/close) não expõe isso e o arquivo
    pode estar aberto por outro processo. Sem arquivo/sem linhas → {}
    (o endpoint devolve ``null`` honesto).
    """
    db_path = cache_module.cache.db_path
    if not db_path.exists():
        return {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False)
    except sqlite3.Error as exc:
        logger.warning("sources: cache ilegível em %s (%s); last_success indisponível", db_path, exc)
        return {}
    try:
        out: dict[str, str] = {}
        for source, ts in conn.execute("SELECT source, MAX(timestamp) FROM cache GROUP BY source"):
            out[source] = datetime.fromtimestamp(ts, UTC).isoformat()
        return out
    finally:
        conn.close()


def _success_rate_per_source() -> dict[str, float]:
    """ST-3: taxa de sucesso RECENTE por fonte, do audit JSONL do stealth
    (rotation_events.jsonl): os ÚLTIMOS _AUDIT_RATE_WINDOW eventos
    'success'/'failure' de cada fonte → success / total, arredondado a 3
    casas. O arquivo é append-only (a última linha é o evento mais novo) —
    a janela desliza na CAUDA: o processamento anda do fim para o começo e
    trava em 20 eventos relevantes por fonte (o teto de 5000 linhas do
    auditor limita o custo da leitura). Sem arquivo ou sem eventos → {}
    (o endpoint devolve ``null`` honesto, sem inventar métrica)."""
    if not _AUDIT_EVENTS_PATH.exists():
        return {}
    counts: dict[str, dict[str, int]] = {}
    try:
        with open(_AUDIT_EVENTS_PATH, encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh]
    except OSError as exc:
        logger.warning("sources: auditoria ilegível em %s (%s); success_rate indisponível", _AUDIT_EVENTS_PATH, exc)
        return {}
    for line in reversed(lines):
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("event")
        if kind not in ("success", "failure"):
            continue
        source = event.get("source")
        if not isinstance(source, str):
            continue
        slot = counts.setdefault(source, {"success": 0, "failure": 0, "seen": 0})
        if slot["seen"] >= _AUDIT_RATE_WINDOW:
            continue  # 20 mais novos por fonte já contados (janela 'recente')
        slot["seen"] += 1
        slot[kind] += 1
    rates: dict[str, float] = {}
    for source, slot in counts.items():
        relevant = slot["success"] + slot["failure"]
        if relevant:
            rates[source] = round(slot["success"] / relevant, 3)
    return rates


@app.get("/api/sources")
def sources() -> dict[str, Any]:
    """ST-3: status por fonte — estático (config) + métricas reais quando o
    estado existe.

    - ``enabled``/``priority``: config/default_settings.yaml (sempre disponível);
    - ``last_success``: ISO UTC da última linha do cache SQLite por fonte
      (null se a fonte nunca estocou nada);
    - ``success_rate``: taxa recente da auditoria do stealth (null quando
      data/stealth_state/rotation_events.jsonl não existe — honesto, não
      inventado);
    - ``summary``: contagem total/habilitada (o resumo que ficou FORA do
      /api/health minimal).
    """
    last_success = _last_success_per_source()
    success_rates = _success_rate_per_source()
    sources_out: list[dict[str, Any]] = []
    for name in PROVIDER_NAMES:
        cfg = getattr(settings.sources, name)
        sources_out.append({
            "name": name,
            "enabled": bool(cfg.enabled),
            "priority": cfg.priority,
            "last_success": last_success.get(name),
            "success_rate": success_rates.get(name),
        })
    return {"summary": _api_sources_summary(), "sources": sources_out}


@app.get("/api/health")
def health() -> dict[str, str]:
    """W-1/ST-3: sonda de liveness (webapp/CI). 200 + {"status": "ok"} —
    MINIMAL de propósito (decisão P1/P4): a sonda do webapp assera exatamente
    esse shape. O resumo das fontes ficou em GET /api/sources."""
    return {"status": "ok"}


@app.get("/api/cities/search")
def search_cities(q: str = Query(..., min_length=1, description="Search query")):
    """Fuzzy search for cities with typo tolerance and popularity ranking.
    Returns top 8 matches, prioritizing well-known cities.

    O(1)+fuzzy curto: o CityRepository pré-computa índices de nome/alias no
    load e memoiza o ranking por query (PF-4/PF-5) — antes cada tecla do
    autocomplete refazia 5.500 comparações difflib no event loop.
    """
    return [
        {"name": c.name, "state": c.state, "score": score, "method": method}
        for c, score, method in city_repo.search(q)
    ]


if __name__ == "__main__":
    # Servidor de desenvolvimento local — run_server.bat/sh chamam
    # `python backend/main.py` (que antes definia a app e saía sem servir).
    # Host/porta fixos do dev: o front espera a API em 127.0.0.1:8000 (ver CORS acima).
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
