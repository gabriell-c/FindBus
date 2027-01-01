"""T8 + T9 — grade de calendário e combo ida&volta (endpoints ADITIVOS,
cache-first; POST /api/search e o SSE permanecem intactos — a prova fica no
teste de compatibilidade no fim do arquivo).

Zero rede: ``safe_search`` mockada (o fan-out reusa o MESMO _execute_search
do /api/search), cache SQLite em tmp, cidade do catálogo local.

- **T8**: ``GET /api/prices/calendar`` → ``{days: N, calendar:
  [{date, min_price_brl, n_routes, from_cache}], incomplete, warning}``;
  política de estouro documentada (dias prontos + aviso);
- **T9**: ``GET /api/prices/round-trip`` → combo mais barato em ±3 dias
  ``{combo: {out_date, back_date, total_brl, legs}}``; zero rede no quente;
- T10 integrado: o fan-out segue a chave de 1 passageiro (default) — a
  separação por passageiros fica nos testes de test_passengers.py.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import backend.main as main
from backend.main import app, city_repo
from src.cache import sqlite_cache as cache_module
from src.cache.sqlite_cache import ScraperCache
from src.core.models import TripSegment

ORIGIN = "São Paulo"
DESTINATION = "Rio de Janeiro"
# Data de referência LONGE no futuro: nenhum dia da janela ±3 cai no passado
# (o clamp "< hoje" fica neutro) e os dias do calendário (today+0..N) são
# todos futuros p/ a mesma fake.
REF_DATE = "2031-06-15"


def _fake_trips(origin_city, dest_city, day: date, prices: list[float]) -> list[TripSegment]:
    base = datetime(day.year, day.month, day.day, 8, 0)
    return [
        TripSegment(
            origin_city=origin_city, destination_city=dest_city,
            departure=base, arrival=base,
            price_brl=p, bus_company="Guaíra", source="clickbus",
        )
        for p in prices
    ]


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clean_results_cache():
    main._results_cache.clear()
    yield
    main._results_cache.clear()


@pytest.fixture
def fake_cache(tmp_path, monkeypatch):
    """Cache SQLite em tmp (has_fresh_entries/rows p/ o from_cache)."""
    cache = ScraperCache(24, db_path=tmp_path / "cal.db")
    monkeypatch.setattr(cache_module, "cache", cache)
    yield cache
    cache.close()


def _price_map() -> dict[str, list[float]]:
    """Min-preço por dia da perna SP->Rio: dia 10 mais barato (50), dia 11
    em 60, demais 100 (determinístico p/ as asserções de combo)."""
    today = date.today()
    out_map: dict[str, list[float]] = {}
    for i in range(14):
        day = today + timedelta(days=i)
        ds = day.isoformat()
        out_map[ds] = [50.0] if i == 1 else ([60.0] if i == 2 else [100.0])
    return out_map


def _patch_fake_search(monkeypatch, out_map: dict[str, list[float]] | None = None,
                       back_map: dict[str, list[float]] | None = None,
                       hub_cities=None):
    """safe_search fake por direção: O->D usa out_map, D->O usa back_map
    (None = mesma tabela p/ as duas direções). Dias fora do mapa → []."""
    if out_map is None:
        out_map = _price_map()
    back_map = out_map if back_map is None else back_map
    hubs = [] if hub_cities is None else hub_cities

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=None, retries=None):
        day = (travel_date.date() if isinstance(travel_date, datetime) else travel_date)
        key = day.isoformat()
        # perna ida (O->D) vs volta (D->O):
        if origin_city.name == ORIGIN and dest_city.name == DESTINATION:
            prices = out_map.get(key, [])
        elif origin_city.name == DESTINATION and dest_city.name == ORIGIN:
            prices = back_map.get(key, [])
        else:
            prices = []
        return _fake_trips(origin_city, dest_city, day, prices)

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: list(hubs))


def _seed_cache_row(cache, date_str: str) -> None:
    """Coloca UMA linha válida no cache SQLite da perna SP->Rio p/ o dia —
    o from_cache do calendário vira True (mesma regra do PF-2: linha fresca
    em fonte habilitada)."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    from src.scrapers import ClickBusScraper
    o, d, ts = ClickBusScraper()._cache_key(sp, rj, date.fromisoformat(date_str))
    cache.set("clickbus", o, d, ts, [])  # linha com payload vazio já conta


