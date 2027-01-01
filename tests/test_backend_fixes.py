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
from pathlib import Path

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


# ---------------------------------------------------------------- CORE-P3/BE-2
# safe_search CONSUME config.scraping (timeout_seconds/retry_count)


def test_safe_search_reads_timeout_and_retries_from_config(monkeypatch):
    """CORE-P3/BE-2: editar o yaml muda a latência do /api/search (antes o
    safe_search hardcodeava 45s/2 retries e o yaml era enganoso)."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    calls = {"n": 0}

    class _FailingScraper:
        source_name = "falha"

        async def search(self, origin_city, dest_city, travel_date):
            calls["n"] += 1
            await asyncio.sleep(0.05)  # sempre estoura o timeout de 0.02s
            return []

    monkeypatch.setattr(main.settings.scraping, "timeout_seconds", 0.02)
    monkeypatch.setattr(main.settings.scraping, "retry_count", 1)
    t0 = time.monotonic()
    result = asyncio.run(main.safe_search(_FailingScraper(), sp, rj, date(2026, 9, 20)))
    elapsed = time.monotonic() - t0
    assert result == []
    # 1 inicial + 1 retry (vindo do config, não mais o 2 hardcoded):
    assert calls["n"] == 2
    # com timeout de 45s (comportamento antigo) este teste levaria minutos;
    # 0.02s x 2 tentativas é ~0.05s + sobrecarga:
    assert elapsed < 1.0


# ---------------------------------------------------------------- BE-1
# prazo global da fase de diretas


def _run_direct_phase(monkeypatch, parallel: bool):
    """_execute_search com 2 fontes fake: 'a' completa na hora, 'b' nunca
    termina a tempo (sleep 10s) — com o deadline global a busca termina em
    ~1s devolvendo o que já voltou."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    trip = _make_trip(sp, rj, 8, 0, 150.0, "a", "EmpresaA")

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        if scraper.source_name == "a":
            return [trip]
        await asyncio.sleep(10)
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(main, "get_enabled_scrapers",
                        lambda providers_filter=None: [
                            ("a", _FakeScraper("a")), ("b", _FakeScraper("b"))])
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    monkeypatch.setattr(cache_module.cache, "has_fresh_entries", lambda *a, **k: False)
    monkeypatch.setattr(main.settings.scraping, "parallel_sources", parallel)
    monkeypatch.setattr(main.settings.scraping, "search_deadline_seconds", 1)
    t0 = time.monotonic()
    routes = asyncio.run(main._execute_search(sp, rj, DATE, date(2026, 9, 20), "price", None, None))
    return routes, time.monotonic() - t0


def test_be1_parallel_deadline_returns_partial_results(monkeypatch):
    """BE-1: na fase de diretas, estourar o search_deadline_seconds devolve o
    que já completou + aviso — a busca NÃO trava no pior caso antigo (6 fontes
    de browser disputando o semaphore: ~405s+)."""
    routes, elapsed = _run_direct_phase(monkeypatch, parallel=True)
    assert elapsed < 8  # ~1s (deadline) + formatação; impossível 405s+
    # a fonte que completou continua presente na resposta parcial:
    assert any(r["price_brl"] == 150.0 for r in routes)


def test_be1_sequential_deadline_stops_remaining_sources(monkeypatch):
    """BE-1 no modo sequencial (rollback): o prazo global corta a fila de
    fontes — a fonte 'b' infinita não trava a busca."""
    routes, elapsed = _run_direct_phase(monkeypatch, parallel=False)
    assert elapsed < 8
    assert any(r["price_brl"] == 150.0 for r in routes)


def test_be1_deadline_default_is_240s():
    """config.scraping.search_deadline_seconds: default do yaml (BE-1)."""
    assert main.settings.scraping.search_deadline_seconds == 240


def test_be1_deadline_cancel_propagates_no_fake_failure_log(monkeypatch, caplog):
    """BE-1 (regressão QA): estourar o deadline no modo paralelo cancela as
    fontes pendentes SEM log de falha falso. t.cancel() só AGENDA o passo de
    cancel no event loop; sem aguardá-lo, o t.result() nas tarefas pendentes
    levanta InvalidStateError e o logger.exception poluía o log com
    'source task failed' (a fonte só atrasou, não falhou)."""
    with caplog.at_level("WARNING", logger="backend.main"):
        routes, _ = _run_direct_phase(monkeypatch, parallel=True)

    # o estouro do deadline de fato aconteceu (fonte 'b' dorme 10s > prazo 1s):
    assert any("global deadline" in r.getMessage() for r in caplog.records), \
        "o deadline deveria ter estourado (aviso esperado)"
    # mas NENHUMA fonte pendente virou log de falha:
    fake_failures = [r for r in caplog.records if "source task failed" in r.getMessage()]
    assert not fake_failures, f"cancel de fonte pendente virou log de falha: {fake_failures}"
    # a fonte que completou segue na resposta parcial:
    assert any(r["price_brl"] == 150.0 for r in routes)


