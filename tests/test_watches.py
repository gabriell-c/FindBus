"""T11 — watches de preço (GET/POST/DELETE /api/watches + CRUD no SQLite).

Domínio coberto (zero rede):

- **ScraperCache** (MESMO arquivo do cache/price_history, coberto pelo
  wipe): tabela ``watches`` com UNIQUE por (origem, destino, data);
  upsert (id → update; triplo repetido → atualiza o limiar), delete,
  contagem e último preço conhecido da perna+data (price_history);
- **endpoints**: POST cria (200 + created=true), teto de 10 vigias com
  409 claro (upsert no triplo NÃO estoura o teto), id inexistente → 404,
  validações 422 (cidade fora do catálogo / data mal-formada / limiar <= 0),
  GET lista com last_known_price_brl + triggered (null quando nunca houve
  coleta local), DELETE remove (404 quando ausente).

O "check" ativo (rodar a busca e comparar) é da CLI (outro agente) —
aqui o endpoint é CRUD + leitura do último preço conhecido.
"""
from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from backend.main import app, city_repo, WATCHES_MAX
from src.cache import sqlite_cache as cache_module
from src.cache.sqlite_cache import ScraperCache
from src.core.models import City, TripSegment
from src import utc

ORIGIN = "São Paulo"
DESTINATION = "Rio de Janeiro"
TRAVEL_DATE = "2031-07-10"


def _cache_keys() -> tuple[str, str, str]:
    """Mesmas chaves que o BaseScraper escreve (slug_clickbus das cidades do
    catálogo local) — o endpoint guarda watches nessas chaves canônicas."""
    from src.scrapers import ClickBusScraper
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    return ClickBusScraper()._cache_key(sp, rj, date.fromisoformat(TRAVEL_DATE))


def _probe_trips(prices: list[float]) -> list[TripSegment]:
    departure = datetime(2031, 7, 10, 8, 0)
    sp = City(name="SP", state="SP", lat=-23.5, lon=-46.6)
    rj = City(name="RJ", state="RJ", lat=-22.9, lon=-43.2)
    return [
        TripSegment(
            origin_city=sp, destination_city=rj,
            departure=departure, arrival=departure,
            price_brl=p, bus_company="Guaíra", source="clickbus",
        )
        for p in prices
    ]


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def cache(tmp_path, monkeypatch):
    """Cache/watches em tmp — o MESMO db do endpoint (monkeypatch do
    singleton; os testes hermeticam o arquivo real de data/)."""
    c = ScraperCache(24, db_path=tmp_path / "watches.db")
    monkeypatch.setattr(cache_module, "cache", c)
    yield c
    c.close()


# ======================================================================
# ScraperCache — CRUD de watches + último preço conhecido
# ======================================================================


def test_watches_table_created_in_same_db(cache):
    tables = {row[0] for row in cache.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"cache", "price_history", "watches"} <= tables


def test_upsert_insert_then_update_by_triple(cache):
    o, d, ts = _cache_keys()
    created, is_new = cache.upsert_watch(origin=o, destination=d, travel_date=ts,
                                         below_brl=150.0, created_at=utc.agora_utc())
    assert is_new and created >= 1
    assert cache.count_watches() == 1
    # MESMO triplo (sem id) → atualiza o limiar, não estoura:
    _id2, is_new2 = cache.upsert_watch(origin=o, destination=d, travel_date=ts,
                                       below_brl=120.0, created_at=utc.agora_utc())
    assert not is_new2
    assert cache.count_watches() == 1
    row = cache.list_watches()[0]
    assert row["below_brl"] == 120.0


def test_upsert_by_id_updates_or_returns_none(cache):
    o, d, ts = _cache_keys()
    wid, _ = cache.upsert_watch(origin=o, destination=d, travel_date=ts,
                                below_brl=150.0, created_at=1.0)
    _id, is_new = cache.upsert_watch(origin=o, destination="outro", travel_date=ts,
                                     below_brl=90.0, created_at=1.0, watch_id=wid)
    assert not is_new
    assert cache.list_watches()[0]["below_brl"] == 90.0
    # id inexistente → None (o endpoint vira 404):
    assert cache.upsert_watch(origin=o, destination=d, travel_date=ts,
                             below_brl=1.0, created_at=1.0, watch_id=999) is None


