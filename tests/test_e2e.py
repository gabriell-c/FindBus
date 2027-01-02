"""E2E da API via TestClient, SEM rede: ``safe_search`` é mockado e o pipeline
inteiro (cache + dedupe P35 + sort P07 + paginação + return_date P06 + CORS P05)
roda de verdade. O teste de rede real continua em tests/test_api_search.py
(marker ``integration``)."""
import asyncio
from datetime import date, datetime, timedelta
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


# ======================================================================
# Item 3 — estouro do timeout da fase de hubs NÃO zera o resultado:
# hubs finalizados seguem (parcial honrado) + log de quais sobrou
# ======================================================================


def test_hub_timeout_keeps_finished_hubs(monkeypatch, caplog):
    """Item 3: com o timeout da fase de hubs estourado, os hubs que já
    finalizaram seguem no resultado (antes: 'using direct routes only'
    zerava tudo); os hubs pendentes são cancelados (não seguem vivos em
    background) e o log registra quais hubs sobrou."""
    import logging
    from src.core.distance import filter_viable_hubs

    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    hubs = filter_viable_hubs(sp, rj, city_repo.get_hub_cities())
    assert len(hubs) >= 2, "precisa de 2 hubs p/ testar finalizado x pendente"
    fast_hub, slow_hub = hubs[0], hubs[1]
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [fast_hub, slow_hub])

    cancelled: list[str] = []

    def _leg_trip(o, d, dep_h, dep_m, dur_min, price):
        dep = datetime(2026, 9, 20, dep_h, dep_m)
        return TripSegment(
            origin_city=o, destination_city=d,
            departure=dep, arrival=dep + timedelta(minutes=dur_min),
            price_brl=price, bus_company="Guaíra", source="clickbus",
            booking_url="https://exemplo.com.br/reserva",
        )

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        if scraper.source_name != "clickbus":
            return []
        o, d = origin_city.name, dest_city.name
        if o == ORIGIN and d == fast_hub.name:
            return [_leg_trip(origin_city, dest_city, 8, 0, 30, 30.0)]
        if o == fast_hub.name and d == DESTINATION:
            # espera de conexão 60 min (dentro da janela 45/240)
            return [_leg_trip(origin_city, dest_city, 9, 30, 90, 40.0)]
        if o == ORIGIN and d == slow_hub.name:
            try:
                await asyncio.sleep(5.0)  # estoura o hub_deadline_s (1.0s)
            except asyncio.CancelledError:
                cancelled.append(f"{o}>{d}")
                raise
            return [_leg_trip(origin_city, dest_city, 8, 0, 30, 30.0)]
        if o == slow_hub.name and d == DESTINATION:
            try:
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                cancelled.append(f"{o}>{d}")
                raise
            return [_leg_trip(origin_city, dest_city, 9, 30, 90, 40.0)]
        return []  # diretas O->D: vazio (sem referência de economia p/ hubs)

    monkeypatch.setattr(main, "safe_search", fake_safe_search)

    with caplog.at_level(logging.WARNING, logger="backend.main"):
        routes = asyncio.run(main._execute_search(
            sp, rj, DATE, date.fromisoformat(DATE), "price", None, None,
            hub_deadline_s=1.0,
        ))

    combined = [r for r in routes if r.get("type") == "combined"]
    # hub que FINALIZOU dentro do timeout segue no resultado (parcial honrado):
    assert combined, "hub finalizado deve seguir no resultado mesmo no estouro"
    assert all(r["connection"]["hub_city"] == fast_hub.name for r in combined)
    # hub PENDENTE ficou de fora:
    assert slow_hub.name not in [r.get("connection", {}).get("hub_city") for r in combined]
    # log de quais hubs sobrou:
    left_logs = [r.getMessage() for r in caplog.records if "left pending" in r.getMessage()]
    assert left_logs, "o log deve registrar quais hubs ficaram de fora"
    assert slow_hub.name in left_logs[0]
    # as pernas do hub pendente de fato foram canceladas (não seguem rodando):
    assert cancelled, "pernas do hub pendente devem ser canceladas"


