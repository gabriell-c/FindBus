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
    """Runs scraper in thread with a strict timeout to prevent hangs."""
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(scraper.search, origin_city, dest_city, travel_date),
            timeout=timeout
        )
    except asyncio.TimeoutError:
        return []
    except Exception as e:
        err_msg = str(e)[:100]
        print(f"[Error] Scraper {scraper.source_name} failed for {origin_city.name} -> {dest_city.name}: {err_msg}")
        return []

def get_enabled_scrapers():
    """Return all enabled scrapers."""
    return [
        ClickBusScraper(),
        BuserScraper(),
        FlixBusScraper(),
        QueroPassagemScraper(),
        DeOnibusScraper(),
        BusonScraper(),
        BlaBlaCarScraper(),
    ]

@app.post("/api/search")
async def search_trips(
    req: SearchRequest,
    page: int = Query(1, ge=1),
    pageSize: int = Query(10, ge=1, le=100),
    sort: str = Query("price"),
    filterCompany: str = Query(None),
):
    """
    Search for bus trips between two cities.
    Uses real scrapers only — no synthetic data.
    Supports hub/connected routes.
    """
    print(f"\n[Search] {req.origin} -> {req.destination} on {req.date}")

    origin_city = city_repo.resolve(req.origin)
    dest_city = city_repo.resolve(req.destination)

    if not origin_city or not dest_city:
        return {
            "error": "Cidade não encontrada. Tente: São Paulo, Rio de Janeiro, Curitiba, etc.",
            "routes": [], "total": 0, "page": page, "pageSize": pageSize
        }

    try:
        travel_date = datetime.strptime(req.date, "%Y-%m-%d").date()
    except Exception:
        travel_date = date.today()

    print(f"[Info] Using date: {travel_date}")

    scrapers = get_enabled_scrapers()

    # 1. Search Direct Trips (parallel for speed)
    print(f"[Search] Running direct trip searches with {len(scrapers)} scrapers...")
    direct_tasks = []
    for s in scrapers:
        direct_tasks.append(safe_search(s, origin_city, dest_city, travel_date))
    direct_results_list = await asyncio.gather(*direct_tasks)

    direct_routes: List[TripSegment] = []
    for segs in direct_results_list:
        direct_routes.extend(segs)

    print(f"[Info] Found {len(direct_routes)} direct segments from scrapers")

    # 2. Build direct RouteOptions
    direct_route_options: List[RouteOption] = []
    for seg in direct_routes:
        route = RouteOption(
            legs=[seg],
            connection=None,
            direct_reference_price=None
        )
        direct_route_options.append(route)

    # 3. Build hub/connected routes
    combined_routes: List[RouteOption] = []
    all_cities = city_repo.get_all_cities()
    print(f"[Info] Found {len(all_cities)} total cities in database")

    viable_hubs = filter_viable_hubs(origin_city, dest_city, all_cities)
    print(f"[Info] {len(viable_hubs)} viable hubs within corridor")

    top_hubs = viable_hubs[:5]
    if top_hubs:
        print(f"[Info] Testing hub connections via: {[h.name for h in top_hubs]}")

        # Search hub legs in parallel
        all_tasks = []
        for hub in top_hubs:
            for s in scrapers:
                all_tasks.append(safe_search(s, origin_city, hub, travel_date))
            for s in scrapers:
                all_tasks.append(safe_search(s, hub, dest_city, travel_date))

        all_results = await asyncio.gather(*all_tasks)

        num_s = len(scrapers)
        for i, hub in enumerate(top_hubs):
            offset = i * 2 * num_s
            leg1_results = all_results[offset : offset + num_s]
            leg2_results = all_results[offset + num_s : offset + 2 * num_s]
            first_legs: List[TripSegment] = [seg for sub in leg1_results for seg in sub]
            second_legs: List[TripSegment] = [seg for sub in leg2_results for seg in sub]

            # Only combine if we have real results from scrapers
            if first_legs and second_legs:
                # Use the cheapest direct route as reference price
                direct_cheapest = min((r.total_price for r in direct_route_options), default=9999.0)
                hub_routes = build_combined_routes(first_legs, second_legs, hub, direct_cheapest)
                combined_routes.extend(hub_routes)
                print(f"[Info] Found {len(hub_routes)} hub routes via {hub.name}")

    # 4. Sort and merge routes
    all_routes = direct_route_options + combined_routes

    # Sort by price
    if sort == "price":
        all_routes.sort(key=lambda r: r.total_price)
    elif sort == "duration":
        all_routes.sort(key=lambda r: r.total_duration_minutes)
    elif sort == "departure":
        all_routes.sort(key=lambda r: r.legs[0].departure)

    # 5. Apply company filter
    if filterCompany:
        filtered = []
        for route in all_routes:
            company_match = any(filterCompany.lower() in leg.bus_company.lower() for leg in route.legs)
            if company_match:
                filtered.append(route)
        all_routes = filtered

    # 6. Format routes for frontend
    formatted_routes: List[Dict[str, Any]] = []

    # Calculate direct cheapest for savings calculation
    direct_prices = [r.total_price for r in direct_route_options]
    cheapest_direct = min(direct_prices) if direct_prices else None

    for route in all_routes:
        first_leg = route.legs[0]

        # Calculate savings against cheapest direct route
        savings_brl = 0.0
        savings_pct = 0.0
        if cheapest_direct and route.total_price < cheapest_direct:
            savings_brl = round(cheapest_direct - route.total_price, 2)
            savings_pct = round((savings_brl / cheapest_direct) * 100, 1)

        is_hub = len(route.legs) > 1
        connection_data = None

        if is_hub and route.connection:
            connection_data = {
                "hub_city": route.connection.hub_city.name,
                "arrival_first_leg": route.connection.arrival_first_leg.isoformat(),
                "departure_second_leg": route.connection.departure_second_leg.isoformat(),
                "waiting_minutes": route.connection.waiting_minutes,
            }

        # Build legs array for modal
        legs_data = []
        for leg in route.legs:
            legs_data.append({
                "origin": leg.origin_city.name,
                "destination": leg.destination_city.name,
                "departure": leg.departure.isoformat(),
                "arrival": leg.arrival.isoformat(),
                "price_brl": leg.price_brl,
                "bus_company": leg.bus_company,
                "source": leg.source,
                "booking_url": leg.booking_url,
                "bus_type": leg.bus_type,
            })

        formatted_routes.append({
            "is_direct": not is_hub,
            "is_hub": is_hub,
            "origin_city": first_leg.origin_city.name,
            "destination_city": route.legs[-1].destination_city.name,
            "departure": first_leg.departure.isoformat(),
            "arrival": route.legs[-1].arrival.isoformat(),
            "duration_minutes": route.total_duration_minutes,
            "price_brl": route.total_price,
            "bus_company": " / ".join(leg.bus_company for leg in route.legs),
            "bus_type": " / ".join(leg.bus_type or "Executive" for leg in route.legs),
            "source": " + ".join(leg.source for leg in route.legs),
            "booking_url": first_leg.booking_url or route.legs[-1].booking_url,
            "legs": legs_data,
            "connection": connection_data,
            "savings_brl": savings_brl,
            "savings_pct": savings_pct,
            "direct_reference_price": cheapest_direct,
        })

    # 7. Paginate
    total = len(formatted_routes)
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
            "message": "Nenhuma viagem encontrada para esta rota. Tente datas diferentes ou cidades maiores.",
        }

    return {
        "routes": page_items,
        "total": total,
        "page": page,
        "pageSize": pageSize,
        "request_id": str(uuid.uuid4()),
    }

@app.get("/api/progress/{request_id}")
def get_progress(request_id: str):
    return {
        "status": "completed",
        "results": [],
        "steps": [],
        "total": 0,
    }

@app.get("/api/cities")
def get_cities():
    return city_repo.get_all_cities()
