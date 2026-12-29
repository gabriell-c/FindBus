import asyncio
from unittest.mock import patch
from datetime import datetime, date, timedelta

from src.cache.sqlite_cache import ScraperCache
from src.scrapers.buser import BuserScraper
from src.core.models import TripSegment, City


def make_trip():
    # Campos reais do modelo: 60 min de duração via departure/arrival
    # (duration_minutes/waiting_minutes/total_price são computed fields).
    origin = City(id=1, name="A", state="ST", lat=0.0, lon=0.0, slug_clickbus=None, slug_buser=None, slug_flixbus=None, aliases=[])
    destination = City(id=2, name="B", state="ST", lat=1.0, lon=1.0, slug_clickbus=None, slug_buser=None, slug_flixbus=None, aliases=[])
    departure = datetime(2026, 9, 13, 8, 0)
    return TripSegment(
        origin_city=origin,
        destination_city=destination,
        departure=departure,
        arrival=departure + timedelta(minutes=60),
        price_brl=10.0,
        bus_company="TestCo",
        source="buser",
    )


async def async_test_cache_integration(tmp_path, monkeypatch):
    # Use a fresh cache for the test
    test_db = tmp_path / "integration_cache.db"
    test_cache = ScraperCache(ttl_hours=1, db_path=test_db)
    # Substitui o cache global usado por BaseScraper; monkeypatch restaura o
    # original ao final do teste (antes da conexão ser fechada, ver finally).
    import src.cache.sqlite_cache as cache_module
    monkeypatch.setattr(cache_module, "cache", test_cache)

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
    try:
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
            assert trips2[0].duration_minutes == 60.0
    finally:
        # Fecha a conexão do cache de teste; o monkeypatch restaura o cache
        # global original no teardown (antes que o tmp_path seja apagado).
        test_cache.close()


def test_cache_integration(tmp_path, monkeypatch):
    return asyncio.run(async_test_cache_integration(tmp_path, monkeypatch))
