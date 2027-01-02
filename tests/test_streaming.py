"""ST-1: streaming SSE do /api/search/stream.

O pipeline roda de verdade via TestClient; ``safe_search`` é mockado — zero
rede. Cobre: eventos na ordem (partials → 1 final), partial com subset
válido do shape final, ``done`` idêntico ao POST (rollback intacto), erro →
evento ``error`` (validação + falha interna) e cache HIT (sem partials).
"""
import json
from datetime import datetime, timedelta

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

STREAM_PARAMS = {"origin": ORIGIN, "destination": DESTINATION, "date": DATE}


def _make_trip(from_city, to_city, hour, minute, price, source, company) -> TripSegment:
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


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """Parse do contrato exato: blocos separados por linha em branco, cada um
    com UMA linha ``event:`` e UMA linha ``data:`` (JSON)."""
    events: list[tuple[str, dict]] = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        name, data = None, None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        assert name is not None, f"quadro SSE sem 'event:' em {block!r}"
        assert data is not None, f"quadro SSE sem 'data:' em {block!r}"
        events.append((name, data))
    return events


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
    """Decisão de fan-out determinística: nenhuma perna de hub em cache."""
    monkeypatch.setattr(cache_module.cache, "has_fresh_entries", lambda *a, **k: False)


@pytest.fixture
def mocked_search(monkeypatch, _cold_scraper_cache):
    """MESMO mock do test_backend_fixes (2 fontes com trechos + pernas de hub
    dos 2 hubs frios) — os partials devem refletir o que o pipeline produz."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    hubs = filter_viable_hubs(sp, rj, city_repo.get_hub_cities())
    by_hub = {h.name: h for h in hubs}
    calls: list[tuple[str, str]] = []
    out_trips = {
        "clickbus": [_make_trip(sp, rj, 8, 0, 150.0, "clickbus", "Guaíra")],
        "buser": [_make_trip(sp, rj, 21, 0, 99.9, "buser", "1001")],
    }

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date, timeout=45.0, retries=2):
        calls.append((origin_city.name, dest_city.name))
        src = scraper.source_name
        if origin_city.name == ORIGIN and dest_city.name == DESTINATION:
            return list(out_trips.get(src, []))
        if origin_city.name == ORIGIN and dest_city.name in by_hub:
            return [_make_trip(sp, dest_city, 8, 0, 30.0, src, "Guaíra")]
        if dest_city.name == DESTINATION and origin_city.name in by_hub:
            return [_make_trip(origin_city, rj, 11, 0, 30.0, src, "Guaíra")]
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    return calls


# ---------------------------------------------------------------- contrato


def test_stream_is_sse_with_expected_events(client, mocked_search):
    resp = client.get("/api/search/stream", params=STREAM_PARAMS)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(resp.text)
    # 0..N partials (um por fonte da fase de diretas), EXATAMENTE um final:
    # Item 2: o evento de abertura 'start' (orçamento global) é o 1º quadro.
    names = [n for n, _ in events]
    assert names[0] == "start"
    assert names[-1] == "done"
    assert names.count("done") == 1
    assert names.count("error") == 0
    assert all(n == "partial" for n in names[1:-1])
    # o 'start' carrega o orçamento global em segundos (aditivo p/ o P5):
    start_data = next(d for n, d in events if n == "start")
    assert start_data == {"deadline_s": int(main.settings.scraping.search_deadline_seconds)}
    # um partial por FONTE habilitada (as 4 fontes vazias do mock entram com
    # "routes": [] — o partial informa que a fonte COMPLETOU, não só que
    # trouxe rota). No modo paralelo a ordem é a de CONCLUSÃO (as_completed),
    # então se compara o conjunto; a ordem determinística fica no teste
    # sequencial.
    partials = [d for n, d in events if n == "partial"]
    enabled = main.get_enabled_scrapers()
    assert sorted(p["source"] for p in partials) == sorted(name for name, _ in enabled)
    non_empty = [p["source"] for p in partials if p["routes"]]
    assert sorted(non_empty) == sorted(["clickbus", "buser"])  # só as 2 fontes do mock têm trechos


def test_stream_events_in_order_done_last(client, mocked_search):
    events = parse_sse(client.get("/api/search/stream", params=STREAM_PARAMS).text)
    names = [n for n, _ in events]
    # nada de 'done'/'error' antes do último evento
    assert "done" not in names[:-1] and "error" not in names[:-1]


def test_partial_routes_are_valid_subset_of_final(client, mocked_search):
    """Cada rota de um partial (direta, pré-dedupe) tem correspondente na
    resposta final pelo mesmo grupo (empresa/partida/chegada/preço)."""
    events = parse_sse(client.get("/api/search/stream", params=STREAM_PARAMS).text)
    partials = [d for n, d in events if n == "partial"]
    done = next(d for n, d in events if n == "done")
    final_keys = {
        (r.get("bus_company", "").lower(), r["departure"], r["arrival"], r["price_brl"])
        for r in done["routes"]
    }
    assert partials, "esperava partials no cache MISS"
    for p in partials:
        assert isinstance(p["routes"], list)
        for r in p["routes"]:
            # shape contratual das rotas diretas:
            assert r["type"] == "direct" and r["is_direct"] is True
            assert (r.get("bus_company", "").lower(), r["departure"], r["arrival"], r["price_brl"]) in final_keys


def test_done_payload_identical_to_post(client, mocked_search):
    """ST-1: o payload do evento ``done`` é o corpo EXATO do POST (rollback
    intacto): o POST em seguida é cache HIT (zero novo scrape) e casa byte a byte."""
    stream_text = client.get("/api/search/stream", params=STREAM_PARAMS).text
    done = next(d for n, d in parse_sse(stream_text) if n == "done")
    post = client.post(
        "/api/search",
        params={"page": 1, "pageSize": 20, "sort": "price"},
        json={"origin": ORIGIN, "destination": DESTINATION, "date": DATE},
    )
    assert post.status_code == 200
    assert post.json() == done


def test_partial_emitted_in_sequential_mode(client, mocked_search, monkeypatch):
    """Rollback sequencial (parallel_sources=false): o partial sai uma fonte
    por vez, na ordem da fila habilitada, com o mesmo conteúdo."""
    monkeypatch.setattr(main.settings.scraping, "parallel_sources", False)
    events = parse_sse(client.get("/api/search/stream", params=STREAM_PARAMS).text)
    partials = [d for n, d in events if n == "partial"]
    enabled = main.get_enabled_scrapers()
    assert [p["source"] for p in partials] == [name for name, _ in enabled]
    # conteúdo: as 2 fontes do mock trazem lote; as 4 restantes, vazio
    by_source = {p["source"]: p["routes"] for p in partials}
    assert by_source["clickbus"] and by_source["buser"]
    for empty in ("flixbus", "deonibus", "buson", "blablacar"):
        assert by_source[empty] == []


def test_cache_hit_has_no_partials(client, mocked_search):
    """HIT no cache em memória: não há fase de diretas → zero partials,
    só o 'start' de abertura (item 2) + 'done'."""
    client.post("/api/search", params={"pageSize": 100},
                json={"origin": ORIGIN, "destination": DESTINATION, "date": DATE})
    events = parse_sse(client.get("/api/search/stream", params=STREAM_PARAMS).text)
    names = [n for n, _ in events]
    assert names == ["start", "done"]


# ---------------------------------------------------------------- erros


def test_unknown_city_becomes_error_event(client):
    events = parse_sse(client.get("/api/search/stream",
                                  params={**STREAM_PARAMS, "origin": "Cidade Inexistente XYZ"}).text)
    # item 2: o 'start' de abertura precede até o erro de validação
    assert [n for n, _ in events] == ["start", "error"]
    assert "Cidade de origem não encontrada" in events[1][1]["error"]


def test_invalid_date_becomes_error_event(client):
    events = parse_sse(client.get("/api/search/stream",
                                  params={**STREAM_PARAMS, "date": "20/09/2026"}).text)
    assert [n for n, _ in events] == ["start", "error"]
    assert "Formato de data inválido" in events[1][1]["error"]


def test_unknown_provider_becomes_error_event(client):
    events = parse_sse(client.get("/api/search/stream",
                                  params={**STREAM_PARAMS, "providers": ["nubus"]}).text)
    assert [n for n, _ in events] == ["start", "error"]
    assert "nubus" in events[1][1]["error"]
    assert "Suportados" in events[1][1]["error"]


def test_internal_failure_becomes_generic_error_event(client, mocked_search, monkeypatch):
    """Q2/BE-1 no stream: exceção interna → evento error com mensagem genérica
    (detalhe só no log) e o stream termina (nada de done)."""
    async def boom(*args, **kwargs):
        raise RuntimeError("C:\\segredo\\path")

    monkeypatch.setattr(main, "_execute_search", boom)
    events = parse_sse(client.get("/api/search/stream", params=STREAM_PARAMS).text)
    assert [n for n, _ in events] == ["start", "error"]
    assert events[1][1]["error"] == "Falha interna na busca. Tente novamente."
    assert "segredo" not in events[1][1]["error"]


def test_error_event_shape_matches_post_contract(client, mocked_search):
    """O evento 'error' carrega o MESMO shape 200+{'error'} que o POST devolve."""
    stream_error = next(d for n, d in parse_sse(
        client.get("/api/search/stream",
                  params={**STREAM_PARAMS, "origin": "Cidade Inexistente XYZ"}).text
    ) if n == "error")
    post = client.post("/api/search", json={"origin": "Cidade Inexistente XYZ",
                                            "destination": DESTINATION, "date": DATE})
    assert post.status_code == 200
    assert post.json() == {"error": stream_error["error"]}


def test_stream_with_return_leg_matches_post(client, mocked_search, monkeypatch):
    """done com return_date: a perna de volta entra no payload final (idêntico
    ao POST) e os partials continuam só da fase de diretas da ida."""
    # extende o mock para a volta RJ -> SP (o mock de fixture só cobre a ida):
    real_fake = main.safe_search

    async def fake_with_return(scraper, origin_city, dest_city, travel_date, timeout=45.0, retries=2):
        if origin_city.name == DESTINATION and dest_city.name == ORIGIN:
            # T12: MESMA (empresa, partida, chegada) com preços DIVERGENTES
            # (130 vs 110 — 18% > threshold de 5%): o dedupe funde em 1 rota
            # (a mais barata) marcando o bloco aditivo price_conflict.
            price = 130.0 if scraper.source_name == "clickbus" else 110.0
            return [_make_trip(city_repo.resolve(DESTINATION), city_repo.resolve(ORIGIN),
                               7, 0, price, scraper.source_name, "Guaíra")]
        return await real_fake(scraper, origin_city, dest_city, travel_date, timeout, retries)

    monkeypatch.setattr(main, "safe_search", fake_with_return)
    params = {**STREAM_PARAMS, "return_date": "2026-09-27"}
    events = parse_sse(client.get("/api/search/stream", params=params).text)
    done = next(d for n, d in events if n == "done")
    assert done["return_total"] == 1  # T12: o grupo divergente vira 1 rota marcada
    assert done["return_routes"], "perna de volta deve estar no payload final"
    volta = done["return_routes"][0]
    assert volta["price_brl"] == 110.0  # vencedora = a mais barata do grupo
    # T12: por_fornecedor cobre TODAS as fontes habilitadas (a perna de volta
    # roda sem filtro de providers): clickbus 130, as demais 110.
    enabled = [n for n, _ in main.get_enabled_scrapers()]
    expected_by_provider = {s: (130.0 if s == "clickbus" else 110.0) for s in enabled}
    assert volta["price_conflict"] == {
        "price_conflict": True,
        "preco_min": 110.0,
        "preco_max": 130.0,
        "por_fornecedor": expected_by_provider,
    }
    # POST recebe return_date no CORPO (SearchRequest) — query param não vale:
    post = client.post("/api/search",
                       json={"origin": ORIGIN, "destination": DESTINATION, "date": DATE,
                             "return_date": "2026-09-27"})
    assert post.json() == done


def test_stream_heartbeats_when_idle(client, mocked_search, monkeypatch):
    """Heartbeat (2027-01): conexão OCIOSA (nenhum partial por N segundos —
    pool de saídas fraco + browser fallback lento) recebe comentários SSE
    ': ping' a cada SSE_PING_INTERVAL_S — mantém o proxy do dev vivo
    (sem ele, o `next dev` corta stream ocioso em ~30s e o POST fallback
    morre no teto de 30s dele: o 500 que aparecia no dev). Comentários são
    ignorados por todo parser de SSE (o EventSource do front não vê nada);
    o contrato start/partial/done segue idêntico — pings NUNCA entram nos
    quadros event/data.
    """
    import asyncio

    import backend.endpoints as ep

    monkeypatch.setattr(ep, "SSE_PING_INTERVAL_S", 0.05)

    async def slow_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        await asyncio.sleep(0.3)  # muito mais que o intervalo de ping
        return []

    monkeypatch.setattr(main, "safe_search", slow_safe_search)
    text = client.get("/api/search/stream", params=STREAM_PARAMS).text

    # (a) o heartbeat aconteceu: comentários ': ping' presentes no bruto
    assert ": ping" in text, "stream ocioso deveria emitir ping p/ o proxy"
    # (b) o contrato é inalterado: removendo os comentários, os quadros
    #     event/data seguem exatos (start → done, sem 'ping' como event)
    raw = "\n".join(line for line in text.split("\n") if not line.startswith(":"))
    events = parse_sse(raw)
    names = [n for n, _ in events]
    assert names[0] == "start"
    assert names[-1] == "done"
    assert "ping" not in names
