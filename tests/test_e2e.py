"""E2E da API via TestClient, SEM rede: ``safe_search`` é mockado e o pipeline
inteiro (cache + dedupe P35 + sort P07 + paginação + return_date P06 + CORS P05)
roda de verdade. O teste de rede real continua em tests/test_api_search.py
(marker ``integration``)."""
import asyncio
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.main import app, city_repo
from src.cache import sqlite_cache as cache_module
from src.core.distance import filter_viable_hubs
from src.core.models import TripSegment

ORIGIN = "São Paulo"
DESTINATION = "Rio de Janeiro"
DATE = "2026-09-20"
RETURN_DATE = "2026-09-27"


def _make_trip(from_city, to_city, hour, minute, price, source, company):
    departure = datetime(2026, 9, 20, hour, minute)
    arrival = departure + timedelta(hours=4)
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
def _clean_cache():
    main._results_cache.clear()
    yield
    main._results_cache.clear()


@pytest.fixture
def mocked_search(monkeypatch):
    """Mocka safe_search: SP->RJ devolve 4 trechos (par idêntico p/ P35);
    RJ->SP devolve 2; trechos de hub, nada. ``calls`` registra cada chamada."""
    calls: list[tuple[str, str]] = []
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    # cada scraper devolve SÓ os trechos do seu provider (como na vida real)
    out_trips = {
        "clickbus": [
            _make_trip(sp, rj, 8, 0, 150.0, "clickbus", "Guaíra"),
            _make_trip(sp, rj, 10, 30, 120.5, "clickbus", "Guaíra"),
        ],
        "buser": [
            _make_trip(sp, rj, 8, 0, 150.0, "buser", "Guaíra"),  # idêntica à do clickbus (P35)
            _make_trip(sp, rj, 21, 0, 99.9, "buser", "1001"),
        ],
    }
    back_trips = {
        "clickbus": [
            _make_trip(rj, sp, 7, 0, 130.0, "clickbus", "Guaíra"),
        ],
        "buser": [
            _make_trip(rj, sp, 19, 0, 110.0, "buser", "1001"),
        ],
    }

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date, timeout=45.0, retries=2):
        calls.append((origin_city.name, dest_city.name))
        trips = out_trips if origin_city.name == ORIGIN and dest_city.name == DESTINATION else \
            (back_trips if origin_city.name == DESTINATION and dest_city.name == ORIGIN else {})
        return list(trips.get(scraper.source_name, []))

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    return calls


def _payload(**extra):
    base = {"origin": ORIGIN, "destination": DESTINATION, "date": DATE}
    base.update(extra)
    return base


def test_search_endpoint_sem_return_date(client, mocked_search):
    resp = client.post(
        "/api/search",
        params={"page": 1, "pageSize": 100, "sort": "price"},
        json=_payload(),
    )
    assert resp.status_code == 200
    data = resp.json()
    routes = data["routes"]
    # P35: o par de 08:00 (mesma empresa/partida/chegada/preço em 2 providers) vira 1 item
    assert data["total"] == 3
    assert len(routes) == 3
    by_dep = {r["departure"]: r for r in routes}
    assert by_dep["2026-09-20T08:00:00"]["also_providers"] == ["clickbus", "buser"]
    # rotas únicas têm lista vazia
    assert by_dep["2026-09-20T10:30:00"]["also_providers"] == []
    assert by_dep["2026-09-20T21:00:00"]["also_providers"] == []
    # P06: sem return_date → campos presentes e vazios
    assert data["return_routes"] == []
    assert data["return_total"] == 0
    # best price marcada no mais barato
    assert by_dep["2026-09-20T21:00:00"]["is_best_price"] is True
    assert by_dep["2026-09-20T08:00:00"]["is_best_price"] is False


