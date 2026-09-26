import os
import time
from pathlib import Path

from src.cache.sqlite_cache import ScraperCache
from src.core.models import TripSegment, City
from datetime import datetime, date


def make_trip():
    # minimal TripSegment instance for testing
    origin = City(id=1, name="A", state="ST", latitude=0.0, longitude=0.0, slug_clickbus=None, slug_buser=None, slug_flixbus=None, aliases=[])
    destination = City(id=2, name="B", state="ST", latitude=1.0, longitude=1.0, slug_clickbus=None, slug_buser=None, slug_flixbus=None, aliases=[])
    return TripSegment(
        origin_city=origin,
        destination_city=destination,
        departure=datetime.now(),
        arrival=datetime.now(),
        price_brl=10.0,
        bus_company="TestCo",
        source="test",
        duration_minutes=60,
        waiting_minutes=0,
        total_price=10.0,
    )


def test_cache_set_and_get(tmp_path):
    db_path = tmp_path / "test_cache.db"
    cache = ScraperCache(ttl_hours=1, db_path=db_path)
    trips = [make_trip()]
    cache.set("test", "A", "B", "2026-09-12", trips)
    retrieved = cache.get("test", "A", "B", "2026-09-12")
    assert retrieved is not None
    assert len(retrieved) == 1
    assert retrieved[0].price_brl == 10.0
    cache.close()


def test_cache_expiration(tmp_path):
    db_path = tmp_path / "test_cache.db"
    cache = ScraperCache(ttl_hours=0, db_path=db_path)  # immediate expiration
    trips = [make_trip()]
    cache.set("test", "A", "B", "2026-09-12", trips)
    # wait a bit to ensure timestamp passes TTL
    time.sleep(1)
    retrieved = cache.get("test", "A", "B", "2026-09-12")
    assert retrieved is None
    cache.close()
