"""Onda M1 (monitor ao vivo) — backend: ring buffer de buscas finalizadas
(M1) + GET /api/searches (M2) + GET /api/events (M3).

Zero rede (TestClient + safe_search mockado, padrão T31/hermético):

- **M1**: cada busca FINALIZADA em _build_search_response (POST e stream)
  registra no buffer em memória {ts, origin, destination, date, por_fonte,
  n_total, erro, cache_hit, return_date, return_total}; o status por fonte
  sai da MESMA colheita da fase de diretas (ok/zero/erro/timeout/pulada);
  cache HIT ⇒ cache_hit + por_fonte []; falha na busca interna ⇒ entrada
  com a msg genérica + re-raise (catch-all do endpoint intacto); a falha
  do registro NUNCA quebra a busca; o buffer é EFÊMERO (some no restart —
  postura local T7, documentada no endpoint);
- **M2**: GET /api/searches — mais novo p/ o mais antigo, ``limit``
  clampado, vazio → [] honesto (LISTA nua — o parser do webapp exige
  array, lição D1), 200 sempre;
- **M3**: GET /api/events — cauda do JSONL da auditoria REUSANDO o leitor
  existente (RotationAudit.tail), tmp_path (NÃO o arquivo real — padrão
  T31), mais novo primeiro, arquivo ausente → [] honesto.
"""
import asyncio
import json
from collections import deque
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.main import app, city_repo
from src.config import settings
from src.core.models import TripSegment

# A facade TEM que vir primeiro: importar backend.pipeline sem antes
# importar backend.main é NÃO suportado (ciclo main→pipeline→main; ver a
# docstring de backend/pipeline.py). pipeline é p/ monkeypatchar _SEARCH_LOG.
import backend.pipeline as pipeline

ORIGIN = "São Paulo"
DESTINATION = "Rio de Janeiro"
DATE = "2026-09-20"
RETURN_DATE = "2026-09-27"

#: shape exato da entrada do buffer (o GET /api/searches devolve isto).
ENTRY_KEYS = {
    "ts", "origin", "destination", "date", "por_fonte", "n_total",
    "erro", "cache_hit", "return_date", "return_total",
}
POR_FONTE_KEYS = {"nome", "status", "n_rotas", "duracao_s"}
STATUS_VOCAB = {"ok", "zero", "erro", "timeout", "pulada"}


def _make_trip(from_city, to_city, hour, minute, price, source, company, day=20):
    departure = datetime(2026, 9, day, hour, minute)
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
def _clean_results_cache():
    main._results_cache.clear()
    yield
    main._results_cache.clear()


@pytest.fixture(autouse=True)
def _clean_search_log():
    """T31: o buffer é módulo-level (sobrevive a restart de testes) —
    esvazia antes/depois para hermeticidade (padrão do _clean_cache)."""
    main._SEARCH_LOG.clear()
    yield
    main._SEARCH_LOG.clear()


@pytest.fixture
def mocked_search(monkeypatch):
    """SP->RJ: clickbus 2 trechos, buser 1, as demais vazio; RJ->SP:
    clickbus 1 trecho. Hubs desligados (fan-out zero, determinístico)."""
    sp = city_repo.resolve(ORIGIN)
    rj = city_repo.resolve(DESTINATION)
    out_trips = {
        "clickbus": [
            _make_trip(sp, rj, 8, 0, 150.0, "clickbus", "Guaíra"),
            _make_trip(sp, rj, 10, 30, 120.5, "clickbus", "Guaíra"),
        ],
        "buser": [_make_trip(sp, rj, 21, 0, 99.9, "buser", "1001")],
    }
    back_trips = {
        "clickbus": [_make_trip(rj, sp, 7, 0, 130.0, "clickbus", "Guaíra", day=27)],
    }

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date, timeout=45.0, retries=2):
        src = scraper.source_name
        if origin_city.name == ORIGIN and dest_city.name == DESTINATION:
            return list(out_trips.get(src, []))
        if origin_city.name == DESTINATION and dest_city.name == ORIGIN:
            return list(back_trips.get(src, []))
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    return out_trips


