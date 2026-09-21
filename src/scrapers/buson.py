"""Buson scraper - SPA scraper powered by Hydra (Camoufox + Scrapling + Crawl4AI)."""
import logging
import asyncio
import re
from datetime import datetime, date
from typing import List, Optional, Dict, Any

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)


class BusonScraper(BaseScraper):
    """Scraper para o site Buson usando Hydra architecture."""
    source_name: str = "buson"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests
        self._hydra = None

    async def _get_hydra(self):
        """Get or initialize Hydra instance."""
        if self._hydra is None:
            from src.scrapers.hydra import HydraBaseScraper

            class _BusonHydra(HydraBaseScraper):
                def __init__(self):
                    super().__init__("Buson", headless=True)

                def _register_schemas(self):
                    from src.scrapers.hydra import ExtractorSchema
                    # Buson uses dynamic content, register flexible selectors
                    self.register_schema("trips", ExtractorSchema(
                        name="buson_trips",
                        css_selector="[data-testid*='trip'], [class*='trip'], .result-item, .search-result",
                        attributes=["data-testid", "class", "data-price"],
                        multiple=True,
                    ))
                    self.register_schema("prices", ExtractorSchema(
                        name="buson_prices",
                        css_selector="[class*='price'], .price, .value, [data-price]",
                        attributes=["data-price", "class"],
                        multiple=True,
                    ))

                async def search(self, origin: str, destination: str, date_str: str) -> List[Dict[str, Any]]:
                    # Buson search URL pattern
                    origin_slug = origin.lower().replace(" ", "-")
                    dest_slug = destination.lower().replace(" ", "-")
                    url = f"https://www.buson.com.br/bus/{origin_slug}/{dest_slug}"

                    html = await self.fetch_page(url, wait_for="body", timeout=45)
                    if not html:
                        return []

                    # Try CSS extraction first
                    trips = await self.extract_data(html, "trips")
                    if trips:
                        return trips

                    # Fallback to regex
                    return await self._extract_regex(html, date_str)

                async def _extract_regex(self, html: str, date_str: str) -> List[Dict[str, Any]]:
                    """Fallback regex extraction for Buson."""
                    trips = []

                    # Extract prices
                    price_pattern = r'R\$\s*([\d,]+\.?\d*)'
                    prices = re.findall(price_pattern, html)

                    # Extract times
                    time_pattern = r'(\d{1,2}:\d{2})'
                    times = re.findall(time_pattern, html)

                    # Match prices with times (rough pairing)
                    for i, price_str in enumerate(prices[:15]):
                        try:
                            price = float(price_str.replace(".", "").replace(",", "."))
                            # Find departure time (first time after price)
                            dep_match = re.search(rf'{re.escape(price_str)}.*?(\d{{1,2}}:\d{{2}})', html)
                            arr_match = re.search(rf'(\d{{1,2}}:\d{{2}}).*?{re.escape(price_str)}', html)

                            dep_time = dep_match.group(1) if dep_match else "06:00"
                            arr_time = arr_match.group(1) if arr_match else "14:00"

                            dep = datetime.strptime(f"{date_str} {dep_time}", "%Y-%m-%d %H:%M")
                            arr = datetime.strptime(f"{date_str} {arr_time}", "%Y-%m-%d %H:%M")

                            trips.append({
                                "departure": dep,
                                "arrival": arr,
                                "price_brl": price,
                                "bus_company": "Buson",
                            })
                        except (ValueError, IndexError):
                            continue

                    return trips

            self._hydra = _BusonHydra()
            await self._hydra.initialize()
        return self._hydra

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        origin_slug = origin.slug_buson or origin.slug_clickbus or origin.name.lower().replace(" ", "-")
        dest_slug = destination.slug_buson or destination.slug_clickbus or destination.name.lower().replace(" ", "-")
        return f"https://www.buson.com.br/bus/{origin_slug}/{dest_slug}"

    async def _search_async(self, origin: City, destination: City, travel_date: date) -> List[TripSegment]:
        """Async search implementation."""
        hydra = await self._get_hydra()

        try:
            trips_data = await asyncio.wait_for(
                hydra.search(origin.name, destination.name, travel_date.isoformat()),
                timeout=settings.scraping.timeout_seconds
            )
        except asyncio.TimeoutError:
            log.warning(f"Buson timeout for {origin.name} -> {destination.name}")
            return []
        except Exception as e:
            log.warning(f"Buson error: {e}")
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
                    bus_company=trip.get("bus_company", "Buson"),
                    source=self.source_name,
                ))
            except (ValueError, TypeError) as e:
                log.debug(f"Buson skip invalid trip: {e}")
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
