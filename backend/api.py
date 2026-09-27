"""
API endpoints para o FindBus.
"""
import sys
import asyncio
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import List, Optional
import uvicorn
from src.core.distance import CityRepository
from src.scrapers import ClickBusScraper, BuserScraper, FlixBusScraper

app = FastAPI(title="FindBus API")

class SearchRequest(BaseModel):
    origin: str
    destination: str
    date: str
    round_trip: bool = False
    return_date: Optional[str] = None

@app.post("/api/search")
async def search_trips(request: SearchRequest):
    """
    Endpoint para buscar passagens de ônibus.
    """
    repo = CityRepository()
    origin = repo.resolve(request.origin)
    if not origin:
        raise HTTPException(status_code=422, detail=f"Cidade '{request.origin}' não encontrada")
    destination = repo.resolve(request.destination)
    if not destination:
        raise HTTPException(status_code=422, detail=f"Cidade '{request.destination}' não encontrada")
    departure_date = datetime.strptime(request.date, "%Y-%m-%d")

    results = []
    scrapers = [
        ClickBusScraper(),
        BuserScraper(),
        FlixBusScraper(),
    ]

    # Usar loop de evento para chamar methods assíncronos
    loop = asyncio.get_event_loop()
    tasks = []
    for scraper in scrapers:
        tasks.append(loop.run_in_executor(None, scraper.search, origin, destination, departure_date))

    all_trips = await asyncio.gather(*tasks, return_exceptions=True)

    for trips, scraper in zip(all_trips, scrapers):
        if isinstance(trips, Exception):
            print(f"Aviso: {scraper.source_name}: {trips}")
            continue
        for trip in trips:
            results.append({
                "origin": trip.origin_city.name,
                "destination": trip.destination_city.name,
                "departure": trip.departure.isoformat(),
                "arrival": trip.arrival.isoformat(),
                "price_brl": trip.price_brl,
                "bus_company": trip.bus_company,
                "source": trip.source,
                "duration_minutes": (trip.arrival - trip.departure).total_seconds() / 60,
                "type": "direct",
            })

    return {
        "page": 1,
        "pageSize": 20,
        "routes": results,
        "total": len(results),
    }

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8001)