def _payload(**extra):
    base = {"origin": ORIGIN, "destination": DESTINATION, "date": DATE}
    base.update(extra)
    return base


def _by_source(entry):
    return {f["nome"]: f for f in entry["por_fonte"]}


# ======================================================================
# M1 — registro no ring buffer (POST e stream, MESMO _build_search_response)
# ======================================================================


def test_post_success_registers_entry(client, mocked_search):
    resp = client.post("/api/search", params={"pageSize": 100}, json=_payload())
    assert resp.status_code == 200
    data = resp.json()

    entries = main.search_log()
    assert len(entries) == 1
    entry = entries[0]
    assert set(entry) == ENTRY_KEYS
    assert entry["origin"] == ORIGIN and entry["destination"] == DESTINATION
    assert entry["date"] == DATE
    assert entry["n_total"] == data["total"] == 3
    assert entry["erro"] is None
    assert entry["cache_hit"] is False
    assert entry["return_date"] is None and entry["return_total"] == 0
    assert isinstance(entry["ts"], float)

    # por_fonte: TODAS as fontes habilitadas, na ordem de get_enabled_scrapers
    enabled = [n for n, _ in main.get_enabled_scrapers()]
    assert [f["nome"] for f in entry["por_fonte"]] == enabled
    by_src = _by_source(entry)
    assert by_src["clickbus"]["status"] == "ok" and by_src["clickbus"]["n_rotas"] == 2
    assert by_src["buser"]["status"] == "ok" and by_src["buser"]["n_rotas"] == 1
    for name in enabled:
        assert set(by_src[name]) == POR_FONTE_KEYS
        assert by_src[name]["status"] in STATUS_VOCAB
        assert by_src[name]["duracao_s"] is not None  # rodou (fase paralela default)
    for empty in ("flixbus", "deonibus", "buson", "blablacar", "busbud", "queropassagem"):
        assert by_src[empty]["status"] == "zero" and by_src[empty]["n_rotas"] == 0


def test_stream_done_registers_entry(client, mocked_search):
    """O caminho do STREAM também registra (MESMO _build_search_response)."""
    events = client.get("/api/search/stream",
                        params={"origin": ORIGIN, "destination": DESTINATION, "date": DATE}).text
    assert 'event: done' in events

    entries = main.search_log()
    assert len(entries) == 1
    entry = entries[0]
    assert entry["erro"] is None and entry["n_total"] == 3
    by_src = _by_source(entry)
    assert by_src["clickbus"]["status"] == "ok"


def test_cache_hit_entry_honesto(client, mocked_search):
    """HIT no cache: nenhuma operadora é chamada — a entrada sai HONESTA
    (cache_hit=true, por_fonte []), não 'todas as fontes falharam'."""
    first = client.post("/api/search", params={"pageSize": 100}, json=_payload())
    second = client.post("/api/search", params={"pageSize": 100}, json=_payload())
    assert second.json()["total"] == first.json()["total"]

    entries = main.search_log()  # mais novo primeiro
    assert len(entries) == 2
    hit, miss = entries[0], entries[1]
    assert miss["cache_hit"] is False and len(miss["por_fonte"]) > 0
    assert hit["cache_hit"] is True
    assert hit["por_fonte"] == []  # nenhuma operadora foi chamada
    assert hit["n_total"] == miss["n_total"]
    assert hit["erro"] is None


