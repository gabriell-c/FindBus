import json
import time
from datetime import datetime, timedelta

from src.cache.sqlite_cache import ScraperCache
from src.core.models import TripSegment, City


def make_trip():
    # TripSegment com campos reais: 60 min de duração via departure/arrival
    # (duration_minutes é computed field — não se "passa" via kwarg).
    origin = City(id=1, name="A", state="ST", latitude=0.0, longitude=0.0, slug_clickbus=None, slug_buser=None, slug_flixbus=None, aliases=[])
    destination = City(id=2, name="B", state="ST", latitude=1.0, longitude=1.0, slug_clickbus=None, slug_buser=None, slug_flixbus=None, aliases=[])
    departure = datetime(2026, 9, 12, 8, 0)
    return TripSegment(
        origin_city=origin,
        destination_city=destination,
        departure=departure,
        arrival=departure + timedelta(minutes=60),
        price_brl=10.0,
        bus_company="TestCo",
        source="test",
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
    # O "60 min" agora existe de verdade: veio de departure/arrival reais.
    assert retrieved[0].duration_minutes == 60.0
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


def test_cache_get_drops_corrupted_row(tmp_path):
    """Linha corrompida (registro fora do schema) vira miss parcial: get devolve []."""
    db_path = tmp_path / "corrupt_cache.db"
    cache = ScraperCache(ttl_hours=1, db_path=db_path)
    cache.set("test", "A", "B", "2026-09-12", [make_trip()])
    # Corrói a linha gravada direto no SQLite (simula schema antigo/corrupta).
    cache.conn.execute(
        "UPDATE cache SET data = ? WHERE source = ?",
        ('[{"corrupted": true}]', "test"),
    )
    cache.conn.commit()
    retrieved = cache.get("test", "A", "B", "2026-09-12")
    assert retrieved == []
    cache.close()


def test_cache_get_keeps_valid_and_drops_corrupted_records(tmp_path):
    """Registro ruim no meio da lista é descartado; os válidos voltam."""
    db_path = tmp_path / "mixed_cache.db"
    cache = ScraperCache(ttl_hours=1, db_path=db_path)
    trips = [make_trip(), make_trip()]
    cache.set("test", "A", "B", "2026-09-12", trips)
    row = cache.conn.execute(
        "SELECT data FROM cache WHERE source = ?", ("test",)
    ).fetchone()
    dicts = json.loads(row[0])
    dicts.append({"corrupted": True})
    cache.conn.execute(
        "UPDATE cache SET data = ? WHERE source = ?",
        (json.dumps(dicts), "test"),
    )
    cache.conn.commit()
    retrieved = cache.get("test", "A", "B", "2026-09-12")
    assert len(retrieved) == 2
    assert all(seg.price_brl == 10.0 for seg in retrieved)
    cache.close()