def test_hub_timeout_without_pending_hubs_no_warning(monkeypatch, caplog):
    """Item 3 (contraponto): fase completa dentro do timeout → resultado com
    todos os hubs e SEM o log de 'left pending'."""
    import logging
    from src.core.distance import filter_viable_hubs

    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    hubs = filter_viable_hubs(sp, rj, city_repo.get_hub_cities())
    fast_hub = hubs[0]
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [fast_hub])

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        if scraper.source_name != "clickbus":
            return []
        o, d = origin_city.name, dest_city.name
        if o == ORIGIN and d == fast_hub.name:
            dep = datetime(2026, 9, 20, 8, 0)
            return [TripSegment(origin_city=origin_city, destination_city=dest_city,
                               departure=dep, arrival=dep + timedelta(minutes=30),
                               price_brl=30.0, bus_company="Guaíra", source="clickbus",
                               booking_url="https://exemplo.com.br/reserva")]
        if o == fast_hub.name and d == DESTINATION:
            dep = datetime(2026, 9, 20, 9, 30)
            return [TripSegment(origin_city=origin_city, destination_city=dest_city,
                               departure=dep, arrival=dep + timedelta(minutes=90),
                               price_brl=40.0, bus_company="Guaíra", source="clickbus",
                               booking_url="https://exemplo.com.br/reserva")]
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    with caplog.at_level(logging.WARNING, logger="backend.main"):
        routes = asyncio.run(main._execute_search(
            sp, rj, DATE, date.fromisoformat(DATE), "price", None, None,
            hub_deadline_s=5.0,
        ))

    assert [r for r in routes if r.get("type") == "combined"], "hub dentro do prazo entra"
    assert not [r for r in caplog.records if "left pending" in r.getMessage()], (
        "sem hub pendente não pode haver log de estouro")


def test_single_leg_hub_phase_clamped_by_global_deadline(monkeypatch, caplog):
    """2027-01 (fix do 500 no dev): na busca de PERNA ÚNICA a fase de hubs
    também consome o RESTANTE do teto global — antes o pior caso era
    240s (diretas) + 60s (hubs) = 300s, estourando o guard de 5min do
    webapp; agora a busca inteira respeita search_deadline_seconds."""
    import logging
    import time

    import src.config

    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    hubs = city_repo.get_hub_cities()
    hub = hubs[0]
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [hub])

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        if scraper.source_name != "clickbus":
            return []
        o, d = origin_city.name, dest_city.name
        if o == ORIGIN and d == DESTINATION:
            await asyncio.sleep(1.2)  # fase de diretas consome 1.2s do teto 1.5s
            dep = datetime(2026, 9, 20, 8, 0)
            return [TripSegment(origin_city=origin_city, destination_city=dest_city,
                                departure=dep, arrival=dep + timedelta(hours=3),
                                price_brl=120.0, bus_company="Guaíra", source="clickbus",
                                booking_url="https://exemplo.com.br/reserva")]
        # pernas de hub: 5s cada — SEM o clamp, a fase de hubs esperaria o
        # default de 60s (testaria p/ 60s+); com o clamp, estoura no resto
        # (~0.3s) e o search termina em ~1.5-2s.
        try:
            await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            raise
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(src.config.settings.scraping, "search_deadline_seconds", 1.5)

    with caplog.at_level(logging.WARNING, logger="backend.main"):
        t0 = time.time()
        routes = asyncio.run(main._execute_search(
            sp, rj, DATE, date.fromisoformat(DATE), "price", None, None,
        ))
        elapsed = time.time() - t0

    assert any(r.get("type") == "direct" for r in routes), "direta finalizada segue"
    assert not [r for r in routes if r.get("type") == "combined"], "hub estourou o resto"
    # O ponto do teste: o search inteiro termina no teto global (1.5s), não em
    # 1.5 + 60s. Margem generosa p/ CI lento — sem o clamp isso seria ~61s+.
    assert elapsed < 5.0, f"busca de perna única estourou o teto global ({elapsed:.1f}s)"


# ======================================================================
# Item 4 — orçamento global ÚNICO p/ combo ida&volta (a volta herda o
# restante da ida, nunca orçamento próprio; teto clamped pelo global)
# ======================================================================


def _combo_trips(sp, rj):
    def _trip(o, d, h, m, price):
        dep = datetime(2026, 9, 20, h, m)
        return TripSegment(
            origin_city=o, destination_city=d,
            departure=dep, arrival=dep + timedelta(hours=3),
            price_brl=price, bus_company="Guaíra", source="clickbus",
            booking_url="https://exemplo.com.br/reserva",
        )
    return _trip