def test_validation_error_entries(client, mocked_search):
    r1 = client.post("/api/search", json=_payload(origin="Cidade Inexistente XYZ"))
    assert r1.status_code == 200 and "Cidade de origem não encontrada" in r1.json()["error"]
    r2 = client.post("/api/search", json=_payload(date="20/09/2026"))
    assert r2.status_code == 200 and "Formato de data inválido" in r2.json()["error"]

    entries = main.search_log()
    assert len(entries) == 2
    for entry, msg_key in ((entries[0], "Formato de data"), (entries[1], "Cidade de origem")):
        assert entry["erro"] and msg_key in entry["erro"]
        assert entry["por_fonte"] == [] and entry["n_total"] == 0
        assert entry["cache_hit"] is False
    # data crú do request (a canônica não existe p/ a inválida)
    assert entries[0]["date"] == "20/09/2026"
    assert entries[1]["date"] == DATE


def test_internal_failure_entry_records_and_reraises(client, mocked_search, monkeypatch):
    """Falha interna: a entrada registra a msg genérica (a MESMA que o
    catch-all devolve) + re-raise (o contrato 200+{'error'}/evento error
    segue IDÊNTICO); o fake não preenche o sink → por_fonte [] honesto."""
    async def boom(*args, **kwargs):
        raise RuntimeError("segredo-interno")

    monkeypatch.setattr(main, "_execute_search", boom)

    post = client.post("/api/search", params={"pageSize": 100}, json=_payload())
    assert post.status_code == 200
    assert post.json() == {"error": "Falha interna na busca. Tente novamente."}

    stream = client.get("/api/search/stream",
                       params={"origin": ORIGIN, "destination": DESTINATION, "date": DATE}).text
    assert 'event: error' in stream and "Falha interna" in stream

    entries = main.search_log()
    assert len(entries) == 2
    for entry in entries:
        assert entry["erro"] == "Falha interna na busca. Tente novamente."
        assert entry["por_fonte"] == [] and entry["n_total"] == 0


def test_return_leg_runs_without_sink(client, mocked_search):
    """A perna de VOLTA roda SEM sink (o token é resetado após a ida) — a
    entrada carrega SÓ a ida; a volta entra nos campos aditivos
    return_date/return_total."""
    resp = client.post("/api/search", params={"pageSize": 100},
                       json=_payload(return_date=RETURN_DATE))
    assert resp.status_code == 200
    data = resp.json()
    assert data["return_total"] == 1  # o mock cobre RJ->SP (clickbus 1 trecho)

    entry = main.search_log()[0]
    assert entry["return_date"] == RETURN_DATE
    assert entry["return_total"] == 1
    # por_fonte continua sendo a da IDA:
    by_src = _by_source(entry)
    assert by_src["clickbus"]["n_rotas"] == 2  # ida (2 trechos), não a volta (1)
    assert entry["n_total"] == data["total"]


def test_execute_search_without_sink_records_nothing(mocked_search):
    """Chamada DIRETA do _execute_search (CLI prime, fan-out de calendário,
    suíte) roda SEM sink → NADA entra no buffer (o registro vive no
    _build_search_response, o caminho dos endpoints)."""
    sp, rj = city_repo.resolve(ORIGIN), city_repo.resolve(DESTINATION)
    routes = asyncio.run(
        main._execute_search(sp, rj, DATE, date.fromisoformat(DATE), "price", None, None),
    )
    assert routes, "o pipeline real rodou (safe_search mockado)"
    assert main.search_log() == []


def test_search_log_maxlen_evicts_oldest(monkeypatch):
    """Teto do buffer (SEARCH_LOG_MAXLEN=50 por padrão; aqui 3 p/ hermeticidade):
    a mais antiga some ao estourar; a ordem devolvida é a mais NOVA primeiro."""
    small = deque(maxlen=3)
    monkeypatch.setattr(pipeline, "_SEARCH_LOG", small)
    for i in range(5):
        main.record_search({"ts": float(i), "n": i})
    assert [e["n"] for e in main.search_log()] == [4, 3, 2]