def test_delete_watch(cache):
    o, d, ts = _cache_keys()
    wid, _ = cache.upsert_watch(origin=o, destination=d, travel_date=ts,
                                below_brl=150.0, created_at=1.0)
    assert cache.delete_watch(wid) is True
    assert cache.delete_watch(wid) is False  # idempotente: já foi
    assert cache.count_watches() == 0
    assert cache.delete_watch(424242) is False


def test_last_price_for_reads_newest_price_history_row(cache):
    o, d, ts = _cache_keys()
    assert cache.last_price_for(o, d, ts) is None  # honesto: ainda não houve coleta
    cache.record_price_history("clickbus", o, d, ts, _probe_trips([150.0, 120.0]))
    assert cache.last_price_for(o, d, ts) == 120.0
    cache.record_price_history("buser", o, d, ts, _probe_trips([90.0]))
    assert cache.last_price_for(o, d, ts) == 90.0  # linha mais recente


# ======================================================================
# Endpoints
# ======================================================================


def _post_watch(client: TestClient, **overrides) -> object:
    payload = {"origin": ORIGIN, "destination": DESTINATION,
               "travel_date": TRAVEL_DATE, "below_brl": 150.0}
    payload.update(overrides)
    return client.post("/api/watches", json=payload)


def test_post_creates_watch_and_get_lists_it(client, cache):
    resp = _post_watch(client)
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] is True
    o, d, ts = _cache_keys()
    assert body["watch"]["origin"] == o  # chave canônica (slug_clickbus)
    assert body["watch"]["destination"] == d
    assert body["watch"]["travel_date"] == ts
    assert body["watch"]["below_brl"] == 150.0

    lst = client.get("/api/watches")
    assert lst.status_code == 200
    w = lst.json()
    assert w["count"] == 1 and w["max"] == WATCHES_MAX
    watch = w["watches"][0]
    assert watch["last_known_price_brl"] is None  # nunca houve coleta local
    assert watch["triggered"] is None
    assert watch["created_at"].endswith("+00:00")  # ISO UTC (relógio central)


def test_post_same_triple_updates_instead_of_inserting(client, cache):
    _post_watch(client)
    o, d, ts = _cache_keys()
    _post_watch(client, destination="Curitiba")  # triplo diferente (mesma rota, outro destino)
    # MESMO triplo de novo → atualiza o limiar (não estoura o teto)
    again = _post_watch(client, below_brl=110.0)
    assert again.status_code == 200
    assert again.json()["created"] is False
    assert cache.count_watches() == 2
    rows = {(w["origin"], w["destination"]): w for w in cache.list_watches()}
    assert rows[(o, d)]["below_brl"] == 110.0  # o triplo SP->Rio foi atualizado


def test_post_hits_watch_cap_with_409(client, cache):
    # 10 triplos diferentes da MESMA rota (datas 01..10/07/2031):
    for i in range(1, WATCHES_MAX + 1):
        resp = _post_watch(client, travel_date=f"2031-07-{i:02d}")
        assert resp.status_code == 200, f"insert {i} deveria caber no teto"
    assert cache.count_watches() == WATCHES_MAX
    # novo (triplo nunca vigiado) acima do teto → 409 claro:
    over = _post_watch(client, travel_date="2031-07-20")
    assert over.status_code == 409
    assert "DELETE /api/watches" in over.json()["detail"]
    # mas o upsert (triplo já vigiado) continua permitido:
    upsert = _post_watch(client, below_brl=80.0)
    assert upsert.status_code == 200
    assert upsert.json()["created"] is False
    # e o delete libera vaga p/ um novo:
    wid = cache.list_watches()[0]["id"]
    assert client.delete(f"/api/watches/{wid}").status_code == 200
    assert _post_watch(client, travel_date="2031-07-20").status_code == 200


def test_post_validations(client, cache):
    # cidade fora do catálogo → 404 (a busca por dia precisa das cidades
    # reais — mesma postura dos endpoints T8/T9; documentado na docstring)
    assert _post_watch(client, origin="Cidade Zé Inexistente").status_code == 404
    assert _post_watch(client, destination="Cidade Zé Inexistente").status_code == 404
    # data fora do formato → 422
    assert _post_watch(client, travel_date="10/07/2031").status_code == 422
    # limiar <= 0 → 422 (Field gt=0 do WatchRequest)
    assert _post_watch(client, below_brl=0).status_code == 422
    assert _post_watch(client, below_brl=-5.0).status_code == 422
    assert cache.count_watches() == 0


