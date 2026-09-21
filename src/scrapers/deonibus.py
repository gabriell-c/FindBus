"""DeOnibus scraper - browser-based with Hydra architecture."""
import logging
import asyncio
import re
from datetime import datetime, date
from typing import List, Optional, Dict, Any

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)


class DeOnibusScraper(BaseScraper):
    """Scraper para o site DeOnibus usando Hydra (Camoufox + Scrapling + Crawl4AI)."""
    source_name: str = "deonibus"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests
        self._hydra = None

    async def _get_hydra(self):
        """Get or initialize Hydra instance."""
        if self._hydra is None:
            from src.scrapers.hydra import HydraBaseScraper

            class _DeOnibusHydra(HydraBaseScraper):
                def __init__(self):
                    super().__init__("DeOnibus", headless=True)

                def _register_schemas(self):
                    from src.scrapers.hydra import ExtractorSchema
                    self.register_schema("trips", ExtractorSchema(
                        name="deonibus_trips",
                        css_selector=".bus-route, .trip-item, [class*='trip'], [class*='route']",
                        attributes=["data-price", "data-departure", "data-arrival", "class"],
                        multiple=True,
                    ))
                    self.register_schema("prices", ExtractorSchema(
                        name="deonibus_prices",
                        css_selector="[class*='price'], .price, [data-price]",
                        attributes=["data-price", "class"],
                        multiple=True,
                    ))

                async def search(self, origin: str, destination: str, date_str: str) -> List[Dict[str, Any]]:
                    # Build DeOnibus search URL
                    origin_slug = origin.lower().replace(" ", "-")
                    dest_slug = destination.lower().replace(" ", "-")
                    url = f"https://www.deonibus.com.br/bus/{origin_slug}/{dest_slug}/{date_str}"

                    html = await self.fetch_page(url)
                    if not html:
                        return []

                    # Try CSS extraction
                    trips = await self.extract_data(html, "trips")
                    if trips:
                        return trips

                    # Fallback to regex extraction
                    return await self._extract_regex(html, origin, destination, date_str)

                async def _extract_regex(self, html: str, origin: str, destination: str, date_str: str) -> List[Dict[str, Any]]:
                    """Fallback regex extraction."""
                    trips = []
                    # Try to find price patterns
                    price_pattern = r'R\$\s*([\d,]+\.?\d*)'
                    prices = re.findall(price_pattern, html)

                    # Try to find departure/arrival times
                    time_pattern = r'(\d{1,2}:\d{2})'
                    times = re.findall(time_pattern, html)

                    for i, price_str in enumerate(prices[:10]):
                        price = float(price_str.replace(".", "").replace(",", "."))
                        dep_time = times[i * 2] if i * 2 < len(times) else "06:00"
                        arr_time = times[i * 2 + 1] if i * 2 + 1 < len(times) else "14:00"

                        try:
                            dep = datetime.strptime(f"{date_str} {dep_time}", "%Y-%m-%d %H:%M")
                            arr = datetime.strptime(f"{date_str} {arr_time}", "%Y-%m-%d %H:%M")
                        except ValueError:
                            continue

                        trips.append({
                            "departure": dep,
                            "arrival": arr,
                            "price_brl": price,
                            "bus_company": "DeOnibus",
                        })
                    return trips

            self._hydra = _DeOnibusHydra()
            await self._hydra.initialize()
        return self._hydra

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        origin_slug = origin.slug_deonibus or origin.slug_clickbus or origin.name.lower().replace(" ", "-")
        dest_slug = destination.slug_deonibus or destination.slug_clickbus or destination.name.lower().replace(" ", "-")
        date_str = travel_date.isoformat()
        return f"https://www.deonibus.com.br/bus/{origin_slug}/{dest_slug}/{date_str}"

    async def _search_async(self, origin: City, destination: City, travel_date: date) -> List[TripSegment]:
        """Async search implementation."""
        hydra = await self._get_hydra()
        url = self._build_search_url(origin, destination, travel_date)

        try:
            trips_data = await asyncio.wait_for(
                hydra.search(origin.name, destination.name, travel_date.isoformat()),
                timeout=settings.scraping.timeout_seconds
            )
        except asyncio.TimeoutError:
            log.warning(f"DeOnibus timeout for {origin.name} -> {destination.name}")
            return []
        except Exception as e:
            log.warning(f"DeOnibus error: {e}")
            return []

        trips = []
        for trip in trips_data:
            try:
                dep = trip.get("departure")
                arr = trip.get("arrival")
                if isinstance(dep, str):
                    dep = datetime.fromisoformat(dep)
                if isinstance(arr, str):
                    arr = datetime.fromisoformat(arr)

                trips.append(TripSegment(
                    origin_city=origin,
                    destination_city=destination,
                    departure=dep,
                    arrival=arr,
                    price_brl=trip.get("price_brl", 0.0),
                    bus_company=trip.get("bus_company", "DeOnibus"),
                    source=self.source_name,
                ))
            except (ValueError, TypeError) as e:
                log.debug(f"DeOnibus skip invalid trip: {e}")
                continue

        return trips

    def _search(self, origin: City, destination: City, travel_date: date) -> List[TripSegment]:
        """Sync search - runs async in thread."""
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(self._search_async(origin, destination, travel_date))
        finally:
            loop.close()

    async def close(self):
        """Cleanup resources."""
        if self._hydra:
            await self._hydra.close()
            self._hydra = None
