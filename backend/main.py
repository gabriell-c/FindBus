import sys
from pathlib import Path
# Adiciona a raiz do projeto ao PYTHONPATH
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

# Configurar logging para stdout
import logging
logging.basicConfig(level=logging.INFO, format='%(levelname)s:%(name)s:%(message)s')
logging.getLogger().setLevel(logging.INFO)

from fastapi import FastAPI, Query, HTTPException
import uuid
import asyncio
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from datetime import date, datetime, time, timedelta
from typing import List, Optional, Dict, Any
from src.core.distance import CityRepository, filter_viable_hubs, haversine_distance
from src.core.graph import build_combined_routes, calculate_savings
from src.scrapers import ClickBusScraper, BuserScraper, FlixBusScraper, QueroPassagemScraper, DeOnibusScraper, BusonScraper, BlaBlaCarScraper
from src.core.models import City, TripSegment, RouteOption, ConnectionInfo
from src.config import settings

app = FastAPI(title="FindBus API - Enhanced")

# Semaphore to limit concurrent browser instances (critical on Windows with multiple Playwright/Camoufox)
_BROWSER_SEMAPHORE = asyncio.Semaphore(2)  # Max 2 concurrent browser operations

# Enable CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:8000", "http://127.0.0.1:8000", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

city_repo = CityRepository()

# Cache em memória: chave = (origin_slug, dest_slug, date) -> {"routes": [...], "total": int, "cached_at": timestamp}
# Serve para evitar re-scrapar quando o usuário apenas muda sort/page/filter
from time import time as _time
_results_cache: dict[str, dict[str, Any]] = {}
_CACHE_TTL_SECONDS = 300  # 5 minutos


def _cache_key(origin_name: str, dest_name: str, travel_date: str, providers_filter=None) -> str:
    """Gera chave canônica para cache, incluindo filtro de providers."""
    def slugify(name: str) -> str:
        return name.lower().strip().replace(" ", "-")
    providers_str = "|".join(sorted(providers_filter)) if providers_filter else "all"
    return f"{slugify(origin_name)}|{slugify(dest_name)}|{travel_date}|{providers_str}"


def _get_cached(key: str) -> Optional[dict[str, Any]]:
    """Retorna resultado em cache se ainda válido."""
    entry = _results_cache.get(key)
    if not entry:
        return None
    if _time() - entry["cached_at"] > _CACHE_TTL_SECONDS:
        _results_cache.pop(key, None)
        return None
    return entry


def _set_cache(key: str, data: dict[str, Any]) -> None:
    """Armazena resultado no cache."""
    _results_cache[key] = {**data, "cached_at": _time()}


class SearchRequest(BaseModel):
    origin: str
    destination: str
    date: str
    return_date: Optional[str] = None
    providers: Optional[List[str]] = None  # Filtro opcional de provedores

async def safe_search(scraper, origin_city, dest_city, travel_date, timeout: float = 45.0, retries: int = 2) -> List[TripSegment]:
    """Runs scraper with timeout + retries.
    Retries avoid transient network hiccups and give Playwright a chance to load slow sites.
    Uses a semaphore to limit concurrent browser instances (critical on Windows).
    """
    import inspect
    last_error: Optional[Exception] = None
    print(f"[DEBUG] Starting {scraper.source_name} for {origin_city.name} -> {dest_city.name}")
    for attempt in range(1, retries + 2):  # 1 initial + retries retries
        try:
            date_obj = travel_date if isinstance(travel_date, datetime) else datetime.combine(travel_date, datetime.min.time())
            coro = scraper._search(origin_city, dest_city, date_obj)
            if inspect.iscoroutine(coro):
                async with _BROWSER_SEMAPHORE:
                    print(f"[DEBUG] {scraper.source_name} acquired semaphore, running...")
                    result = await asyncio.wait_for(coro, timeout=timeout)
                    print(f"[DEBUG] {scraper.source_name} returned {len(result)} trips")
                    return result
            else:
                async with _BROWSER_SEMAPHORE:
                    print(f"[DEBUG] {scraper.source_name} acquired semaphore (sync), running...")
                    result = await asyncio.wait_for(
                        asyncio.to_thread(lambda: scraper._search(origin_city, dest_city, date_obj)),
                        timeout=timeout
                    )
                    print(f"[DEBUG] {scraper.source_name} returned {len(result)} trips (sync)")
                    return result
        except asyncio.TimeoutError:
            if attempt <= retries:
                print(f"[Retry {attempt}/{retries}] {scraper.source_name} timeout for {origin_city.name} -> {dest_city.name}, retrying...")
                continue
            print(f"[Timeout] {scraper.source_name} exhausted retries for {origin_city.name} -> {dest_city.name}")
            return []
        except Exception as e:
            last_error = e
            err_msg = str(e)
            print(f"[ERROR] {scraper.source_name} exception on attempt {attempt}: {type(e).__name__}: {err_msg[:200]}")
            if "429" in err_msg or "anti-bot" in err_msg.lower():
                print(f"[AntiBot] {scraper.source_name} blocked for {origin_city.name} -> {dest_city.name}")
                return []
            if attempt <= retries:
                print(f"[Retry {attempt}/{retries}] {scraper.source_name} error for {origin_city.name} -> {dest_city.name}: {err_msg}")
                continue
            print(f"[Error] {scraper.source_name} failed for {origin_city.name} -> {dest_city.name}: {err_msg}")
            return []
    return []