def test_post_with_id_unknown_is_404(client, cache):
    assert _post_watch(client, id=777).status_code == 404
    wid, _ = cache.upsert_watch(
        origin=_cache_keys()[0], destination=_cache_keys()[1], travel_date=TRAVEL_DATE,
        below_brl=150.0, created_at=utc.agora_utc(),
    )
    assert _post_watch(client, id=wid, below_brl=140.0).status_code == 200


def test_delete_removes_and_404s_when_absent(client, cache):
    wid = _post_watch(client).json()["watch"]["id"]
    assert client.delete(f"/api/watches/{wid}").status_code == 200
    assert client.delete(f"/api/watches/{wid}").status_code == 404
    assert client.delete("/api/watches/99999").status_code == 404


def test_get_last_known_price_triggers_watch(client, cache):
    _post_watch(client, below_brl=150.0)
    o, d, ts = _cache_keys()
    cache.record_price_history("clickbus", o, d, ts, _probe_trips([140.0]))
    w = client.get("/api/watches").json()["watches"][0]
    assert w["last_known_price_brl"] == 140.0
    assert w["triggered"] is True  # 140 < 150 → alerta disparado
    # subindo o limiar abaixo do preço conhecido → triggered=False
    wid = w["id"]
    assert _post_watch(client, id=wid, below_brl=100.0).status_code == 200
    w2 = client.get("/api/watches").json()["watches"][0]
    assert w2["triggered"] is False


def test_watches_require_api_key_like_other_api_paths(client, cache, monkeypatch):
    """O caminho NÃO está em OPEN_PATHS: com FINDBUS_API_KEY, X-API-Key é
    obrigatório (mesma postura de /api/prices/history)."""
    from backend.security import OPEN_PATHS
    assert "/api/watches" not in OPEN_PATHS
    monkeypatch.setenv("FINDBUS_API_KEY", "chave-secreta")
    denied = client.get("/api/watches")
    assert denied.status_code == 401
    ok = client.get("/api/watches", headers={"X-API-Key": "chave-secreta"})
    assert ok.status_code == 200
    assert ok.json()["watches"] == []


# ======================================================================
# QA C1 — mover watch p/ triplo de OUTRO watch (conflito)
# ======================================================================


def test_upsert_by_id_to_foreign_triple_raises_watch_conflict(cache):
    """C1: o UPDATE que levaria o triplo p/ um já vigiado por OUTRO id
    levanta WatchConflict (a UNIQUE seria violada → antes era
    sqlite3.IntegrityError não-tratada no endpoint)."""
    from src.cache.sqlite_cache import WatchConflict
    o, d, ts = _cache_keys()
    wid_a, _ = cache.upsert_watch(origin=o, destination=d, travel_date=ts,
                                  below_brl=150.0, created_at=1.0)
    wid_b, _ = cache.upsert_watch(origin=o, destination=d, travel_date="2031-07-11",
                                  below_brl=90.0, created_at=1.0)
    # mover A para o triplo de B:
    with pytest.raises(WatchConflict) as excinfo:
        cache.upsert_watch(origin=o, destination=d, travel_date="2031-07-11",
                           below_brl=90.0, created_at=1.0, watch_id=wid_a)
    assert excinfo.value.other_watch_id == wid_b
    # o próprio triplo (ou um livre) continua valendo:
    cache.upsert_watch(origin=o, destination=d, travel_date=ts,
                       below_brl=140.0, created_at=1.0, watch_id=wid_a)
    assert cache.list_watches()[-1]["id"] in (wid_a, wid_b)


def test_post_moving_watch_to_foreign_triple_409s(client, cache):
    """C1 (endpoint): POST /api/watches com id → triplo de OUTRO watch = 409
    (mensagem clara, não 500)."""
    o, d, _ts = _cache_keys()
    cache.upsert_watch(origin=o, destination=d, travel_date=TRAVEL_DATE,
                       below_brl=150.0, created_at=1.0)
    wid_b, _ = cache.upsert_watch(origin=o, destination=d, travel_date="2031-07-11",
                                  below_brl=90.0, created_at=1.0)
    resp = client.post("/api/watches", json={
        "origin": ORIGIN, "destination": DESTINATION,
        "travel_date": "2031-07-11", "below_brl": 80.0, "id": 1,
    })
    assert resp.status_code == 409
    assert str(wid_b) in resp.json()["detail"] or "vigiado" in resp.json()["detail"]
    # o watch B segue intacto:
    assert cache.list_watches()[wid_b - 1]["below_brl"] == 90.0