# ---------------------------------------------------------------- BE-4
# shape contratual idêntico em HIT e MISS de cache


def test_be4_cache_hit_response_has_same_shape_as_miss(client, mocked_search):
    """BE-4/CR-4: o caminho HIT projeta o shape contratual (cópia sem chaves
    extras — antes origin_city/destination_city vazavam e o _finalize mutava
    o dict do raw in place). T3/contrato (aditivo): os campos de segmento do
    modelo (bus_type/stops/amenities/terminal/original_price_brl) AGORA fazem
    parte do shape contratual — saem nas respostas (None/[] quando a fonte
    não traz o dado)."""
    payload = {"origin": ORIGIN, "destination": DESTINATION, "date": DATE,
               "providers": ["clickbus", "buser"]}
    r1 = client.post("/api/search", params={"pageSize": 100}, json=payload)
    assert r1.status_code == 200
    calls_before = len(mocked_search)
    r2 = client.post("/api/search", params={"pageSize": 100}, json=payload)
    assert r2.status_code == 200
    assert len(mocked_search) == calls_before  # HIT — nada foi re-scrape
    routes1, routes2 = r1.json()["routes"], r2.json()["routes"]
    assert routes1 == routes2
    for r in routes2:
        assert "origin_city" not in r
        assert "destination_city" not in r
        # contrato T3: campos do trecho presentes em TODA rota (mesmo vazios)
        t3_keys = ("bus_type", "stops", "amenities", "terminal", "original_price_brl")
        if r["type"] == "direct":
            for key in t3_keys:
                assert key in r, f"{key} deveria estar no shape contratual"
        else:
            # rota combinada: os dados de trecho ficam nas pernas (aditivo)
            for leg in r["legs"]:
                for key in t3_keys:
                    assert key in leg, f"{key} deveria estar nas pernas combinadas"
        assert "price_conflict" not in r  # sem divergência de preço neste fixture
    # o raw do cache segue intocado (a mutação in place não polui a fonte)
    key = main._cache_key(ORIGIN, DESTINATION, DATE, ["clickbus", "buser"])
    raw = main._get_cached(key)["raw_routes"]
    assert any("origin_city" in r for r in raw)  # extras só existem no raw


# ---------------------------------------------------------------- BE-5
# has_fresh_entries restringe ao(s) source(s) com filtro de providers


def test_be5_pick_hubs_restricts_warm_check_to_sources(monkeypatch, hubs):
    """BE-5: com filtro de providers ativo, a checagem de perna quente só
    conta fonte(s) efetivamente habilitada(s)."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    seen: list = []

    def fake_has_fresh_entries(origin, destination, travel_date, sources=None):
        seen.append(sources)
        return True

    monkeypatch.setattr(cache_module.cache, "has_fresh_entries", fake_has_fresh_entries)
    main._pick_hubs(list(hubs), sp, rj, date(2026, 9, 20), ClickBusScraper(),
                    sources=["clickbus", "buser"])
    assert seen
    assert all(s == ["clickbus", "buser"] for s in seen)
    # sem filtro (sources=None) → qualquer fonte, comportamento antigo:
    seen.clear()
    main._pick_hubs(list(hubs), sp, rj, date(2026, 9, 20), ClickBusScraper())
    assert all(s is None for s in seen)


def test_be5_execute_search_passes_active_sources_to_warm_check(mocked_search, monkeypatch):
    """BE-5 no pipeline: providers=['clickbus'] → a checagem quente usa só
    ['clickbus'] (não o cache inteiro de qualquer fonte)."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    captured: dict = {}
    real = main._pick_hubs

    def _capture(*args, **kwargs):
        captured["sources"] = kwargs.get("sources", args[5] if len(args) > 5 else "<missing>")
        return real(*args, **kwargs)

    monkeypatch.setattr(main, "_pick_hubs", _capture)
    asyncio.run(main._execute_search(sp, rj, DATE, date(2026, 9, 20), "price",
                                     ["clickbus"], None))
    assert captured["sources"] == ["clickbus"]
    # sem providers_filter → None (qualquer fonte)
    captured.clear()
    asyncio.run(main._execute_search(sp, rj, DATE, date(2026, 9, 20), "price",
                                     None, None))
    assert captured["sources"] is None


# ---------------------------------------------------------------- BE-3
# run_server.bat: cd p/ a raiz + PYTHONPATH correto