def filter_valid_trips(trips: List[TripSegment], min_price: float = 10.0) -> List[TripSegment]:
    """Filter out trips with fake/zero prices."""
    valid = [t for t in trips if t.price_brl >= min_price]
    if len(valid) < len(trips):
        print(f"[Filter] Removed {len(trips) - len(valid)} invalid trips (price < {min_price})")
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

@app.post("/api/search")
async def search_trips(
    req: SearchRequest,
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    sort: str = Query("price"),
    filterCompany: Optional[str] = Query(None)
):
    try:
        origin_city = city_repo.resolve(req.origin)
        dest_city = city_repo.resolve(req.destination)

        if not origin_city:
            return {"error": f"Cidade de origem não encontrada: {req.origin}. Tente: São Paulo, Rio de Janeiro, Curitiba"}
        if not dest_city:
            return {"error": f"Cidade de destino não encontrada: {req.destination}. Tente: São Paulo, Rio de Janeiro, Curitiba"}

        try:
            travel_date = datetime.strptime(req.date, "%Y-%m-%d").date()
        except ValueError:
            return {"error": f"Formato de data inválido. Use YYYY-MM-DD: {req.date}"}

        # Aplicar filtro de providers se informado (ANTES do cache check)
        providers_filter = req.providers if req.providers else None

        cache_key = _cache_key(origin_city.name, dest_city.name, req.date, providers_filter)
        cached = _get_cached(cache_key)
        if cached:
            # Combine cached raw routes
            all_cached_routes = cached.get("raw_routes", []) + cached.get("combined_routes_raw", [])
            if all_cached_routes:
                # Re-apply provider filter if needed
                if providers_filter:
                    all_cached_routes = [
                        r for r in all_cached_routes
                        if r.get("source", "").lower() in [p.lower() for p in providers_filter]
                    ]
                # Re-apply filterCompany if needed
                if filterCompany:
                    fc_lower = filterCompany.strip().lower()
                    all_cached_routes = [
                        r for r in all_cached_routes
                        if fc_lower in r.get("bus_company", "").lower() or fc_lower in r.get("source", "").lower()
                    ]
                # Re-apply sort
                if sort == "price":
                    all_cached_routes.sort(key=lambda r: r["price_brl"])
                elif sort == "price_desc":
                    all_cached_routes.sort(key=lambda r: r["price_brl"], reverse=True)
                elif sort == "duration":
                    all_cached_routes.sort(key=lambda r: r["duration_minutes"])
                elif sort == "departure":
                    all_cached_routes.sort(key=lambda r: r["departure"])
                elif sort == "savings":
                    all_cached_routes.sort(key=lambda r: (r.get("savings_brl") or 0), reverse=True)
                # Re-mark best price
                if all_cached_routes:
                    cheapest = min(r["price_brl"] for r in all_cached_routes)
                    for r in all_cached_routes:
                        r["is_best_price"] = r["price_brl"] == cheapest
                print(f"[Cache HIT] {len(all_cached_routes)} routes re-sorted from cache (no scraping)")
                # Paginate
                total = len(all_cached_routes)
                start_idx = (page - 1) * pageSize
                end_idx = start_idx + pageSize
                page_items = all_cached_routes[start_idx:end_idx]
                return {
                    "routes": page_items,
                    "total": total,
                    "page": page,
                    "pageSize": pageSize,
                }

        print(f"[Cache MISS] No cached routes for {cache_key}, starting scrape...")
        print(f"[Search] {origin_city.name} ({origin_city.state}) -> {dest_city.name} ({dest_city.state}) on {req.date}")

        # Get enabled scrapers
        def get_enabled_scrapers(providers_filter=None):
            scrapers = [
                ("clickbus", ClickBusScraper()),
                ("buser", BuserScraper()),
                ("flixbus", FlixBusScraper()),
                ("queropassagem", QueroPassagemScraper()),
                ("deonibus", DeOnibusScraper()),
                ("buson", BusonScraper()),
                ("blablacar", BlaBlaCarScraper()),
            ]
            enabled = []
            for name, s in scrapers:
                src_cfg = getattr(getattr(settings, 'sources', None), name, None)
                if src_cfg and src_cfg.enabled:
                    # Se providers_filter estiver definido, só inclui os solicitados
                    if providers_filter:
                        if name in providers_filter:
                            enabled.append((name, s))
                    else:
                        enabled.append((name, s))
            return enabled

        # Aplicar filtro de providers se informado
        providers_filter = req.providers if req.providers else None
        enabled_scrapers = get_enabled_scrapers(providers_filter)
        print(f"[Search] Using {len(enabled_scrapers)} enabled scrapers (providers: {providers_filter or 'all'})")

        # 1. Search direct routes
        all_direct_trips: List[TripSegment] = []
        scraper_results = {}

        async def search_all():
            # Sequential execution to avoid Playwright concurrency issues on Windows
            for name, scraper in enabled_scrapers:
                print(f"[DEBUG] Running {name}...")
                result = await safe_search(scraper, origin_city, dest_city, travel_date)
                print(f"[DEBUG] {name}: {len(result)} trips")
                if isinstance(result, list):
                    scraper_results[name] = result
                    all_direct_trips.extend(result)

        await search_all()

        # Filter invalid trips
        print(f"[DEBUG] Before filter: {len(all_direct_trips)} direct trips")
        all_direct_trips = filter_valid_trips(all_direct_trips)
        print(f"[DEBUG] After filter: {len(all_direct_trips)} valid trips")

        # Group by source
        trips_by_source = {}
        for trip in all_direct_trips:
            src = trip.source
            if src not in trips_by_source:
                trips_by_source[src] = []
            trips_by_source[src].append(trip)

        # Sort by price
        all_direct_trips.sort(key=lambda t: t.price_brl)

        # 2. Find viable hubs
        hub_candidates = city_repo.get_hub_cities()
        hubs = filter_viable_hubs(origin_city, dest_city, hub_candidates)

        # Limit hub search if we already have enough direct routes
        if len(all_direct_trips) >= 15:
            hubs = hubs[:1]  # Only check top hub if we have enough direct options
        print(f"[Search] Found {len(hubs)} viable hubs: {[h.name for h in hubs]}")

        # 3. Search hub routes with global timeout
        all_combined_routes: List[RouteOption] = []

        async def search_hubs():
            hub_search_tasks = []

            async def search_single_hub(hub):
                print(f"[Hub] Searching via {hub.name}")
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
        except asyncio.TimeoutError:
            print(f"[Search] Hub search timed out after 60s, using direct routes only")
            all_combined_routes = []

        print(f"[Search] Found {len(all_combined_routes)} combined routes via hubs")

        # 4. Format direct routes
        formatted_routes = []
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
                    req.date, trip.source or trip.bus_company
                )

            formatted_routes.append({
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
                "booking_url": b_url,
            })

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
                        req.date, leg.source or leg.bus_company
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
                req.date, route.legs[0].source or route.legs[0].bus_company
            )

            connection_data = None
            if route.connection:
                connection_data = {
                    "hub_city": route.connection.hub_city.name,
                    "arrival_first_leg": route.connection.arrival_first_leg.isoformat(),
                    "departure_second_leg": route.connection.departure_second_leg.isoformat(),
                    "waiting_minutes": route.connection.waiting_minutes,
                }

            savings_brl = route.savings_brl
            savings_pct = route.savings_pct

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
                "savings_brl": savings_brl,
                "savings_pct": savings_pct,
                "direct_reference_price": route.direct_reference_price,
            })

        # 6. Optional Company Filter
        if filterCompany:
            fc_lower = filterCompany.strip().lower()
            formatted_routes = [
                r for r in formatted_routes
                if fc_lower in r.get("bus_company", "").lower() or fc_lower in r.get("source", "").lower()
            ]

        # 7. Sorting
        if sort == "price":
            formatted_routes.sort(key=lambda r: r["price_brl"])
        elif sort == "price_desc":
            formatted_routes.sort(key=lambda r: r["price_brl"], reverse=True)
        elif sort == "duration":
            formatted_routes.sort(key=lambda r: r["duration_minutes"])
        elif sort == "departure":
            formatted_routes.sort(key=lambda r: r["departure"])
        elif sort == "departure_desc":
            formatted_routes.sort(key=lambda r: r["departure"], reverse=True)
        elif sort == "savings":
            formatted_routes.sort(key=lambda r: (r.get("savings_brl") or 0), reverse=True)
        else:
            formatted_routes.sort(key=lambda r: r["price_brl"])

        # 8. Mark best price (cheapest route) - AFTER sort, before pagination
        if formatted_routes:
            cheapest_price = formatted_routes[0]["price_brl"]
            for route in formatted_routes:
                route["is_best_price"] = route["price_brl"] == cheapest_price

        # 9. Paginate
        total = len(formatted_routes)
        start_idx = (page - 1) * pageSize
        end_idx = start_idx + pageSize
        page_items = formatted_routes[start_idx:end_idx]

        print(f"[Result] Total routes: {total}, Returning page {page} with {len(page_items)} items")

        # 10. Cache raw routes for future requests (before sort/filter/pagination)
        raw_routes_for_cache = []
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
                    req.date, trip.source
                )
            raw_routes_for_cache.append({
                "type": "direct",
                "is_direct": True,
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
                "bus_type": getattr(trip, 'bus_type', None),
            })

        cache_entry = {
            "raw_routes": raw_routes_for_cache,
            "combined_routes_raw": [],
            "cached_at": _time(),
        }

        # Mark best price on cached routes
        all_cached = raw_routes_for_cache + cache_entry["combined_routes_raw"]
        if all_cached:
            cheapest = min(r["price_brl"] for r in all_cached)
            for r in all_cached:
                r["is_best_price"] = r["price_brl"] == cheapest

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
                        req.date, leg.source or leg.bus_company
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
                req.date, route.legs[0].source or route.legs[0].bus_company
            )

            connection_data = None
            if route.connection:
                connection_data = {
                    "hub_city": route.connection.hub_city.name,
                    "arrival_first_leg": route.connection.arrival_first_leg.isoformat(),
                    "departure_second_leg": route.connection.departure_second_leg.isoformat(),
                    "waiting_minutes": route.connection.waiting_minutes,
                }

            cache_entry["combined_routes_raw"].append({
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
        _set_cache(cache_key, cache_entry)
        print(f"[Cache] Stored {len(raw_routes_for_cache)} direct routes + {len(all_combined_routes)} combined for {cache_key}")

        # Return honest message if no results
        if total == 0:
            return {
                "routes": [],
                "total": 0,
                "page": page,
                "pageSize": pageSize,
                "message": "Nenhuma viagem encontrada. Tente uma data diferente ou uma rota mais popular.",
            }

        return {
            "routes": page_items,
            "total": total,
            "page": page,
            "pageSize": pageSize,
        }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[Fatal Error] {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Erro no servidor: {str(e)}"}

@app.get("/api/cities")
def get_cities():
    return [{"name": c.name, "state": c.state, "lat": c.lat, "lon": c.lon} for c in city_repo.get_all_cities()]


@app.get("/api/cities/search")
def search_cities(q: str = Query(..., min_length=1, description="Search query")):
    """Fuzzy search for cities with typo tolerance and popularity ranking.
    Returns top 8 matches, prioritizing well-known cities."""
    import difflib
    from typing import Dict

    # Ranking de popularidade baseado em população/importância
    POPULARITY_SCORES: Dict[str, int] = {
        "São Paulo": 100,
        "Rio de Janeiro": 95,
        "Brasília": 90,
        "Salvador": 85,
        "Fortaleza": 80,
        "Belo Horizonte": 75,
        "Manaus": 70,
        "Curitiba": 65,
        "Recife": 60,
        "Porto Alegre": 55,
        "Belém": 50,
        "Goiânia": 45,
        "Guarulhos": 40,
        "Campinas": 38,
        "São Luís": 36,
        "Maceió": 34,
        "Duque de Caxias": 32,
        "Natal": 30,
        "Teresina": 28,
        "Campo Grande": 26,
        "Nova Iguaçu": 24,
        "São Gonçalo": 22,
        "João Pessoa": 20,
        "Santo André": 18,
        "Osasco": 16,
        "São Bernardo do Campo": 14,
        "Rio Branco": 12,
        "Florianópolis": 10,
        "Vitória": 8,
        "Caxias do Sul": 6,
        "Jaboatão dos Guararapes": 4,
        "São José dos Campos": 2,
    }

    query = q.strip().lower()
    results = []
    for city in city_repo.get_all_cities():
        name = city.name.lower()
        state = city.state
        # Direct substring match (highest priority)
        if query in name:
            # Add popularity bonus to break ties
            popularity_bonus = POPULARITY_SCORES.get(city.name, 0)
            results.append((city, 100 + popularity_bonus, "substring"))
            continue
        # Alias match
        for alias in city.aliases:
            if query in alias.lower():
                popularity_bonus = POPULARITY_SCORES.get(city.name, 0)
                results.append((city, 95 + popularity_bonus, "alias"))
                break
        else:
            # Fuzzy match with difflib (typo tolerant)
            ratio = difflib.SequenceMatcher(None, query, name).ratio()
            if ratio > 0.6:
                popularity_bonus = POPULARITY_SCORES.get(city.name, 0)
                results.append((city, int(ratio * 100) + popularity_bonus, "fuzzy"))
    # Sort by score descending (popularity breaks ties), limit to 8
    results.sort(key=lambda x: x[1], reverse=True)
    return [
        {"name": c.name, "state": c.state, "score": score, "method": method}
        for c, score, method in results[:8]
    ]
