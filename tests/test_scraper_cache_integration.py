import asyncio
import os
from pathlib import Path
from unittest.mock import patch
from datetime import datetime, date, timedelta

from src.cache.sqlite_cache import ScraperCache, cache as global_cache
from src.scrapers.buser import BuserScraper
from src.core.models import TripSegment, City


def make_trip():
    origin = City(id=1, name="A", state="ST", lat=0.0, lon=0.0, slug_clickbus=None, slug_buser=None, slug_flixbus=None, aliases=[])
    destination = City(id=2, name="B", state="ST", lat=1.0, lon=1.0, slug_clickbus=None, slug_buser=None, slug_flixbus=None, aliases=[])
    return TripSegment(
        origin_city=origin,
        destination_city=destination,
        departure=datetime.now(),
        arrival=datetime.now(),
        price_brl=10.0,
        bus_company="TestCo",
        source="buser",
        duration_minutes=60,
        waiting_minutes=0,
        total_price=10.0,
    )


async def async_test_cache_integration(tmp_path):
    # Use a fresh cache for the test
    test_db = tmp_path / "integration_cache.db"
    test_cache = ScraperCache(ttl_hours=1, db_path=test_db)
    # Replace the global cache used by BaseScraper
    import src.cache.sqlite_cache as cache_module
    cache_module.cache = test_cache

    origin = City(id=1, name="Ribeirao Preto", state="SP", lat=0.0, lon=0.0, slug_clickbus=None, slug_buser="ribeirao-preto", slug_flixbus=None, aliases=[])
    destination = City(id=2, name="Curitiba", state="PR", lat=1.0, lon=1.0, slug_clickbus=None, slug_buser="curitiba", slug_flixbus=None, aliases=[])
    travel_date = date.today() + timedelta(days=1)

    # Counter to verify how many times the underlying _search is called
    call_counter = {"count": 0}

    async def fake_search(self, origin, destination, travel_date):
        call_counter["count"] += 1
        return [make_trip()]

    scraper = BuserScraper()
    # Patch the concrete scraper's _search method
    with patch.object(BuserScraper, "_search", fake_search):
        # First call should miss cache and invoke fake_search
        trips1 = await scraper.search(origin, destination, travel_date)
        assert call_counter["count"] == 1
        assert len(trips1) == 1
        # Second call should hit cache and NOT invoke fake_search again
        trips2 = await scraper.search(origin, destination, travel_date)
        assert call_counter["count"] == 1  # unchanged
        assert len(trips2) == 1
        # Ensure the data returned is the same object values
        assert trips2[0].price_brl == trips1[0].price_brl

    # Clean up
    test_cache.close()


def test_cache_integration(tmp_path):
    return asyncio.run(async_test_cache_integration(tmp_path))