# ======================================================================
# T8 — GET /api/prices/calendar
# ======================================================================


def test_calendar_days_shape_and_min_prices(client, fake_cache, monkeypatch):
    """N dias → N linhas {date, min_price_brl, n_routes, from_cache}; o
    min do dia vem do mapa fake (50 no 2º dia, 60 no 3º, 100 nos demais)."""
    _patch_fake_search(monkeypatch)
    resp = client.get("/api/prices/calendar",
                      params={"origin": ORIGIN, "destination": DESTINATION, "days": 5})
    assert resp.status_code == 200
    body = resp.json()
    assert body["origin"] == ORIGIN and body["destination"] == DESTINATION
    assert body["days"] == 5
    assert body["incomplete"] == [] and body["warning"] is None
    cal = body["calendar"]
    assert [d["date"] for d in cal] == \
        [(date.today() + timedelta(days=i)).isoformat() for i in range(5)]
    for d in cal:
        for key in ("date", "min_price_brl", "n_routes", "from_cache"):
            assert key in d
    assert cal[0]["min_price_brl"] == 100.0   # dia 0
    assert cal[1]["min_price_brl"] == 50.0    # 2º dia é o mais barato
    assert cal[2]["min_price_brl"] == 60.0
    assert cal[3]["min_price_brl"] == 100.0
    assert all(d["n_routes"] == 1 for d in cal)
    assert all(d["from_cache"] is False for d in cal)  # cache tmp vazio


def test_calendar_from_cache_flag_reflects_sqlite_rows(client, fake_cache, monkeypatch):
    """Dia com linha válida no cache SQLite (fontes habilitadas) →
    from_cache=true; os demais seguem false."""
    _patch_fake_search(monkeypatch)
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    _seed_cache_row(fake_cache, tomorrow)
    resp = client.get("/api/prices/calendar",
                      params={"origin": ORIGIN, "destination": DESTINATION, "days": 3})
    cal = resp.json()["calendar"]
    assert [d["from_cache"] for d in cal] == [False, True, False]


def test_calendar_days_capped_at_14(client, monkeypatch):
    _patch_fake_search(monkeypatch)
    # dentro do teto:
    assert client.get("/api/prices/calendar",
                     params={"origin": ORIGIN, "destination": DESTINATION, "days": 14}).status_code == 200
    # acima do teto → 422 (FastAPI Query le=14)
    over = client.get("/api/prices/calendar",
                     params={"origin": ORIGIN, "destination": DESTINATION, "days": 15})
    assert over.status_code == 422
    assert client.get("/api/prices/calendar",
                     params={"origin": ORIGIN, "destination": DESTINATION, "days": 0}).status_code == 422


def test_calendar_unknown_city_is_404(client, monkeypatch):
    resp = client.get("/api/prices/calendar",
                     params={"origin": "Cidade Que Não Existe Zé", "destination": DESTINATION})
    assert resp.status_code == 404