def test_be6_two_providers_same_combined_scale_dedupe(client, monkeypatch):
    """BE-6: dois providers devolvendo a MESMA escala (mesma empresa/horários/
    preço) exercitam o grupo de dedupe 'a / b' da rota combinada e o
    ``also_providers``. Antes as escalas dos providers sempre tinham empresas
    diferentes nos mocks, então o grupo composto nunca era exercitado."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    hubs = filter_viable_hubs(sp, rj, city_repo.get_hub_cities())
    by_name = {h.name: h for h in hubs}

    # pernas com espera de conexão 90 min (dentro da janela 45/240) — MESMA
    # empresa/horários/preço nos dois providers; só o source difere.
    def _oh_leg(hub, source):
        return TripSegment(
            origin_city=sp, destination_city=hub,
            departure=datetime(2026, 9, 20, 8, 0),
            arrival=datetime(2026, 9, 20, 9, 30),
            price_brl=30.0, bus_company="Guaíra", source=source,
            booking_url=f"https://exemplo.com.br/reserva-{source}-oh",
        )

    def _hd_leg(hub, source):
        return TripSegment(
            origin_city=hub, destination_city=rj,
            departure=datetime(2026, 9, 20, 11, 0),
            arrival=datetime(2026, 9, 20, 12, 30),
            price_brl=30.0, bus_company="Guaíra", source=source,
            booking_url=f"https://exemplo.com.br/reserva-{source}-hd",
        )

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        src = scraper.source_name
        if src not in ("clickbus", "buser"):
            return []
        if origin_city.name == ORIGIN and dest_city.name in by_name:
            return [_oh_leg(by_name[dest_city.name], src)]
        if dest_city.name == DESTINATION and origin_city.name in by_name:
            return [_hd_leg(by_name[origin_city.name], src)]
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    # fan-out determinístico: perna de hub FRIA → limita a 2 hubs
    monkeypatch.setattr(cache_module.cache, "has_fresh_entries", lambda *a, **k: False)
    resp = client.post("/api/search", params={"pageSize": 100}, json=_payload())
    assert resp.status_code == 200
    data = resp.json()
    combined = [r for r in data["routes"] if r["type"] == "combined"]
    assert combined, "a escala combinada deveria existir"
    # a MESMA escala (mesma empresa/horários/preço) em 2 providers → o dedupe
    # P35 funde TODAS as rotas do grupo 'a / b' numa única, com
    # also_providers listando os 2 providers (antes o grupo composto nunca
    # era exercitado: escalas de providers distintos tinham empresas dif).
    assert all(
        sorted(r["also_providers"]) == ["buser", "clickbus"] for r in combined
    ), f"groupo de dedupe não exercitado: {[(r['source'], r['also_providers']) for r in combined]}"
    # sem rotas diretas e a escala MESMA → 1 rota combinada de verdade
    assert data["total"] == 1


def test_return_date_contract(client, mocked_search):
    resp = client.post("/api/search", params={"pageSize": 100}, json=_payload(return_date=RETURN_DATE))
    assert resp.status_code == 200
    data = resp.json()
    return_routes = data["return_routes"]
    assert len(return_routes) > 0
    assert data["return_total"] == len(return_routes)
    # mesmo shape de ``routes``
    assert set(return_routes[0]) == set(data["routes"][0])
    # rota invertida (RJ -> SP)
    assert all(r["origin"] == DESTINATION and r["destination"] == ORIGIN for r in return_routes)

    # Segunda chamada idêntica: ida E volta saem do cache — nenhuma chamada nova de safe_search
    n_calls = len(mocked_search)
    resp2 = client.post("/api/search", params={"pageSize": 100}, json=_payload(return_date=RETURN_DATE))
    assert resp2.status_code == 200
    assert len(mocked_search) == n_calls


def test_return_leg_scrapers_caem_sem_500(client, monkeypatch):
    """Contrato P06: falha na busca de volta → return_routes [] e return_total 0, nunca 500."""
    async def all_down(*args, **kwargs):
        return []

    monkeypatch.setattr(main, "safe_search", all_down)
    resp = client.post("/api/search", params={"pageSize": 100}, json=_payload(return_date=RETURN_DATE))
    assert resp.status_code == 200
    data = resp.json()
    assert data["return_routes"] == []
    assert data["return_total"] == 0


def test_return_date_invalida_ignora_perna_de_volta(client, mocked_search):
    resp = client.post("/api/search", params={"pageSize": 100}, json=_payload(return_date="2026-13-45"))
    assert resp.status_code == 200
    data = resp.json()
    assert data["return_routes"] == []
    assert data["return_total"] == 0


def test_search_return_leg_propaga_excecao_inesperada(monkeypatch):
    """_search_return_leg captura exceção inespereada e devolve vazio (guarda-chuva do contrato)."""
    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(main, "_execute_search", boom)
    routes, total = asyncio.run(
        main._search_return_leg(
            city_repo.resolve(ORIGIN), city_repo.resolve(DESTINATION),
            RETURN_DATE, "price", None, None,
        )
    )
    assert routes == []
    assert total == 0


def test_sort_departure_desc_cache_hit(client, mocked_search):
    """P07: dentro do TTL, departure_desc ordena no caminho HIT (antes não ordenava)."""
    client.post("/api/search", params={"pageSize": 100, "sort": "price"}, json=_payload())
    calls_before = len(mocked_search)
    resp = client.post("/api/search", params={"pageSize": 100, "sort": "departure_desc"}, json=_payload())
    assert resp.status_code == 200
    assert len(mocked_search) == calls_before  # HIT — nenhum re-scrape
    departures = [r["departure"] for r in resp.json()["routes"]]
    assert departures == sorted(departures, reverse=True)
    assert departures[0] == "2026-09-20T21:00:00"


def test_sort_desconhecido_caem_para_preco(client, mocked_search):
    client.post("/api/search", params={"pageSize": 100, "sort": "price"}, json=_payload())
    resp = client.post("/api/search", params={"pageSize": 100, "sort": "banana"}, json=_payload())
    assert resp.status_code == 200
    prices = [r["price_brl"] for r in resp.json()["routes"]]
    assert prices == sorted(prices)


def test_cache_bound_fifo(monkeypatch):
    """P36: estourar o bound evicta as entradas mais antigas (FIFO)."""
    monkeypatch.setattr(main, "_CACHE_TTL_SECONDS", 10 ** 9)  # TTL longo: só o bound atua
    cap = main._CACHE_MAX_ENTRIES
    for i in range(cap + 5):
        main._set_cache(f"key-{i}", {"raw_routes": [], "combined_routes_raw": []})
    assert len(main._results_cache) == cap
    assert "key-0" not in main._results_cache  # a mais velha saiu
    assert "key-4" not in main._results_cache
    assert f"key-{cap + 4}" in main._results_cache  # a mais nova ficou
    # atualizar chave existente não evicta entrada nova
    main._set_cache(f"key-{cap + 4}", {"raw_routes": [], "combined_routes_raw": []})
    assert len(main._results_cache) == cap


def test_cache_ttl_expirado_rescrape(client, mocked_search, monkeypatch):
    """P36: TTL expirado → o cache é ignorado e o scrape roda de novo."""
    client.post("/api/search", params={"pageSize": 100}, json=_payload())
    calls_after_first = len(mocked_search)
    monkeypatch.setattr(main, "_CACHE_TTL_SECONDS", -1)  # qualquer entrada está expirada
    resp = client.post("/api/search", params={"pageSize": 100}, json=_payload())
    assert resp.status_code == 200
    assert len(mocked_search) > calls_after_first  # re-scrape confirmado


def test_cors_origem_permitida(client):
    """P05: origem local tem resposta com allow-origin ecoado (não '*') + credentials."""
    resp = client.get("/api/cities/search", params={"q": "curitiba"}, headers={"Origin": "http://localhost:3000"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert resp.headers.get("access-control-allow-credentials") == "true"


def test_cors_origem_inconhecida_sem_header(client):
    resp = client.get("/api/cities/search", params={"q": "curitiba"}, headers={"Origin": "http://invasor.example"})
    assert "access-control-allow-origin" not in resp.headers


def test_cors_preflight_metodos_restringidos(client):
    ok = client.options(
        "/api/search",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
    )
    assert ok.status_code == 200
    denied = client.options(
        "/api/search",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "DELETE"},
    )
    assert denied.status_code == 400  # DELETE fora de allow_methods ["GET", "POST", "OPTIONS"]


def test_main_block_serve_uvicorn():
    """P18: run_server.bat/sh chamam `python backend/main.py` — o bloco __main__
    existe (asserção estática: subir servidor em teste é lento/instável)."""
    source = (Path(__file__).resolve().parent.parent / "backend" / "main.py").read_text(encoding="utf-8")
    assert 'if __name__ == "__main__":' in source
    assert 'uvicorn.run(app, host="127.0.0.1", port=8000)' in source