def test_record_failure_never_breaks_search(client, mocked_search, monkeypatch, caplog):
    """Contrato M1: falha no registro NUNCA quebra a busca (try/except p/
    log — a auditoria tem o MESMO guarda-chuva)."""
    import logging

    class _BoomBuffer:
        def append(self, *a, **k):
            raise OSError("disco cheio")

        def __reversed__(self):
            return iter(())

    monkeypatch.setattr(pipeline, "_SEARCH_LOG", _BoomBuffer())

    with caplog.at_level(logging.WARNING, logger="backend.main"):
        resp = client.post("/api/search", params={"pageSize": 100}, json=_payload())
    assert resp.status_code == 200
    assert resp.json()["total"] == 3, "a busca completa mesmo com o monitor caído"
    assert any("[SearchLog] falha ao registrar" in r.getMessage() for r in caplog.records), (
        "a falha do monitor LOGA (não engula em silêncio — CLAUDE.md §3)")


# ======================================================================
# M1 — status por FONTE nas colheitas (timeout / pulada / erro)
# ======================================================================


def test_parallel_timeout_status(client, mocked_search, monkeypatch):
    """Estouro do deadline global (clamp O4/29b92b9): a fonte CANCELADA sai
    'timeout' (rodou, não completou); as finalizadas seguem ok/zero. O
    'timeout' é exatamente o que o clamp cancela."""
    import asyncio as _a

    real_mock = main.safe_search

    async def slow_buser(scraper, origin_city, dest_city, travel_date, timeout=45.0, retries=2):
        if scraper.source_name == "buser":
            await _a.sleep(3.0)  # estoura o deadline de 0.6s
        return await real_mock(scraper, origin_city, dest_city, travel_date, timeout, retries)

    monkeypatch.setattr(main, "safe_search", slow_buser)
    monkeypatch.setattr(settings.scraping, "search_deadline_seconds", 0.6)

    resp = client.post("/api/search", params={"pageSize": 100}, json=_payload())
    assert resp.status_code == 200
    entry = main.search_log()[0]
    by_src = _by_source(entry)
    assert by_src["buser"]["status"] == "timeout"
    assert by_src["buser"]["n_rotas"] == 0
    assert by_src["buser"]["duracao_s"] is not None
    assert by_src["clickbus"]["status"] == "ok"
    for empty in ("flixbus", "deonibus", "buson", "blablacar", "busbud", "queropassagem"):
        assert by_src[empty]["status"] == "zero"
    # hubs contam no n_total, mas a perna de clickbus completa:
    assert entry["n_total"] == 2


def test_sequential_timeout_and_pulada(client, mocked_search, monkeypatch):
    """Modo sequencial (rollback parallel_sources=false): estouro mid-source
    → a fonte ATUAL 'timeout' e as seguintes NUNCA rodaram → 'pulada'
    (duracao_s null — não rodaram)."""
    import asyncio as _a

    real_mock = main.safe_search

    async def slow_buser(scraper, origin_city, dest_city, travel_date, timeout=45.0, retries=2):
        if scraper.source_name == "buser":
            await _a.sleep(3.0)
        return await real_mock(scraper, origin_city, dest_city, travel_date, timeout, retries)

    monkeypatch.setattr(main, "safe_search", slow_buser)
    monkeypatch.setattr(settings.scraping, "parallel_sources", False)
    monkeypatch.setattr(settings.scraping, "search_deadline_seconds", 0.6)

    resp = client.post("/api/search", params={"pageSize": 100}, json=_payload())
    assert resp.status_code == 200
    entry = main.search_log()[0]
    by_src = _by_source(entry)
    assert by_src["clickbus"]["status"] == "ok"
    assert by_src["buser"]["status"] == "timeout"
    for skipped in ("flixbus", "queropassagem", "deonibus", "buson", "blablacar", "busbud"):
        assert by_src[skipped]["status"] == "pulada", f"{skipped} deveria ter ficado pulada"
        assert by_src[skipped]["duracao_s"] is None  # nunca rodou — honesto
    assert entry["n_total"] == 2


