"""T10 — passageiros na busca (mudança 100% ADITIVA):

- ``BaseScraper``: a chave de cache (SQLite + price_history) ganha o sufixo
  ``_p{N}`` na data APENAS com N>1 — a chave default (1 passageiro) continua
  byte-idêntica à antiga, linhas velhas seguem válidas;
- BFFs que já aceitam o parâmetro (buson/busbud/deonibus/flixbus) repassam
  ``self.passengers`` no fetch (as demais fontes — blablacar/clickbus/buser/
  queropassagem — seguem buscando p/ 1 passageiro, BFF sem o parâmetro);
- backend: ``SearchRequest.passengers`` (1..9, default 1) define a instância
  do scraper + separa a chave do cache em memória (HIT de 2 pax não vaza
  para busca de 1 pax e vice-versa).
"""
from __future__ import annotations

from datetime import date, datetime
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from src.cache import sqlite_cache as cache_module
from src.cache.sqlite_cache import ScraperCache
from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.scrapers.busbud import BusBudScraper
from src.scrapers.buson import BusonScraper
from src.scrapers.deonibus import DeOnibusScraper
from src.scrapers.flixbus import FlixBusScraper
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch
from tests.camoufox_mocks import FakeSession

# Amostras parseáveis (mesmas dos testes de BFF — zero rede):
from tests.test_busbud_bff import BUSBU_NAPI_SAMPLE
from tests.test_buson_bff import BUSON_NAPI_SAMPLE
from tests.test_deonibus_bff import SAMPLE_BFF as DEONIBUS_BFF_SAMPLE
from tests.test_flixbus_bff import FLIXBUS_BFF_SAMPLE, make_city as make_flixbus_city


def _make_city(name: str, state: str, slug_clickbus: str | None = None) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        lat=-23.5,
        lon=-46.6,
        slug_clickbus=slug_clickbus,
        aliases=[],
    )


_SP = _make_city("São Paulo", "SP", "sao-paulo-sp")
_RJ = _make_city("Rio de Janeiro", "RJ", "rio-de-janeiro-rj")
_DATE = date(2026, 9, 20)


class _ProbePaxScraper(BaseScraper):
    """Scraper mínimo (dados injetados) p/ exercitar a chave de cache do
    BaseScraper sem tocar BFF/browser — MESMO padrão do teste T7."""

    source_name = "probe_pax"

    def __init__(self) -> None:
        self.trips: list[TripSegment] = []

    async def _search(self, origin, destination, travel_date):
        return list(self.trips)

    def _build_search_url(self, origin, destination, travel_date) -> str:
        return ""


def _probe_trips(prices: list[float]) -> list[TripSegment]:
    departure = datetime(2026, 9, 20, 8, 0)
    return [
        TripSegment(
            origin_city=_SP, destination_city=_RJ,
            departure=departure, arrival=departure,
            price_brl=p, bus_company="Guaíra", source="probe_pax",
        )
        for p in prices
    ]


# ======================================================================
# Chave de cache (aditiva: sufixo _p{N} só com N>1)
# ======================================================================


def test_default_cache_key_is_byte_identical_to_the_old_one():
    """1 passageiro (default) → chave exata de antes; linhas antigas do
    cache/price_history continuam válidas."""
    scraper = _ProbePaxScraper()
    assert scraper.passengers == 1
    assert scraper._cache_key(_SP, _RJ, _DATE) == ("sao-paulo-sp", "rio-de-janeiro-rj", "2026-09-20")


def test_cache_key_gains_pax_suffix_only_above_one():
    scraper = _ProbePaxScraper()
    scraper.passengers = 2
    assert scraper._cache_key(_SP, _RJ, _DATE) == ("sao-paulo-sp", "rio-de-janeiro-rj", "2026-09-20_p2")
    scraper.passengers = 3
    assert scraper._cache_key(_SP, _RJ, _DATE) == ("sao-paulo-sp", "rio-de-janeiro-rj", "2026-09-20_p3")
    # voltando ao default, a chave antiga volta a valer:
    scraper.passengers = 1
    assert scraper._cache_key(_SP, _RJ, _DATE) == ("sao-paulo-sp", "rio-de-janeiro-rj", "2026-09-20")