def test_calendar_incomplete_days_returned_with_warning(client, fake_cache, monkeypatch):
    """Política de estouro: dia que não termina no orçamento global do
    fan-out (aqui de 1s, via settings mock) volta como 'incomplete' +
    aviso — os dias prontos seguem no resultado (zero 5xx)."""
    import src.config

    today = date.today()
    stall_day = today + timedelta(days=2)
    out_map = _price_map()
    out_map[stall_day.isoformat()] = [80.0]  # o dia parado tinha preço p/ quando terminasse

    async def slow_fake_safe_search(scraper, origin_city, dest_city, travel_date,
                                     timeout=None, retries=None):
        day = travel_date.date() if isinstance(travel_date, datetime) else travel_date
        if day == stall_day and origin_city.name == ORIGIN:
            import asyncio
            await asyncio.sleep(5.0)  # estoura o orçamento de 1s do fan-out
        key = day.isoformat()
        if origin_city.name == ORIGIN:
            prices = out_map.get(key, [])
        else:
            prices = []
        return _fake_trips(origin_city, dest_city, day, prices)

    monkeypatch.setattr(main, "safe_search", slow_fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    monkeypatch.setattr(src.config.settings.scraping, "search_deadline_seconds", 1)

    resp = client.get("/api/prices/calendar",
                      params={"origin": ORIGIN, "destination": DESTINATION, "days": 5})

    assert resp.status_code == 200
    body = resp.json()
    assert body["incomplete"] == [stall_day.isoformat()]
    assert body["warning"] and stall_day.isoformat() in body["warning"]
    assert len(body["calendar"]) == 5, "os dias prontos seguem no resultado"
    cal = {d["date"]: d for d in body["calendar"]}
    assert cal[stall_day.isoformat()]["n_routes"] == 0     # dia estourado: vazio honesto
    assert cal[today.isoformat()]["min_price_brl"] == 100.0  # dia pronto intacto


# ======================================================================
# P3 — teto PRÓPRIO da grade (45s): a UI não segura o fetch até o deadline
# global de 240s; o combo ida&volta (T9) continua no prazo global.
# ======================================================================


def test_calendar_uses_own_deadline_cap_not_global(client, fake_cache, monkeypatch):
    """P3: a grade usa ``min(CALENDAR_FANOUT_DEADLINE_S, global)`` — o global
    fica GRANDE (240s) e o teto da grade é reduzido p/ 2s: um dia lento
    (5s) vira ``incomplete`` em ~2s SEM esperar o orçamento global. Sem o
    teto P3, esse dia só estouraria em 240s (e o teste esperaria à toa).
    O aviso carrega o orçamento efetivo (``2s`` — a prova de que o teto
    valiu, não o global)."""
    import src.config

    today = date.today()
    stall_day = today + timedelta(days=1)
    out_map = _price_map()
    out_map[stall_day.isoformat()] = [80.0]

    async def slow_fake_safe_search(scraper, origin_city, dest_city, travel_date,
                                    timeout=None, retries=None):
        import asyncio
        day = travel_date.date() if isinstance(travel_date, datetime) else travel_date
        if day == stall_day and origin_city.name == ORIGIN:
            await asyncio.sleep(5.0)  # estoura o teto P3 (2s), nunca o global (240s)
        key = day.isoformat()
        if origin_city.name == ORIGIN:
            prices = out_map.get(key, [])
        else:
            prices = []
        return _fake_trips(origin_city, dest_city, day, prices)

    monkeypatch.setattr(main, "safe_search", slow_fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    monkeypatch.setattr(src.config.settings.scraping, "search_deadline_seconds", 240)
    monkeypatch.setattr(main, "CALENDAR_FANOUT_DEADLINE_S", 2.0)

    resp = client.get("/api/prices/calendar",
                      params={"origin": ORIGIN, "destination": DESTINATION, "days": 3})
    assert resp.status_code == 200
    body = resp.json()
    assert body["incomplete"] == [stall_day.isoformat()]
    assert body["warning"] and "orçamento do fan-out de 2s" in body["warning"], \
        "o aviso deve citar o teto P3 efetivo (2s), não o global (240s)"
    cal = {d["date"]: d for d in body["calendar"]}
    assert cal[today.isoformat()]["min_price_brl"] is not None  # dia pronto intacto


def test_round_trip_ignores_calendar_deadline_cap(client, fake_cache, monkeypatch):
    """P3 (escopo): o teto da grade NÃO vaza pro combo ida&volta — o T9
    segue no prazo GLOBAL. Prova: teto da grade minúsculo (0.05s) + fake
    levemente lento (0.1s). Se o T9 herdasse o teto da grade, TODAS as 7+7
    buscas estourariam e o combo viraria None; usando o global (60s), o
    combo completa. Preços reais garantem combo != None quando completo."""
    import src.config

    ref = date(2031, 6, 15)

    async def slightly_slow_priced_search(scraper, origin_city, dest_city, travel_date,
                                          timeout=None, retries=None):
        import asyncio
        await asyncio.sleep(0.1)  # acima do teto da grade (0.05s), bem abaixo do global
        day = travel_date.date() if isinstance(travel_date, datetime) else travel_date
        return _fake_trips(origin_city, dest_city, day, [70.0])  # preço p/ o combo existir

    monkeypatch.setattr(main, "safe_search", slightly_slow_priced_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    monkeypatch.setattr(src.config.settings.scraping, "search_deadline_seconds", 60)
    monkeypatch.setattr(main, "CALENDAR_FANOUT_DEADLINE_S", 0.05)  # minúsculo — não pode valer p/ o T9

    resp = client.get("/api/prices/round-trip",
                      params={"origin": ORIGIN, "destination": DESTINATION, "date": ref.isoformat()})
    assert resp.status_code == 200
    combo = resp.json().get("combo")
    assert combo is not None, \
        "o T9 usou o prazo global (60s > 0.1s do fake): combo completo. Se tivesse " \
        "herdado o teto da grade (0.05s), todas as buscas estourariam e o combo seria None."
    assert combo["legs"][0]["origin"] == ORIGIN


# ======================================================================
# T9 — GET /api/prices/round-trip (combo mais barato em ±3 dias)
# ======================================================================


def test_round_trip_picks_cheapest_valid_pair(client, monkeypatch):
    """Janela ±3 da referência: o par mais barato respeita o constraint
    (volta estritamente depois da ida) — aqui 50 (ida ref+1) + 60 (volta
    ref+2) = 110, o menor total possível entre os pares válidos."""
    ref = date.fromisoformat(REF_DATE)
    _patch_roundtrip_fake(monkeypatch, ref)
    resp = client.get("/api/prices/round-trip",
                      params={"origin": ORIGIN, "destination": DESTINATION, "date": REF_DATE})
    assert resp.status_code == 200
    body = resp.json()
    assert body["date"] == REF_DATE and body["window_days"] == 3
    combo = body["combo"]
    assert combo is not None
    assert combo["out_date"] == (ref + timedelta(days=1)).isoformat()
    assert combo["back_date"] == (ref + timedelta(days=2)).isoformat()
    assert combo["total_brl"] == 110.0
    assert len(combo["legs"]) == 2
    out_leg, back_leg = combo["legs"]
    assert out_leg["origin"] == ORIGIN and out_leg["destination"] == DESTINATION
    assert back_leg["origin"] == DESTINATION and back_leg["destination"] == ORIGIN  # perna invertida
    assert out_leg["price_brl"] == 50.0 and back_leg["price_brl"] == 60.0
    assert body["incomplete"] == [] and body["warning"] is None


def _patch_roundtrip_fake(monkeypatch, ref: date, calls: list[str] | None = None) -> None:
    """Mapa determinístico do combo, ancorado na REFERÊNCIA (a janela do
    endpoint é ref ±3): ida mais barata em ref+1 (50); volta mais barata
    em ref+2 (60); demais dias 100; fora da janela → sem oferta."""
    out_map = {
        (ref + timedelta(days=delta)).isoformat():
            ([50.0] if delta == 1 else [60.0] if delta == 2 else [100.0])
        for delta in range(-3, 4)
    }
    back_map = {
        (ref + timedelta(days=delta)).isoformat():
            ([60.0] if delta == 2 else [100.0])
        for delta in range(-3, 4)
    }
    _patch_roundtrip_maps(monkeypatch, out_map, back_map, calls=calls)


def _patch_roundtrip_maps(monkeypatch, out_map: dict[str, list[float]],
                          back_map: dict[str, list[float]],
                          calls: list[str] | None = None) -> None:
    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=None, retries=None):
        day = travel_date.date() if isinstance(travel_date, datetime) else travel_date
        key = day.isoformat()
        if origin_city.name == ORIGIN and dest_city.name == DESTINATION:
            prices = out_map.get(key, [])
        elif origin_city.name == DESTINATION and dest_city.name == ORIGIN:
            prices = back_map.get(key, [])
        else:
            prices = []
        if calls is not None:
            calls.append(f"{origin_city.name}>{dest_city.name}@{key}")
        return _fake_trips(origin_city, dest_city, day, prices)

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    main._results_cache.clear()


def test_round_trip_requires_return_after_outbound(client, monkeypatch):
    """O dia mais barato de volta (10) cai no MESMO dia do mais barato de
    ida (50): o constraint volta>ida veta o par — sem outro par com oferta,
    combo=None honesto."""
    ref = date.fromisoformat(REF_DATE)
    same_day = (ref + timedelta(days=1)).isoformat()
    out_map = {same_day: [50.0]}
    back_map = {same_day: [10.0]}  # mais barato no MESMO dia da ida
    _patch_roundtrip_maps(monkeypatch, out_map, back_map)
    resp = client.get("/api/prices/round-trip",
                      params={"origin": ORIGIN, "destination": DESTINATION, "date": REF_DATE})
    assert resp.status_code == 200
    assert resp.json()["combo"] is None, "sem par válido (volta estritamente depois da ida)"


def test_round_trip_zero_network_when_warm(client, fake_cache, monkeypatch):
    """Cache quente: a 2ª chamada do MESMO round-trip (cache em memória de
    5min intacto) NÃO chama safe_search — zero rede."""
    ref = date.fromisoformat(REF_DATE)
    calls: list[str] = []
    _patch_roundtrip_fake(monkeypatch, ref, calls)

    # 1ª rodada (fria): 14 dias × fontes → safe_search é chamado
    resp1 = client.get("/api/prices/round-trip",
                       params={"origin": ORIGIN, "destination": DESTINATION, "date": REF_DATE})
    assert resp1.status_code == 200
    assert resp1.json()["combo"] is not None
    assert calls, "rodada fria deve ter passado pelo safe_search (fake)"
    calls.clear()

    # 2ª rodada, cache em memória intacto → HIT em todos os dias:
    resp2 = client.get("/api/prices/round-trip",
                       params={"origin": ORIGIN, "destination": DESTINATION, "date": REF_DATE})
    assert resp2.json()["combo"] == resp1.json()["combo"]
    assert not calls, "cache quente ⇒ zero chamada de safe_search (zero rede)"


def test_round_trip_invalid_reference_date_is_422(client, monkeypatch):
    _patch_fake_search(monkeypatch)
    resp = client.get("/api/prices/round-trip",
                      params={"origin": ORIGIN, "destination": DESTINATION, "date": "15/06/2031"})
    assert resp.status_code == 422


# ======================================================================
# Compatibilidade: POST /api/search e o SSE seguem intactos
# ======================================================================


def test_post_search_and_sse_unchanged_with_new_params_absent(client, monkeypatch):
    """Sem 'passengers' no corpo/query, o POST e o stream comportam-se como
    antes (o campo é 100% aditivo): mesma resposta, mesmo contrato."""
    _patch_fake_search(monkeypatch)
    payload = {"origin": ORIGIN, "destination": DESTINATION, "date": REF_DATE}
    post = client.post("/api/search", json=payload)
    assert post.status_code == 200
    body = post.json()
    for key in ("routes", "total", "page", "pageSize", "return_routes", "return_total"):
        assert key in body
    stream = client.get("/api/search/stream",
                       params={"origin": ORIGIN, "destination": DESTINATION, "date": REF_DATE})
    assert stream.status_code == 200
    final = None
    for block in stream.text.split("\n\n"):
        if not block.strip():
            continue
        name = data = None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        if name == "done":
            final = data
    assert final is not None
    assert final == body, "done do stream continua IDÊNTICO ao POST"