def test_source_error_status(client, monkeypatch):
    """Fonte que LANÇA na colheita (ex.: anti-bot no safe_search propagado
    por run_direct) → 'erro' (pulada do resultado, como sempre); as demais
    seguem ok/zero. Exercitado no caminho STREAMING (loop de FIRST_COMPLETED)."""
    sp = city_repo.resolve(ORIGIN)

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date, timeout=45.0, retries=2):
        src = scraper.source_name
        if src == "flixbus":
            raise RuntimeError("anti-bot challenge")
        if src == "clickbus":
            return [_make_trip(sp, dest_city, 8, 0, 150.0, "clickbus", "Guaíra")]
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])

    text = client.get("/api/search/stream",
                      params={"origin": ORIGIN, "destination": DESTINATION, "date": DATE}).text
    assert 'event: done' in text

    entry = main.search_log()[0]
    by_src = _by_source(entry)
    assert by_src["flixbus"]["status"] == "erro"
    assert by_src["flixbus"]["n_rotas"] == 0
    assert by_src["clickbus"]["status"] == "ok"


# ======================================================================
# M2 — GET /api/searches (histórico efêmero, mais novo primeiro)
# ======================================================================


def test_api_searches_empty_honesto(client):
    """Buffer vazio (restart ou zero buscas) → [] nulo honesto — 200.
    (Lista nua: o parser do webapp exige array — wrapper de object
    esconderia o painel para sempre, lição D1.)"""
    resp = client.get("/api/searches")
    assert resp.status_code == 200
    assert resp.json() == []


def test_api_searches_newest_first_and_limit(client, mocked_search):
    client.post("/api/search", params={"pageSize": 100}, json=_payload())
    client.post("/api/search", params={"pageSize": 100},
                json=_payload(date="2026-09-21"))  # 2ª busca (outro cache key)

    resp = client.get("/api/searches")
    assert resp.status_code == 200
    searches = resp.json()
    assert isinstance(searches, list)  # lista nua (contrato com o webapp)
    assert [s["date"] for s in searches] == ["2026-09-21", DATE]  # mais nova primeiro

    one = client.get("/api/searches", params={"limit": 1}).json()
    assert len(one) == 1 and one[0]["date"] == "2026-09-21"

    # limit acima do teto é CLAMPADO (200 sempre p/ qualquer int):
    many = client.get("/api/searches", params={"limit": 9999}).json()
    assert len(many) == 2
    # limit 0 → clamp p/ 1 (não vira vazio — 200 sempre):
    zero = client.get("/api/searches", params={"limit": 0}).json()
    assert len(zero) == 1


def test_api_searches_entry_shape(client, mocked_search):
    client.post("/api/search", params={"pageSize": 100}, json=_payload())
    entry = client.get("/api/searches").json()[0]
    assert set(entry) == ENTRY_KEYS
    for fonte in entry["por_fonte"]:
        assert set(fonte) == POR_FONTE_KEYS
        assert fonte["status"] in STATUS_VOCAB


# ======================================================================
# M3 — GET /api/events (cauda do JSONL da auditoria, reader existente)
# ======================================================================


def _write_events(tmp_path, n=5, with_bad_line=True):
    """JSONL fake em tmp_path (NÃO o arquivo real — padrão T31): eventos
    ascendentes em ts + linha ilegível (pulada, nunca 500)."""
    lines = [
        json.dumps({"ts": float(i + 1), "event": "success", "source": f"src{i % 4}",
                    "exit": "direct", "identity": i,
                    **({"path": "bff", "duration_s": float(i)} if i % 2 == 0 else {})})
        for i in range(n)
    ]
    if with_bad_line:
        lines.append("{isso não é json")
    lines.append(json.dumps({"ts": 99.0, "event": "bff_drift", "source": "queropassagem",
                             "exit": "direct", "identity": 3,
                             "shape_hash": "9f2ab1", "missing_keys": ["data"]}))
    f = tmp_path / "rotation_events.jsonl"
    f.write_text("\n".join(lines), encoding="utf-8")
    return f