def test_sqlite_cache_isolated_per_passenger_count(tmp_path, monkeypatch):
    """Cache SQLite: busca de 1 pax e de 2 pax caem em linhas DISTINTAS
    (sufixo _p2) — uma não serve a outra; as séries do price_history
    também ficam separadas."""
    import asyncio

    db = tmp_path / "pax.db"
    cache = ScraperCache(24, db_path=db)
    monkeypatch.setattr(cache_module, "cache", cache)
    try:
        scraper = _ProbePaxScraper()
        # 1 pax (default):
        scraper.trips = _probe_trips([100.0])
        got = asyncio.run(scraper.search(_SP, _RJ, _DATE))
        assert [t.price_brl for t in got] == [100.0]
        # 2 pax: mesmo dia/perna → chave _p2 (miss → coleta separada)
        scraper.passengers = 2
        scraper.trips = _probe_trips([180.0, 190.0])
        got2 = asyncio.run(scraper.search(_SP, _RJ, _DATE))
        assert [t.price_brl for t in got2] == [180.0, 190.0]
        # as DUAS linhas coexistem no cache (default intacta + _p2):
        rows = [r[0] for r in cache.conn.execute("SELECT travel_date FROM cache ORDER BY travel_date")]
        assert rows == ["2026-09-20", "2026-09-20_p2"]
        # leitura de volta por passageiro (cada um pega a sua linha):
        default = asyncio.run(_ProbePaxScraper().search(_SP, _RJ, _DATE))
        assert [t.price_brl for t in default] == [100.0]
        p2 = asyncio.run(scraper.search(_SP, _RJ, _DATE))
        assert [t.price_brl for t in p2] == [180.0, 190.0]
        # price_history: as séries ficam separadas pelo sufixo da data —
        # a leitura de 1 pax (chave sem sufixo) NÃO enxerga a linha de 2 pax
        series_default = cache.price_history_since("sao-paulo-sp", "rio-de-janeiro-rj", 0.0)
        assert [r["travel_date"] for r in series_default] == ["2026-09-20", "2026-09-20_p2"]
        by_date = {r["travel_date"]: r for r in series_default}
        assert by_date["2026-09-20"]["min_price_brl"] == 100.0      # série de 1 pax
        assert by_date["2026-09-20_p2"]["min_price_brl"] == 180.0   # série de 2 pax
    finally:
        cache.close()


# ======================================================================
# Repasse do BFF (as 4 BFFs que aceitam o parâmetro)
# ======================================================================


def _assert_bff_received_passengers(scraper, origin, destination, sample, fake_name: str) -> None:
    """Padrão comum: BFF mockada captura o kwarg; o parse REAL roda sobre a
    amostra (só o fetch vira fake) — e o browser NÃO abre (BFF ok)."""
    captured: dict = {}

    def _fake_fetch(captured_origin, captured_destination, captured_date,
                    passengers: int = 1, proxies=None) -> dict:
        captured["passengers"] = passengers
        return sample

    session = FakeSession()
    with patch.object(_stealth_orch, "begin_search", return_value=session), \
         patch.object(_stealth_orch, "retry_direct", return_value=None), \
         patch(fake_name, side_effect=_fake_fetch), \
         patch(f"src.scrapers.{fake_name.split('.')[-2]}.Camoufox") as camoufox:
        trips = scraper._search_sync(origin, destination, date(2027, 1, 8))
    assert trips, "a amostra deve parsear (parse real, fetch fake)"
    assert captured["passengers"] == 2, "o BFF não recebeu o repasse de passengers"
    camoufox.assert_not_called()


def test_buson_bff_receives_passengers():
    scraper = BusonScraper()
    scraper.passengers = 2
    _assert_bff_received_passengers(
        scraper, _make_city("São Paulo", "SP"), _make_city("Rio de Janeiro", "RJ"),
        BUSON_NAPI_SAMPLE, "src.scrapers.buson.fetch_buson_bff",
    )


def test_busbud_bff_receives_passengers():
    scraper = BusBudScraper()
    scraper.passengers = 2
    _assert_bff_received_passengers(
        scraper, _make_city("São Paulo", "SP"), _make_city("Rio de Janeiro", "RJ"),
        BUSBU_NAPI_SAMPLE, "src.scrapers.busbud.fetch_busbud_bff",
    )


def test_deonibus_bff_receives_passengers():
    scraper = DeOnibusScraper()
    scraper.passengers = 2
    _assert_bff_received_passengers(
        scraper, _make_city("São Paulo", "SP"), _make_city("Curitiba", "PR"),
        DEONIBUS_BFF_SAMPLE, "src.scrapers.deonibus.fetch_deonibus_bff",
    )


def test_flixbus_bff_receives_passengers():
    scraper = FlixBusScraper()
    scraper.passengers = 2
    _assert_bff_received_passengers(
        scraper, make_flixbus_city("São Paulo", "SP", "sao-paulo-sp"),
        make_flixbus_city("Rio de Janeiro", "RJ", "rio-de-janeiro-rj"),
        FLIXBUS_BFF_SAMPLE, "src.scrapers.flixbus.fetch_flixbus_bff",
    )


def test_bff_receives_default_one_when_unset():
    """Sem o backend definir passengers, o repasse é 1 (comportamento antigo
    exato — o default do parâmetro no fetch)."""
    scraper = BusonScraper()
    assert scraper.passengers == 1
    captured: dict = {}

    def _fake_fetch(origin, destination, travel_date, passengers: int = 1, proxies=None):
        captured["passengers"] = passengers
        return BUSON_NAPI_SAMPLE

    session = FakeSession()
    with patch.object(_stealth_orch, "begin_search", return_value=session), \
         patch.object(_stealth_orch, "retry_direct", return_value=None), \
         patch("src.scrapers.buson.fetch_buson_bff", side_effect=_fake_fetch), \
         patch("src.scrapers.buson.Camoufox"):
        scraper._search_sync(_make_city("São Paulo", "SP"), _make_city("Rio de Janeiro", "RJ"),
                             date(2027, 1, 8))
    assert captured["passengers"] == 1


