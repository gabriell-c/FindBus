"""Testes rápidos (sem rede) da onda de fix do backend (Q1-Q7).

Cobre: re-filtro de providers no cache HIT (Q1/BUG-1), mensagem genérica no
catch-all (Q2/BE-1), chave de cache date vs datetime (Q3/CR-2), limite do
fan-out de hubs com cache frio (Q5/PF-2), paralelismo das fontes diretas sob
``scraping.parallel_sources`` (Q6/PF-1) e normalização/validação de
``providers`` na entrada (Q7/BUG-6+BE-7).

O pipeline roda de verdade via TestClient; ``safe_search`` e o cache de
scrapers (``has_fresh_entries``) são mockados — zero rede, zero navegador.
"""
import asyncio
import time
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.main import app, city_repo
from src.cache import sqlite_cache as cache_module
from src.cache.sqlite_cache import ScraperCache
from src.core.distance import filter_viable_hubs
from src.core.models import City, TripSegment
from src.scrapers import ClickBusScraper

ORIGIN = "São Paulo"
DESTINATION = "Rio de Janeiro"
DATE = "2026-09-20"


def _make_trip(from_city, to_city, hour, minute, price, source, company) -> TripSegment:
    departure = datetime(2026, 9, 20, hour, minute)
    arrival = departure + timedelta(minutes=90)
    return TripSegment(
        origin_city=from_city,
        destination_city=to_city,
        departure=departure,
        arrival=arrival,
        price_brl=price,
        bus_company=company,
        source=source,
        booking_url=f"https://exemplo.com.br/reserva-{source}",
    )


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clean_results_cache():
    main._results_cache.clear()
    yield
    main._results_cache.clear()


@pytest.fixture
def _cold_scraper_cache(monkeypatch):
    """Padrão: 'nenhuma perna de hub em cache' — decisão de fan-out determinística."""
    monkeypatch.setattr(cache_module.cache, "has_fresh_entries", lambda *a, **k: False)


@pytest.fixture
def hubs():
    """Premissa dos testes de fan-out: SP -> RJ tem 4 hubs viáveis."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    found = filter_viable_hubs(sp, rj, city_repo.get_hub_cities())
    assert len(found) == 4, f"esperado 4 hubs viáveis SP->RJ, achado {len(found)}"
    return found


@pytest.fixture
def mocked_search(monkeypatch, _cold_scraper_cache, hubs):
    """Mocka safe_search: diretos SP->RJ (clickbus/buser) + pernas O->H e
    H->D para cada hub viável. Diretas: 150.00 (clickbus 08:00) e 99.90
    (buser 21:00); pernas de hub: 30.00 cada (08:00->09:30 e 11:00->12:30,
    espera de conexão 90 min — dentro da janela 45/240) → combinadas a 60.00,
    mais baratas que a direta mais cara (economia 39.90 >= min_savings_brl)."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    calls: list[tuple[str, str]] = []
    direct = {
        "clickbus": [_make_trip(sp, rj, 8, 0, 150.0, "clickbus", "Guaíra")],
        "buser": [_make_trip(sp, rj, 21, 0, 99.9, "buser", "1001")],
    }
    leg1 = {
        "clickbus": lambda h: _make_trip(sp, h, 8, 0, 30.0, "clickbus", "Guaíra"),
        "buser": lambda h: _make_trip(sp, h, 8, 0, 30.0, "buser", "1001"),
    }
    leg2 = {
        "clickbus": lambda h: _make_trip(h, rj, 11, 0, 30.0, "clickbus", "Guaíra"),
        "buser": lambda h: _make_trip(h, rj, 11, 0, 30.0, "buser", "1001"),
    }
    by_hub = {h.name: h for h in hubs}

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date, timeout=45.0, retries=2):
        calls.append((origin_city.name, dest_city.name))
        src = scraper.source_name
        if origin_city.name == ORIGIN and dest_city.name == DESTINATION:
            return list(direct.get(src, []))
        if origin_city.name == ORIGIN and dest_city.name in by_hub:
            factory = leg1.get(src)
            return [factory(dest_city)] if factory else []
        if dest_city.name == DESTINATION and origin_city.name in by_hub:
            factory = leg2.get(src)
            return [factory(origin_city)] if factory else []
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    return calls


# ---------------------------------------------------------------- Q1/BUG-1