def test_api_events_tail_newest_first(tmp_path, monkeypatch, client):
    """Cauda do JSONL (mesmo leitor do doctor/status — RotationAudit.tail):
    MAIS NOVO primeiro, linha ilegível pulada, campos devolvidos VERBATIM."""
    f = _write_events(tmp_path, n=5)
    monkeypatch.setattr(main, "_AUDIT_EVENTS_PATH", f)

    resp = client.get("/api/events")
    assert resp.status_code == 200
    events = resp.json()
    assert isinstance(events, list)  # lista nua (contrato com o webapp)
    # 5 success + 1 bff_drift (a linha corrompida é pulada, honesto):
    assert [e["ts"] for e in events] == [99.0, 5.0, 4.0, 3.0, 2.0, 1.0]
    # verbatim: bff_drift com shape_hash/missing_keys (campos aditivos T1):
    assert events[0]["event"] == "bff_drift"
    assert events[0]["shape_hash"] == "9f2ab1"
    assert events[0]["missing_keys"] == ["data"]
    # campo opcional ausente segue ausente (o evento i=1/ts=2.0 é ímpar —
    # sem path/duration_s):
    assert "path" not in events[-2]
    assert events[-2]["ts"] == 2.0
    # limit: cauda menor (o tail pega as últimas N LINHAS e aí filtra — a
    # linha corrompida ocupa um slot: 3 linhas = drift + corrompida + s5):
    tail = client.get("/api/events", params={"limit": 3}).json()
    assert [e["ts"] for e in tail] == [99.0, 5.0]


def test_api_events_file_missing(tmp_path, monkeypatch, client):
    """Arquivo ausente → [] honesto (a auditoria só nasce com a
    1ª rotação real), 200 — a postura local do painel."""
    monkeypatch.setattr(main, "_AUDIT_EVENTS_PATH", tmp_path / "inexistente.jsonl")
    resp = client.get("/api/events")
    assert resp.status_code == 200
    assert resp.json() == []


def test_api_events_limit_clamped(tmp_path, monkeypatch, client):
    """limit clampado ao teto do contrato (200): 500 linhas, limit=500 →
    200 eventos; limit=0 → 1."""
    f = _write_events(tmp_path, n=300, with_bad_line=False)
    monkeypatch.setattr(main, "_AUDIT_EVENTS_PATH", f)

    clamped = client.get("/api/events", params={"limit": 500}).json()
    assert len(clamped) == 200
    one = client.get("/api/events", params={"limit": 0}).json()
    assert len(one) == 1


# ======================================================================
# Contrato preservado (o registro é ADITIVO — zero mudança de comportamento)
# ======================================================================


def test_search_contract_unchanged(client, mocked_search, monkeypatch):
    """O shape do POST /api/search segue IDÊNTICO (o buffer não vaza para
    a resposta da busca): chaves do contrato + a mensagem de vazio honesta."""
    resp = client.post("/api/search", params={"pageSize": 100}, json=_payload())
    data = resp.json()
    assert set(data) == {"routes", "total", "page", "pageSize",
                         "return_routes", "return_total"}
    assert data["total"] == 3 and data["return_routes"] == []
    assert "searches" not in data and "events" not in data

    # busca vazia continua com a mensagem honesta (total=0 → message):
    async def all_empty(*args, **kwargs):
        return []

    main._results_cache.clear()
    monkeypatch.setattr(main, "safe_search", all_empty)
    empty = client.post("/api/search", params={"pageSize": 100}, json=_payload())
    assert empty.status_code == 200
    assert empty.json()["total"] == 0
    assert "Nenhuma viagem encontrada" in empty.json()["message"]
    # e a entrada do buffer reflete o vazio (n_total 0, zeros nas fontes):
    entry = main.search_log()[0]
    assert entry["n_total"] == 0
    assert all(f["status"] == "zero" for f in entry["por_fonte"])