# ======================================================================
# Backend: SearchRequest.passengers (1..9) + separação das chaves em memória
# ======================================================================


def _backend_city_fixtures():
    from backend.main import city_repo
    return city_repo.resolve("São Paulo"), city_repo.resolve("Rio de Janeiro")


def test_search_request_validates_passengers_range():
    from pydantic import ValidationError
    from backend.main import SearchRequest
    assert SearchRequest(origin="SP", destination="RJ", date="2026-09-20").passengers == 1
    assert SearchRequest(origin="SP", destination="RJ", date="2026-09-20",
                        passengers=9).passengers == 9
    with pytest.raises(ValidationError):
        SearchRequest(origin="SP", destination="RJ", date="2026-09-20", passengers=0)
    with pytest.raises(ValidationError):
        SearchRequest(origin="SP", destination="RJ", date="2026-09-20", passengers=10)


def test_in_memory_cache_keys_are_separated_per_passenger():
    """A chave do cache em memória ganha o sufixo _p{N} só com >1 — a
    default (1 pax) continua a string exata de sempre."""
    from backend import main

    base = main._cache_key("São Paulo", "Rio de Janeiro", "2026-09-20")
    assert base == "são-paulo|rio-de-janeiro|2026-09-20|all"  # default intacto (byte-idêntico ao antigo)
    p2 = main._cache_key("São Paulo", "Rio de Janeiro", "2026-09-20", None, 2)
    p3 = main._cache_key("São Paulo", "Rio de Janeiro", "2026-09-20", None, 3)
    assert p2.endswith("|all") and "_p2|" in p2
    assert p3.endswith("|all") and "_p3|" in p3
    assert p2 != p3


def test_post_search_threads_passengers_to_scrapers_and_cache(client, monkeypatch):
    """POST /api/search com passengers=2: o scraper INSTÂNCIA recebe
    passengers=2 e o cache em memória separa (HIT de 2 pax não vaza p/
    busca de 1 pax e vice-versa — cada total tem a sua chave)."""
    import backend.main as main

    seen: list[tuple[str, int]] = []

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=None, retries=None):
        pax = getattr(scraper, "passengers", 1)
        seen.append((scraper.source_name, pax))
        departure = datetime(2026, 9, 20, 8, 0)
        return [
            TripSegment(
                origin_city=origin_city, destination_city=dest_city,
                departure=departure, arrival=departure,
                price_brl=100.0 * pax, bus_company="Guaíra", source=scraper.source_name,
            )
        ]

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(main.city_repo, "get_hub_cities", lambda: [])
    main._results_cache.clear()

    def post(payload: dict) -> dict:
        r = client.post("/api/search", json=payload)
        assert r.status_code == 200
        return r.json()

    # 1 pax (default): preço unitário 100
    r1 = post({"origin": "São Paulo", "destination": "Rio de Janeiro", "date": "2026-09-20"})
    assert all(p == 1 for _n, p in seen)
    assert r1["routes"][0]["price_brl"] == 100.0
    # 2 pax: chave de cache separada (_p2) → MISS → re-coleta (fake 200)
    seen.clear()
    r2 = post({"origin": "São Paulo", "destination": "Rio de Janeiro", "date": "2026-09-20", "passengers": 2})
    assert all(p == 2 for _n, p in seen)
    assert r2["routes"][0]["price_brl"] == 200.0
    # 1 pax de novo: HITS a entrada de 1 pax (o cache NÃO foi limpo —
    # se as chaves se misturaram, haveria safe_search novo aqui)
    seen.clear()
    r3 = post({"origin": "São Paulo", "destination": "Rio de Janeiro", "date": "2026-09-20"})
    assert not seen, "a busca de 1 pax deve ter acertado a entrada de 1 pax, não re-scrapado"
    assert r3["routes"][0]["price_brl"] == 100.0
    main._results_cache.clear()


def test_stream_accepts_passengers_additive_param(client, monkeypatch):
    """GET /api/search/stream: param opcional (ausente = 1, contrato antigo
    intacto); presente o repasse segue igual ao POST."""
    import backend.main as main

    captured: dict = {}

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=None, retries=None):
        captured["passengers"] = getattr(scraper, "passengers", 1)
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(main.city_repo, "get_hub_cities", lambda: [])
    main._results_cache.clear()

    # sem o param → default 1 (o pipeline antigo, byte por byte)
    resp = client.get("/api/search/stream",
                     params={"origin": "São Paulo", "destination": "Rio de Janeiro",
                            "date": "2026-09-20"})
    assert resp.status_code == 200
    assert captured["passengers"] == 1

    main._results_cache.clear()
    # com o param → repassado (aditivo)
    captured.clear()
    resp = client.get("/api/search/stream",
                     params={"origin": "São Paulo", "destination": "Rio de Janeiro",
                            "date": "2026-09-20", "passengers": 4})
    assert resp.status_code == 200
    assert captured["passengers"] == 4


@pytest.fixture
def client():
    from backend.main import app
    return TestClient(app)