def test_be3_run_server_bat_aligned_with_sh():
    r"""BE-3: o .bat faz `cd` para a raiz (duplo clique funciona a partir de
    backend/) e PYTHONPATH = raiz (antes era %~dp0..\\.. = pai da raiz)."""
    text = (Path(__file__).resolve().parent.parent / "backend" / "run_server.bat").read_text(encoding="utf-8")
    assert 'cd /d "%~dp0.."' in text
    assert 'set "PYTHONPATH=%CD%"' in text
    assert "python backend/main.py" in text


# ---------------------------------------------------------------- W-1
# sonda de liveness


def test_w1_health_endpoint_returns_200_ok(client):
    """W-1/ST-3: GET /api/health → 200 + {"status": "ok"} EXATAMENTE (a sonda
    do webapp assera esse shape; decisão P1: health MINIMAL — o resumo das
    fontes ficou em GET /api/sources)."""
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


# ---------------------------------------------------------------- ST-3
# /api/sources rico + /api/health com resumo de fontes


def test_sources_endpoint_static_fields(client):
    """ST-3: enabled/priority vêm da config (sempre disponíveis); métricas de
    estado (last_success/success_rate) são null quando não existe métrica —
    status estático honesto, sem inventar número."""
    import backend.main as m

    def fake_last():
        return {}

    def fake_rates():
        return {}

    with _patch_helpers(fake_last, fake_rates):
        data = client.get("/api/sources").json()
    sources = data["sources"]
    by_name = {s["name"]: s for s in sources}
    assert set(by_name) == set(m.PROVIDER_NAMES)
    for name, s in by_name.items():
        cfg = getattr(main.settings.sources, name)
        assert s["enabled"] == cfg.enabled
        assert s["priority"] == cfg.priority
        # sem estado → métricas honestamente null:
        assert s["last_success"] is None
        assert s["success_rate"] is None


def test_sources_endpoint_metrics_when_state_exists(client):
    """ST-3: com last_success/success_rate disponíveis (helpers do main
    mockados), o endpoint carrega as métricas por fonte."""
    last = {"clickbus": "2026-09-20T12:00:00+00:00", "buser": "2026-09-20T13:30:00+00:00"}
    rates = {"clickbus": 0.9, "buser": 0.5}
    with _patch_helpers(lambda: last, lambda: rates):
        data = client.get("/api/sources").json()
    by_name = {s["name"]: s for s in data["sources"]}
    assert by_name["clickbus"]["last_success"] == last["clickbus"]
    assert by_name["clickbus"]["success_rate"] == rates["clickbus"]
    assert by_name["buser"]["last_success"] == last["buser"]
    # fonte fora dos dicts de métrica → null:
    assert by_name["flixbus"]["last_success"] is None
    assert by_name["flixbus"]["success_rate"] is None


class _patch_helpers:
    """Context manager: troca _last_success_per_source/_success_rate_per_source
    (as funções que o endpoint chama) sem tocar em src/cache."""

    def __init__(self, last_fn, rates_fn):
        self.last_fn = last_fn
        self.rates_fn = rates_fn
        self._saved = None

    def __enter__(self):
        import backend.main as m
        self._saved = (m._last_success_per_source, m._success_rate_per_source)
        m._last_success_per_source = self.last_fn
        m._success_rate_per_source = self.rates_fn
        return self

    def __exit__(self, *exc):
        import backend.main as m
        m._last_success_per_source, m._success_rate_per_source = self._saved
        return False


def test_sources_last_success_reader_reads_sqlite(tmp_path, monkeypatch):
    """ST-3: o leitor real de 'last_success' lê MAX(timestamp) por source do
    cache SQLite (API pública: db_path + connection read-only própria)."""
    from src.cache.sqlite_cache import ScraperCache
    from src.core.models import City, TripSegment
    from datetime import UTC, datetime

    db = tmp_path / "prime_cache.db"
    cache = ScraperCache(24, db_path=db)
    sp = City(name="SP", state="SP", lat=-23.5, lon=-46.6)
    rj = City(name="Rio de Janeiro", state="RJ", lat=-22.9, lon=-43.2)
    seg = TripSegment(
        origin_city=sp, destination_city=rj,
        departure=datetime(2026, 9, 20, 8), arrival=datetime(2026, 9, 20, 12),
        price_brl=150.0, bus_company="Guaíra", source="clickbus",
    )
    cache.set("clickbus", "sp-sp", "rio-de-janeiro-rj", "2026-09-20", [seg])
    cache.close()

    import backend.main as m
    monkeypatch.setattr(m.cache_module.cache, "db_path", db)
    result = m._last_success_per_source()
    assert set(result) == {"clickbus"}
    ts = datetime.fromisoformat(result["clickbus"])
    assert ts.tzinfo == UTC  # ISO em UTC, não local
    assert abs((ts - datetime.now(UTC)).total_seconds()) < 120  # agora (UTC)