def test_q1_combined_route_survives_cache_hit(client, mocked_search):
    """Busca com filtro de providers (MISS) + repetição em cache quente (HIT):
    a rota combinada de source misto 'clickbus / buser' tem que permanecer."""
    payload = {"origin": ORIGIN, "destination": DESTINATION, "date": DATE,
               "providers": ["clickbus", "buser"]}
    r1 = client.post("/api/search", params={"pageSize": 100}, json=payload)
    assert r1.status_code == 200
    d1 = r1.json()
    combined1 = [r for r in d1["routes"] if r["type"] == "combined"]
    # O caso que era descartado no re-filtro: source composto
    assert any(r["source"] == "clickbus / buser" for r in combined1)

    calls_before = len(mocked_search)
    r2 = client.post("/api/search", params={"pageSize": 100}, json=payload)
    assert r2.status_code == 200
    assert len(mocked_search) == calls_before  # HIT — nenhum re-scrape
    combined2 = [r for r in r2.json()["routes"] if r["type"] == "combined"]
    # Antes da correção, o re-filtro 'source in allowed' descartava TODAS estas
    assert combined2
    assert {r["source"] for r in combined2} == {r["source"] for r in combined1}


def test_q1_single_provider_combined_survives_hit(client, mocked_search):
    payload = {"origin": ORIGIN, "destination": DESTINATION, "date": DATE,
               "providers": ["clickbus"]}
    r1 = client.post("/api/search", params={"pageSize": 100}, json=payload)
    assert r1.status_code == 200
    combined1 = [r for r in r1.json()["routes"] if r["type"] == "combined"]
    assert combined1 and all(r["source"] == "clickbus / clickbus" for r in combined1)

    calls_before = len(mocked_search)
    r2 = client.post("/api/search", params={"pageSize": 100}, json=payload)
    assert len(mocked_search) == calls_before
    combined2 = [r for r in r2.json()["routes"] if r["type"] == "combined"]
    assert combined2 == combined1


# ---------------------------------------------------------------- Q2/BE-1


def test_q2_catch_all_returns_generic_message(client, monkeypatch):
    """Exceção inespereada não pode vazar str(e) (paths locais/SQL) ao cliente."""
    async def boom(*args, **kwargs):
        raise RuntimeError("C:\\segredo\\data\\scraper_cache.db — tabela cache")

    monkeypatch.setattr(main, "_execute_search", boom)
    resp = client.post("/api/search", params={"pageSize": 100},
                       json={"origin": ORIGIN, "destination": DESTINATION, "date": DATE})
    data = resp.json()
    assert resp.status_code == 200  # contrato preservado (webapp consome a chave 'error')
    assert data["error"] == "Falha interna na busca. Tente novamente."
    assert "segredo" not in data["error"]


# ---------------------------------------------------------------- Q3/CR-2


def test_q3_scraper_cache_key_date_vs_datetime():
    """date, datetime (midnight) e str canônica geram a MESMA chave de cache."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    keyer = ClickBusScraper()  # _cache_key é o mesmo em todos os scrapers
    key_date = keyer._cache_key(sp, rj, date(2026, 7, 1))
    key_datetime = keyer._cache_key(sp, rj, datetime(2026, 7, 1))
    key_str = keyer._cache_key(sp, rj, "2026-07-01")
    assert key_date == key_datetime == key_str
    assert key_datetime[2] == "2026-07-01"  # um único isoformat, sem "T00:00:00"


def test_q3_endpoint_normalizes_date_for_cache_key(client, mocked_search):
    """'2026-9-20' e '2026-09-20' caem na MESMA entrada de cache em memória."""
    payload = {"origin": ORIGIN, "destination": DESTINATION}
    r1 = client.post("/api/search", params={"pageSize": 100},
                     json={**payload, "date": "2026-9-20"})
    assert r1.status_code == 200
    calls_before = len(mocked_search)
    r2 = client.post("/api/search", params={"pageSize": 100},
                     json={**payload, "date": "2026-09-20"})
    assert len(mocked_search) == calls_before  # HIT — chave normalizada
    assert r1.json()["total"] == r2.json()["total"]


# ---------------------------------------------------------------- Q5/PF-2


def test_q5_cold_cache_limits_hub_fanout_to_two(_cold_scraper_cache, hubs):
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    chosen = main._pick_hubs(list(hubs), sp, rj, date(2026, 9, 20), ClickBusScraper())
    assert [h.name for h in chosen] == [hubs[0].name, hubs[1].name]


def test_q5_warm_cache_keeps_all_hubs(monkeypatch, hubs):
    monkeypatch.setattr(cache_module.cache, "has_fresh_entries", lambda *a, **k: True)
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    chosen = main._pick_hubs(list(hubs), sp, rj, date(2026, 9, 20), ClickBusScraper())
    assert [h.name for h in chosen] == [h.name for h in hubs]


def test_q5_execute_search_cold_calls_two_hubs(mocked_search, hubs):
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    routes = asyncio.run(
        main._execute_search(sp, rj, DATE, date(2026, 9, 20), "price", None, None)
    )
    hubs_called = {d for o, d in mocked_search if o == ORIGIN and d != DESTINATION}
    assert hubs_called == {hubs[0].name, hubs[1].name}
    # as rotas combinadas dos 2 hubs frios continuam presentes
    assert any(r["type"] == "combined" for r in routes)


def test_q5_has_fresh_entries_sql(tmp_path):
    cache = ScraperCache(24, db_path=tmp_path / "cache.db")
    try:
        sp = City(name="SP", state="SP", lat=-23.5, lon=-46.6)
        hub = City(name="Taubaté", state="SP", lat=-23.1, lon=-46.1)
        seg = TripSegment(
            origin_city=sp, destination_city=hub,
            departure=datetime(2026, 9, 20, 8), arrival=datetime(2026, 9, 20, 9, 30),
            price_brl=30.0, bus_company="Guaíra", source="clickbus",
        )
        assert cache.has_fresh_entries("sp-sp", "taubate-sp", DATE) is False
        cache.set("clickbus", "sp-sp", "taubate-sp", DATE, [seg])
        assert cache.has_fresh_entries("sp-sp", "taubate-sp", DATE) is True
        assert cache.has_fresh_entries("sp-sp", "taubate-sp", "1999-01-01") is False
        # linha expirada (fora do TTL) não conta como fresca
        cache.conn.execute("UPDATE cache SET timestamp = ?", (int(time.time()) - 99 * 86400,))
        cache.conn.commit()
        assert cache.has_fresh_entries("sp-sp", "taubate-sp", DATE) is False
    finally:
        cache.close()


# ---------------------------------------------------------------- Q6/PF-1


class _FakeScraper:
    def __init__(self, name: str):
        self.source_name = name

    async def search(self, origin, destination, travel_date):
        return []


def _run_execute_search(monkeypatch, parallel: bool):
    """Roda _execute_search com 6 fontes fake e devolve o pico de overlap."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    state = {"in_flight": 0, "max_in_flight": 0}

    async def tracking_safe_search(scraper, origin_city, dest_city, travel_date,
                                   timeout=45.0, retries=2):
        state["in_flight"] += 1
        state["max_in_flight"] = max(state["max_in_flight"], state["in_flight"])
        await asyncio.sleep(0.02)
        state["in_flight"] -= 1
        return []

    monkeypatch.setattr(main, "safe_search", tracking_safe_search)
    monkeypatch.setattr(
        main, "get_enabled_scrapers",
        lambda providers_filter=None: [(f"src{i}", _FakeScraper(f"src{i}")) for i in range(6)],
    )
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])  # fase de hubs: nada
    monkeypatch.setattr(cache_module.cache, "has_fresh_entries", lambda *a, **k: False)
    monkeypatch.setattr(main.settings.scraping, "parallel_sources", parallel)
    asyncio.run(main._execute_search(sp, rj, DATE, date(2026, 9, 20), "price", None, None))
    return state