def test_combo_shares_single_budget_return_gets_remainder(client, monkeypatch):
    """Item 4: combo ida&volta usa um ÚNICO orçamento (teto próprio clamped
    pelo global do search): a ida toma o total e a volta recebe apenas o
    RESTANTE — sem o orçamento único, a volta teria seu próprio prazo
    global (aí completaria; aqui estoura o restante → vazio honesto)."""
    import src.config

    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    _trip = _combo_trips(sp, rj)

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        if scraper.source_name != "clickbus":
            return []
        o, d = origin_city.name, dest_city.name
        if o == ORIGIN and d == DESTINATION:
            await asyncio.sleep(0.4)  # ida consome ~0.4 do teto de 1.5s
            return [_trip(origin_city, dest_city, 8, 0, 120.0)]
        if o == DESTINATION and d == ORIGIN:
            await asyncio.sleep(1.2)  # volta dorme 1.2 > restante (~1.1s)
            return [_trip(origin_city, dest_city, 10, 0, 90.0)]
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    monkeypatch.setattr(src.config.settings.scraping, "search_deadline_seconds", 100)
    monkeypatch.setattr(main, "ROUND_TRIP_COMBO_DEADLINE_S", 1.5)

    resp = client.post("/api/search", params={"pageSize": 100},
                       json=_payload(return_date="2026-09-21"))
    assert resp.status_code == 200
    data = resp.json()
    assert data["routes"], "ida completa dentro do teto (0.4s < 1.5s)"
    assert data["return_routes"] == [] and data["return_total"] == 0, (
        "volta estoura o RESTANTE do orçamento único (~1.1s) — com orçamentos "
        "separados por perna ela teria o prazo global inteiro (100s) e "
        "completaria")


def test_combo_return_completes_when_fits_in_remainder(client, monkeypatch):
    """Item 4 (contraponto): a volta que CAIBA no restante da ida completa —
    o orçamento é um teto de pior caso, não uma cota que zera a volta."""
    import src.config

    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    _trip = _combo_trips(sp, rj)

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        if scraper.source_name != "clickbus":
            return []
        o, d = origin_city.name, dest_city.name
        if o == ORIGIN and d == DESTINATION:
            await asyncio.sleep(0.1)
            return [_trip(origin_city, dest_city, 8, 0, 120.0)]
        if o == DESTINATION and d == ORIGIN:
            await asyncio.sleep(0.3)  # 0.3 < restante (~1.4s) → completa
            return [_trip(origin_city, dest_city, 10, 0, 90.0)]
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    monkeypatch.setattr(src.config.settings.scraping, "search_deadline_seconds", 100)
    monkeypatch.setattr(main, "ROUND_TRIP_COMBO_DEADLINE_S", 1.5)

    resp = client.post("/api/search", params={"pageSize": 100},
                       json=_payload(return_date="2026-09-21"))
    data = resp.json()
    assert data["routes"], "ida completa"
    assert data["return_routes"], "volta cabe no restante → completa"
    assert data["return_total"] == len(data["return_routes"])


def test_combo_budget_clamped_never_above_global(client, monkeypatch):
    """Item 4 (mesma filosofia do CALENDAR_FANOUT_DEADLINE_S): o teto do
    combo NUNCA excede o global do search — global (0.3s) < teto próprio
    (0.8s) ⇒ orçamento efetivo = 0.3s; pernas de 0.5s estouram as duas."""
    import src.config

    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    _trip = _combo_trips(sp, rj)

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        if scraper.source_name != "clickbus":
            return []
        o, d = origin_city.name, dest_city.name
        if o == ORIGIN and d == DESTINATION:
            await asyncio.sleep(0.5)  # > 0.3 (clampado) — estoura; < 0.8, se não clampasse
            return [_trip(origin_city, dest_city, 8, 0, 120.0)]
        if o == DESTINATION and d == ORIGIN:
            await asyncio.sleep(0.5)
            return [_trip(origin_city, dest_city, 10, 0, 90.0)]
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    monkeypatch.setattr(src.config.settings.scraping, "search_deadline_seconds", 0.3)
    monkeypatch.setattr(main, "ROUND_TRIP_COMBO_DEADLINE_S", 0.8)

    resp = client.post("/api/search", params={"pageSize": 100},
                       json=_payload(return_date="2026-09-21"))
    assert resp.status_code == 200
    data = resp.json()
    assert data["routes"] == [], (
        "ida estoura o orçamento clampado (0.3s global < 0.8s do teto) — a "
        "prova de que o teto nunca excede o global do search")
    assert data["return_routes"] == [] and data["return_total"] == 0
