"""Teste rápido (sem rede) do seed determinístico do e2e offline.

Semeia um SQLite em ``tmp_path`` (NUNCA o db real) e verifica:
* as entradas lidas de volta pelo ``ScraperCache`` (TTL 6h) existem para
  cada provider das rotas do teste browser, nas duas datas cobertas;
* os trechos passam em ``filter_valid_trips`` (preço >= 10);
* as pernas do hub top batem com a chave que a API consulta;
* dois seeds com a mesma data produzem linhas idênticas (determinismo).
"""
from datetime import date, timedelta
from pathlib import Path

from e2e_seed_cache import E2E_ROUTES, SCRAPER_CLASSES, api_travel_datetime, seed_e2e_cache
from src.cache.sqlite_cache import ScraperCache
from src.config import settings
from src.core.distance import CityRepository, filter_viable_hubs
from src.scrapers import ClickBusScraper

FIXED_DATE = date(2026, 3, 15)
_MIN_PRICE = 10.0  # mesmo piso de backend/main.filter_valid_trips


def _read_rows(db_path: Path) -> list[tuple]:
    """Linhas do seed sem o timestamp (timestamp é o momento da escrita)."""
    import sqlite3

    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT source, origin, destination, travel_date, data FROM cache ORDER BY source, origin, destination, travel_date"
        ).fetchall()
    finally:
        conn.close()


def test_seed_entries_readable_and_fresh(tmp_path: Path) -> None:
    db = tmp_path / "e2e_cache.db"
    inserted, path = seed_e2e_cache(db_path=db, travel_date=FIXED_DATE)
    assert path == db and inserted > 0

    repo = CityRepository()
    keyer = ClickBusScraper()
    cache = ScraperCache(settings.scraping.cache_ttl_hours, db_path=db)
    try:
        for day in (FIXED_DATE, FIXED_DATE + timedelta(days=1)):  # hoje + amanhã
            for origin_name, dest_name in E2E_ROUTES:
                origin = repo.resolve(origin_name)
                dest = repo.resolve(dest_name)
                assert origin and dest
                top_hub = filter_viable_hubs(origin, dest, repo.get_hub_cities())
                # Chave MESMA que a API consulta: date -> datetime.min.time()
                # (ver api_travel_datetime); _cache_key normaliza p/ "YYYY-MM-DD" (Q3/CR-2)
                key_date = api_travel_datetime(day)
                for cls in SCRAPER_CLASSES:
                    trips = cache.get(cls.source_name, *keyer._cache_key(origin, dest, key_date))
                    # leitura dentro do TTL + preços que sobrevivem ao filtro da API
                    assert trips and all(t.price_brl >= _MIN_PRICE for t in trips)
                    if top_hub:
                        # as pernas de HUB que a API consulta também existem
                        hub = top_hub[0]
                        assert cache.get(cls.source_name, *keyer._cache_key(origin, hub, key_date))
                        assert cache.get(cls.source_name, *keyer._cache_key(hub, dest, key_date))
    finally:
        cache.close()


def test_seed_is_deterministic(tmp_path: Path) -> None:
    db_a, db_b = tmp_path / "a.db", tmp_path / "b.db"
    seed_e2e_cache(db_path=db_a, travel_date=FIXED_DATE)
    seed_e2e_cache(db_path=db_b, travel_date=FIXED_DATE)
    assert _read_rows(db_a)
    assert _read_rows(db_a) == _read_rows(db_b)