# ======================================================================
# QA N3 — teto de 10 atômico (check-then-insert concorrente)
# ======================================================================


def test_upsert_watch_cap_is_atomic_under_max(cache):
    """N3: a garantia do teto vive NO MESMO lock do upsert (não no
    check-then-insert separado do endpoint): com 9 vigias, o 10º triplo
    novo entra; o 11º estoura WatchCapExceeded — mesmo que o pre-check
    (watch_exists/count_watches) tenha 'passado' antes."""
    from src.cache.sqlite_cache import WatchCapExceeded
    o, d, ts = _cache_keys()
    for i in range(9):
        cache.upsert_watch(origin=o, destination=f"d{i}", travel_date=ts,
                           below_brl=100.0, created_at=1.0)
    # 10º triplo novo: cabe
    cache.upsert_watch(origin=o, destination="d9", travel_date=ts,
                       below_brl=100.0, created_at=1.0, max_watches=10)
    assert cache.count_watches() == 10
    # 11º: estoura, atômico
    with pytest.raises(WatchCapExceeded) as excinfo:
        cache.upsert_watch(origin=o, destination="outra", travel_date=ts,
                           below_brl=100.0, created_at=1.0, max_watches=10)
    assert excinfo.value.max_watches == 10
    assert cache.count_watches() == 10  # nada foi estourado
    # UPDATE de triplo JÁ vigiado no teto segue permitido (não estoura):
    cache.upsert_watch(origin=o, destination="outra2", travel_date=ts,
                       below_brl=50.0, created_at=1.0,
                       watch_id=cache.list_watches()[0]["id"])


def test_concurrent_same_triple_upsert_no_integrity_error(cache):
    """N3 (raça no mesmo triplo): 2 threads upsertando o MESMO triplo novo
    sem id — antes dava sqlite3.IntegrityError (500 no endpoint); agora o
    ON CONFLICT resolve: 1 linha, sem exceção, os dois retornam (insert +
    update do limiar)."""
    import threading

    o, d, ts = _cache_keys()
    results: list[dict] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def worker(below: float, trip: str):
        try:
            barrier.wait()
            out = cache.upsert_watch(origin=o, destination=trip, travel_date=ts,
                                     below_brl=below, created_at=1.0)
            results.append(out)
        except BaseException as e:  # noqa: B036 — registrar p/ asserir
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(100.0, d)),
               threading.Thread(target=worker, args=(120.0, d))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, f"IntegrityError esperado resolvido no ON CONFLICT: {errors}"
    rows = [r for r in cache.list_watches() if r["destination"] == d]
    assert len(rows) == 1, "um triplo = 1 linha (a raça resolveu no upsert)"


def test_post_cap_race_resolves_to_409_not_500(client, cache, monkeypatch):
    """N3 (endpoint): pre-check amigável 'passou' (monkeypatchado) mas o
    estouro acontece na hora do upsert — 409 claro do teto, não 500, e o
    teto continua íntegro."""
    import src.cache.sqlite_cache as cache_module
    o, d, ts = _cache_keys()
    for i in range(10):  # teto já atingido
        cache.upsert_watch(origin=o, destination=f"pre{i}", travel_date=ts,
                           below_brl=100.0, created_at=1.0)
    # fast-path do endpoint 'vê' teto livre (cruzamento da corrida):
    monkeypatch.setattr(cache_module.cache, "watch_exists", lambda *a, **k: False)
    monkeypatch.setattr(cache_module.cache, "count_watches", lambda: 0)
    resp = client.post("/api/watches", json={
        "origin": ORIGIN, "destination": DESTINATION,
        "travel_date": "2031-09-09", "below_brl": 100.0,
    })
    assert resp.status_code == 409
    assert "Teto de 10" in resp.json()["detail"]
    assert len(cache.list_watches()) == 10  # o teto não foi estourado
