import sys
from pathlib import Path
# Adiciona a raiz do projeto ao PYTHONPATH
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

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

# Enable CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:8000", "http://127.0.0.1:8000", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

city_repo = CityRepository()

class SearchRequest(BaseModel):
    origin: str
    destination: str
    date: str
    return_date: Optional[str] = None

async def safe_search(scraper, origin_city, dest_city, travel_date, timeout: float = 15.0) -> List[TripSegment]:
    """Runs scraper with a strict timeout to prevent hangs."""
    import inspect
    try:
        coro = scraper._search(origin_city, dest_city, travel_date)
        if inspect.iscoroutine(coro):
            # Async scraper
            return await asyncio.wait_for(coro, timeout=timeout)
        else:
            # Sync scraper - run in thread
            return await asyncio.wait_for(
                asyncio.to_thread(lambda: scraper._search(origin_city, dest_city, travel_date)),
                timeout=timeout
            )
    except asyncio.TimeoutError:
        print(f"[Timeout] Scraper {scraper.source_name} timed out for {origin_city.name} -> {dest_city.name}")
        return []
    except Exception as e:
        err_msg = str(e)
        if "429" in err_msg or "anti-bot" in err_msg.lower():
            print(f"[AntiBot] Scraper {scraper.source_name} blocked for {origin_city.name} -> {dest_city.name}")
            return []
        print(f"[Error] Scraper {scraper.source_name} failed for {origin_city.name} -> {dest_city.name}: {err_msg}")
        return []

def filter_valid_trips(trips: List[TripSegment], min_price: float = 10.0) -> List[TripSegment]:
    """Filter out trips with fake/zero prices."""
    valid = [t for t in trips if t.price_brl >= min_price]
    if len(valid) < len(trips):
        print(f"[Filter] Removed {len(trips) - len(valid)} invalid trips (price < {min_price})")
    return valid

def estimate_price_by_distance(origin: City, dest: City, source: str = "estimated") -> List[TripSegment]:
    """Estimate realistic price based on distance when scraping fails."""
    try:
        dist = haversine_distance(origin, dest)
        # Price estimation: R$0.50/km for inter-state, R$0.30/km for intra-state
        if origin.state == dest.state:
            price_per_km = 0.30
        else:
            price_per_km = 0.50

        min_price = dist * price_per_km
        # Add some variation
        import random
        price = min_price * random.uniform(0.8, 1.2)
        price = max(price, 30.0)  # Minimum realistic price

        # Create a synthetic trip for fallback
        today = datetime.now()
        departure = today.replace(hour=8, minute=0, second=0, microsecond=0)
        # Estimate duration: ~60km/h average bus speed
        duration_hours = dist / 60.0
        arrival = departure + timedelta(hours=int(duration_hours), minutes=int((duration_hours % 1) * 60))

        return [TripSegment(
            origin_city=origin,
            destination_city=dest,
            departure=departure,
            arrival=arrival,
            price_brl=round(price, 2),
            bus_company=source,
            source="distance_estimated",
            booking_url=None,
        )]
    except Exception as e:
        print(f"[Estimate] Failed to estimate price: {e}")
        return []