def test_q6_parallel_mode_runs_sources_concurrently(monkeypatch):
    state = _run_execute_search(monkeypatch, parallel=True)
    assert state["max_in_flight"] == 6  # as 6 fontes simultâneas


def test_q6_sequential_mode_is_rollback(monkeypatch):
    state = _run_execute_search(monkeypatch, parallel=False)
    assert state["max_in_flight"] == 1  # rollback: uma por vez, como antes


# ---------------------------------------------------------------- Q7/BUG-6


def test_q7_case_normalized_providers_share_cache(client, mocked_search):
    base = {"origin": ORIGIN, "destination": DESTINATION, "date": DATE}
    r1 = client.post("/api/search", params={"pageSize": 100},
                     json={**base, "providers": ["ClickBus"]})
    assert r1.status_code == 200
    assert r1.json()["total"] > 0
    calls_before = len(mocked_search)
    r2 = client.post("/api/search", params={"pageSize": 100},
                     json={**base, "providers": ["clickbus"]})
    assert r2.status_code == 200
    assert len(mocked_search) == calls_before  # mesma chave normalizada -> HIT
    # Os dicts do cache (raw) carregam chaves extras (origin_city/bus_type —
    # ver CR-4), então compara-se os campos contratuais, não o dict inteiro.
    def contract(routes):
        return [(r["type"], r["source"], r["departure"], r["price_brl"]) for r in routes]

    assert contract(r1.json()["routes"]) == contract(r2.json()["routes"])


def test_q7_unknown_provider_returns_explicit_error(client):
    resp = client.post("/api/search", params={"pageSize": 100},
                       json={"origin": ORIGIN, "destination": DESTINATION, "date": DATE,
                             "providers": ["nubus"]})
    data = resp.json()
    assert resp.status_code == 200
    assert "nubus" in data["error"]
    assert "Suportados" in data["error"]


def test_q7_disabled_provider_returns_explicit_error(client):
    if main.get_enabled_scrapers(["queropassagem"]):
        pytest.skip("queropassagem foi reativada em config/default_settings.yaml")
    resp = client.post("/api/search", params={"pageSize": 100},
                       json={"origin": ORIGIN, "destination": DESTINATION, "date": DATE,
                             "providers": ["queropassagem"]})
    data = resp.json()
    assert "queropassagem" in data["error"]
    assert "habilitado" in data["error"]