def test_sources_rate_reader_reads_audit_jsonl(tmp_path, monkeypatch):
    """ST-3: o leitor de taxa lê o audit JSONL do stealth — janela dos últimos
    20 eventos success/failure por fonte; arquivo ausente → {} (null honesta).

    SR-1: a janela é a CAUDA do arquivo (append-only: a última linha é o
    evento mais novo). Com >20 eventos por fonte só os 20 mais RECENTES
    contam — antes o bug contava as PRIMEIRAS 20 (janela antissistêmica)."""
    import json as _json
    import backend.main as m

    def write_and_read(events):
        audit = tmp_path / "rotation_events.jsonl"
        audit.write_text("\n".join(_json.dumps(e) for e in events), encoding="utf-8")
        monkeypatch.setattr(m, "_AUDIT_EVENTS_PATH", audit)
        return m._success_rate_per_source()

    # arquivo pequeno: tudo cabe na janela (eventos de outro tipo ficam fora
    # da métrica — só success/failure contam).
    rates = write_and_read([
        {"ts": 1.0, "event": "success", "source": "clickbus"},
        {"ts": 2.0, "event": "failure", "source": "clickbus"},
        {"ts": 3.0, "event": "success", "source": "clickbus"},
        {"ts": 4.0, "event": "pair_selected", "source": "buser"},
        {"ts": 5.0, "event": "failure", "source": "buser"},
    ])
    assert rates["clickbus"] == 0.667  # round(2/3, 3)
    assert rates["buser"] == 0.0

    # SR-1: >20 eventos por fonte. 20 failures (mais antigos) + 20 successes
    # (mais recentes) → janela recente toda sucesso → 1.0.
    n = 20
    events = (
        [{"ts": i, "event": "failure", "source": "clickbus"} for i in range(n)]
        + [{"ts": 100 + i, "event": "success", "source": "clickbus"} for i in range(n)]
    )
    assert write_and_read(events)["clickbus"] == 1.0
    # invertido (20 successes antigos + 20 failures recentes) → 0.0: se a
    # janela fosse a CABEÇA (o bug antigo), esta asserção daria 1.0.
    assert write_and_read(list(reversed(events)))["clickbus"] == 0.0

    # sem arquivo: métrica indisponível (não inventada):
    monkeypatch.setattr(m, "_AUDIT_EVENTS_PATH", tmp_path / "inexistente.jsonl")
    assert m._success_rate_per_source() == {}


def test_sources_summary_matches_config(client):
    """ST-3: o resumo total/habilitada (que ficou FORA do /api/health minimal)
    sai em /api/sources['summary'] e casa com a config."""
    with _patch_helpers(lambda: {}, lambda: {}):
        summary = client.get("/api/sources").json()["summary"]
    enabled = sum(1 for n in main.PROVIDER_NAMES if getattr(main.settings.sources, n).enabled)
    assert summary == {"total": len(main.PROVIDER_NAMES), "enabled": enabled}


# ---------------------------------------------------------------------------
# API-CITIES: rota GET /api/cities removida (o /api/cities/search permanece)
# ---------------------------------------------------------------------------


def test_get_cities_route_removed(client):
    """API-CITIES: GET /api/cities (catálogo inteiro, ~515KB) saiu do app;
    o autocomplete segue em /api/cities/search."""
    assert client.get("/api/cities").status_code == 404
    # a rota de busca permanece viva e funcional:
    ok = client.get("/api/cities/search", params={"q": "curitiba"})
    assert ok.status_code == 200
    assert any("Curitiba" in (c["name"] or "") for c in ok.json())


def test_open_paths_excludes_removed_cities_route():
    """API-CITIES: com auth ligada, /api/cities já nem existe — o caminho
    aberto é só /api/cities/search (+ /api/health)."""
    from backend.security import OPEN_PATHS

    assert "/api/cities" not in OPEN_PATHS
    assert "/api/cities/search" in OPEN_PATHS
    assert "/api/health" in OPEN_PATHS


# ---------------------------------------------------------------------------
# CFG-1: chave morta stealth.pool_size fora do config (0 consumidores no repo)
# ---------------------------------------------------------------------------


def test_stealth_config_has_no_dead_pool_size_key():
    """CFG-1: ``pool_size`` saiu do StealthConfig e do yaml (grep: 0
    consumidores). O config carrega sem a chave e a seção stealth segue
    intacta no resto."""
    import yaml

    from src.config import CONFIG_PATH, Settings, StealthConfig

    assert "pool_size" not in StealthConfig.model_fields
    raw = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    assert "pool_size" not in raw["stealth"]
    # a carga do yaml segue válida sem a chave morta (default de fallback):
    loaded = Settings.load_from_yaml()
    assert not hasattr(loaded.stealth, "pool_size")
    assert loaded.stealth.min_valid_pool == raw["stealth"]["min_valid_pool"]