@app.post("/api/search")
async def search_trips(req: SearchRequest):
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

        print(f"[Search] {origin_city.name} ({origin_city.state}) -> {dest_city.name} ({dest_city.state}) on {req.date}")

        # Get enabled scrapers
        def get_enabled_scrapers():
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
                    enabled.append((name, s))
            return enabled

        enabled_scrapers = get_enabled_scrapers()
        print(f"[Search] Using {len(enabled_scrapers)} enabled scrapers")

        # 1. Search direct routes
        all_direct_trips: List[TripSegment] = []
        scraper_results = {}

        async def search_all():
            tasks = []
            for name, scraper in enabled_scrapers:
                tasks.append(asyncio.create_task(safe_search(scraper, origin_city, dest_city, travel_date)))
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for (name, scraper), result in zip(enabled_scrapers, results):
                if isinstance(result, list):
                    scraper_results[name] = result
                    all_direct_trips.extend(result)
                elif isinstance(result, Exception):
                    print(f"[Error] {name} raised: {result}")

        await search_all()

        # Filter invalid trips
        all_direct_trips = filter_valid_trips(all_direct_trips)

        # If no real trips, use distance-based estimation
        if not all_direct_trips:
            print("[Fallback] No real trips found, using distance-based estimation")
            estimated = estimate_price_by_distance(origin_city, dest_city)
            all_direct_trips.extend(estimated)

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
        all_cities = city_repo.get_all_cities()
        hubs = filter_viable_hubs(origin_city, dest_city, all_cities)
        print(f"[Search] Found {len(hubs)} viable hubs")

        # 3. Search hub routes
        all_combined_routes: List[RouteOption] = []

        async def search_hubs():
            for hub in hubs:
                print(f"[Hub] Searching via {hub.name}")

                # Search origin -> hub
                hub_trips_1: List[TripSegment] = []
                hub_tasks_1 = []
                for name, scraper in enabled_scrapers:
                    hub_tasks_1.append(asyncio.create_task(safe_search(scraper, origin_city, hub, travel_date)))
                hub_results_1 = await asyncio.gather(*hub_tasks_1, return_exceptions=True)
                for result in hub_results_1:
                    if isinstance(result, list):
                        hub_trips_1.extend(result)
                hub_trips_1 = filter_valid_trips(hub_trips_1)

                # Search hub -> destination
                hub_trips_2: List[TripSegment] = []
                hub_tasks_2 = []
                for name, scraper in enabled_scrapers:
                    hub_tasks_2.append(asyncio.create_task(safe_search(scraper, hub, dest_city, travel_date)))
                hub_results_2 = await asyncio.gather(*hub_tasks_2, return_exceptions=True)
                for result in hub_results_2:
                    if isinstance(result, list):
                        hub_trips_2.extend(result)
                hub_trips_2 = filter_valid_trips(hub_trips_2)

                # Get cheapest direct price for comparison
                direct_cheapest = min((t.price_brl for t in all_direct_trips), default=0)

                # Build combined routes
                combined = build_combined_routes(hub_trips_1, hub_trips_2, hub, direct_cheapest)
                all_combined_routes.extend(combined)

        await search_hubs()

        print(f"[Search] Found {len(all_combined_routes)} combined routes via hubs")

        # 4. Format direct routes
        formatted_routes = []
        for trip in all_direct_trips:
            formatted_routes.append({
                "type": "direct",
                "origin": trip.origin_city.name,
                "destination": trip.destination_city.name,
                "departure": trip.departure.isoformat(),
                "arrival": trip.arrival.isoformat(),
                "duration_minutes": trip.duration_minutes,
                "price_brl": trip.price_brl,
                "bus_company": trip.bus_company,
                "source": trip.source,
                "booking_url": trip.booking_url,
            })

        # 5. Format combined routes
        for route in all_combined_routes:
            legs_data = []
            booking_urls = []  # Collect all booking URLs
            for leg in route.legs:
                legs_data.append({
                    "origin": leg.origin_city.name,
                    "destination": leg.destination_city.name,
                    "departure": leg.departure.isoformat(),
                    "arrival": leg.arrival.isoformat(),
                    "duration_minutes": leg.duration_minutes,
                    "price_brl": leg.price_brl,
                    "bus_company": leg.bus_company,
                    "source": leg.source,
                    "booking_url": leg.booking_url,
                })
                if leg.booking_url:
                    booking_urls.append(leg.booking_url)

            # Show all booking URLs, not just the first one
            booking_url = " / ".join(booking_urls) if booking_urls else None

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
                "origin": route.legs[0].origin_city.name,
                "destination": route.legs[-1].destination_city.name,
                "departure": route.legs[0].departure.isoformat(),
                "arrival": route.legs[-1].arrival.isoformat(),
                "duration_minutes": route.total_duration_minutes,
                "price_brl": route.total_price,
                "bus_company": " / ".join(leg.bus_company for leg in route.legs),
                "source": " / ".join(leg.source for leg in route.legs),
                "booking_url": booking_url,
                "legs": legs_data,
                "connection": connection_data,
                "savings_brl": savings_brl,
                "savings_pct": savings_pct,
                "direct_reference_price": route.direct_reference_price,
            })

        # 6. Sort by price
        formatted_routes.sort(key=lambda r: r["price_brl"])

        # 7. Paginate
        total = len(formatted_routes)
        page = 1
        pageSize = 20
        start_idx = (page - 1) * pageSize
        end_idx = start_idx + pageSize
        page_items = formatted_routes[start_idx:end_idx]

        print(f"[Result] Total routes: {total}, Returning page {page} with {len(page_items)} items")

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
