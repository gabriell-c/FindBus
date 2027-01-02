"""Onda de métricas/preços da API (T2 + T7 + T12 + contrato T3).

Domínios cobertos (zero rede — TestClient + mocks + tmp db):

- **T2**: ``GET /api/sources`` ganha ``path_bff_ratio`` + ``p50_latency_s``
  por fonte, agregados da janela recente da auditoria do stealth
  (mesma cauda dos últimos 20 success/failure da success_rate);
- **T7**: tabela append-only ``price_history`` no MESMO db do cache
  (1 linha por scrape bem-sucedido, gravada pelo BaseScraper) +
  ``GET /api/prices/history`` (postura local/efêmera/apagável via wipe,
  mesmas regras de auth dos demais /api);
- **T12**: dedupe P35 funde por (empresa, partida, chegada) — preços que
  divergem acima do threshold (5%) NÃO fundem em silêncio: bloco aditivo
  ``price_conflict`` {price_conflict, preco_min, preco_max, por_fornecedor};
- **Contrato T3**: chaves de rota expõem os campos do TripSegment
  (bus_type/stops/amenities/terminal/original_price_brl) — HIT e MISS
  idênticos, parciais SSE e POST /api/search compatíveis.
"""
import asyncio
import json
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.main import app, city_repo
from backend.security import OPEN_PATHS
from src.cache import sqlite_cache as cache_module
from src.cache.sqlite_cache import ScraperCache
from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper

ORIGIN = "São Paulo"
DESTINATION = "Rio de Janeiro"
DATE = "2026-09-20"


def _make_trip(from_city, to_city, hour, minute, price, source, company, **extra) -> TripSegment:
    departure = datetime(2026, 9, 20, hour, minute)
    return TripSegment(
        origin_city=from_city,
        destination_city=to_city,
        departure=departure,
        arrival=departure + timedelta(minutes=90),
        price_brl=price,
        bus_company=company,
        source=source,
        booking_url=f"https://exemplo.com.br/reserva-{source}",
        **extra,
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
def sp():
    return city_repo.resolve(ORIGIN)


@pytest.fixture
def rj():
    return city_repo.resolve(DESTINATION)


# ======================================================================
# T2 — GET /api/sources: path_bff_ratio + p50_latency_s (aditivo)
# ======================================================================


def test_t2_metrics_reader_aggregates_path_and_latency(tmp_path, monkeypatch):
    """Lê a MESMA janela recente da success_rate: fração de path 'bff' e
    mediana de duration_s, por fonte; eventos sem os campos não entram."""
    import backend.main as m

    events = [
        # clickbus: 3 na janela — 2 bff / 1 browser; durações 1, 3, 2 -> p50 2
        {"ts": 1.0, "event": "success", "source": "clickbus", "path": "bff", "duration_s": 1.0},
        {"ts": 2.0, "event": "success", "source": "clickbus", "path": "browser", "duration_s": 3.0},
        {"ts": 3.0, "event": "success", "source": "clickbus", "path": "bff", "duration_s": 2.0},
        # buser: evento SEM path/duration_s (registro antigo) -> métricas null
        {"ts": 4.0, "event": "success", "source": "buser"},
        # outro tipo de evento: fora da métrica
        {"ts": 5.0, "event": "pair_selected", "source": "clickbus", "path": "bff"},
        {"ts": 6.0, "event": "bff_drift", "source": "clickbus"},
    ]
    audit = tmp_path / "rotation_events.jsonl"
    audit.write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")
    monkeypatch.setattr(m, "_AUDIT_EVENTS_PATH", audit)

    metrics = m._audit_metrics_per_source()
    assert metrics["clickbus"]["path_bff_ratio"] == round(2 / 3, 3)
    assert metrics["clickbus"]["p50_latency_s"] == 2.0
    # fonte com eventos mas sem os campos -> null honesta (não inventada)
    assert metrics["buser"]["path_bff_ratio"] is None
    assert metrics["buser"]["p50_latency_s"] is None


def test_t2_metrics_reader_respects_recent_window(tmp_path, monkeypatch):
    """Janela = últimos 20 success/failure por fonte (mesma cauda da taxa):
    20 browsers antigos + 1 bff recente -> a janela de 20 mais novos pega
    1 bff + 19 browser -> 1/20 = 0.05. Invertido (bff mais antigo): a
    janela tem só browser -> 0.0."""
    import backend.main as m

    old = [{"ts": i, "event": "success", "source": "clickbus", "path": "browser"} for i in range(20)]
    recent = [{"ts": 100.0, "event": "success", "source": "clickbus", "path": "bff"}]
    audit = tmp_path / "rotation_events.jsonl"
    audit.write_text("\n".join(json.dumps(e) for e in old + recent), encoding="utf-8")
    monkeypatch.setattr(m, "_AUDIT_EVENTS_PATH", audit)

    assert m._audit_metrics_per_source()["clickbus"]["path_bff_ratio"] == round(1 / 20, 3)
    # invertido (bff antigo + 20 browser recentes) -> 0.0 (janela é a cauda)
    audit.write_text("\n".join(json.dumps(e) for e in recent + old), encoding="utf-8")
    assert m._audit_metrics_per_source()["clickbus"]["path_bff_ratio"] == 0.0


def test_t2_metrics_reader_missing_or_empty_file(tmp_path, monkeypatch):
    import backend.main as m

    monkeypatch.setattr(m, "_AUDIT_EVENTS_PATH", tmp_path / "inexistente.jsonl")
    assert m._audit_metrics_per_source() == {}
    empty = tmp_path / "vazio.jsonl"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setattr(m, "_AUDIT_EVENTS_PATH", empty)
    assert m._audit_metrics_per_source() == {}


def test_t2_sources_endpoint_exposes_metrics_additively(client, monkeypatch):
    """As chaves antigas seguem no MESMO shape (SourcesPanel do webapp);
    path_bff_ratio/p50_latency_s entram aditivas (null quando ausente)."""
    import backend.main as m

    def fake_metrics():
        return {"clickbus": {"path_bff_ratio": 0.75, "p50_latency_s": 1.5}}

    with _patch_metric_helpers(m, fake_metrics):
        data = client.get("/api/sources").json()
    by_name = {s["name"]: s for s in data["sources"]}
    # shape antigo intacto (consumo existente do webapp):
    for s in data["sources"]:
        for key in ("name", "enabled", "priority", "last_success", "success_rate"):
            assert key in s
    # métrica nova presente e casando com o leitor:
    assert by_name["clickbus"]["path_bff_ratio"] == 0.75
    assert by_name["clickbus"]["p50_latency_s"] == 1.5
    # fonte FORA das métricas -> null (não omitida — aditivo constante):
    assert by_name["flixbus"]["path_bff_ratio"] is None
    assert by_name["flixbus"]["p50_latency_s"] is None


def test_t2_sources_endpoint_null_metrics_when_no_state(client, monkeypatch):
    import backend.main as m

    with _patch_metric_helpers(m, lambda: {}):
        data = client.get("/api/sources").json()
    for s in data["sources"]:
        assert s["path_bff_ratio"] is None
        assert s["p50_latency_s"] is None


class _patch_metric_helpers:
    """Context manager: troca _last_success_per_source/_success_rate_per_source/
    _audit_metrics_per_source — hermeticidade total do /api/sources."""

    def __init__(self, m, metrics_fn):
        self.m = m
        self.metrics_fn = metrics_fn
        self._saved = None

    def __enter__(self):
        self._saved = (
            self.m._last_success_per_source,
            self.m._success_rate_per_source,
            self.m._audit_metrics_per_source,
        )
        self.m._last_success_per_source = lambda: {}
        self.m._success_rate_per_source = lambda: {}
        self.m._audit_metrics_per_source = self.metrics_fn
        return self

    def __exit__(self, *exc):
        (self.m._last_success_per_source,
         self.m._success_rate_per_source,
         self.m._audit_metrics_per_source) = self._saved
        return False


# ======================================================================
# T7 — tabela price_history (mesmo db do cache) + GET /api/prices/history
# ======================================================================


def _probe_segments(from_city: City, to_city: City, prices: list[float]) -> list[TripSegment]:
    """Trechos de probe com a mesma empresa/horários (só preços variam)."""
    return [
        _make_trip(from_city, to_city, 8, 0, price, "probe", "Guaíra")
        for price in prices
    ]


def test_t7_record_price_history_appends_rows(tmp_path):
    cache = ScraperCache(24, db_path=tmp_path / "t7.db")
    sp = City(name="SP", state="SP", lat=-23.5, lon=-46.6)
    rj = City(name="RJ", state="RJ", lat=-22.9, lon=-43.2)
    try:
        key = ("sp", "rj", DATE)
        cache.record_price_history("probe", *key, _probe_segments(sp, rj, [150.0, 100.0, 120.0]))
        rows = cache.price_history_since("sp", "rj", 0.0)
        assert len(rows) == 1
        row = rows[0]
        assert row["source"] == "probe"
        assert row["travel_date"] == DATE
        assert row["min_price_brl"] == 100.0
        assert row["avg_price_brl"] == round(370.0 / 3, 2)
        assert row["n_segments"] == 3
        # append-only: segunda coleta = segunda linha (não upsert)
        cache.record_price_history("probe", *key, _probe_segments(sp, rj, [90.0]))
        assert len(cache.price_history_since("sp", "rj", 0.0)) == 2
        # vazio não grava
        cache.record_price_history("probe", *key, [])
        assert len(cache.price_history_since("sp", "rj", 0.0)) == 2
        # janela: ts retrodatado cai FORA
        from src import utc as _utc
        old_ts = _utc.agora_utc() - 400 * 86400
        assert cache.price_history_since("sp", "rj", _utc.agora_utc() - 30 * 86400)
        cache.conn.execute("UPDATE price_history SET ts = ?", (old_ts,))
        cache.conn.commit()
        assert cache.price_history_since("sp", "rj", _utc.agora_utc() - 30 * 86400) == []
    finally:
        cache.close()


class _ProbeScraper(BaseScraper):
    """Scraper mínimo: só o _search (dados injetados) — zero browser/rede."""

    source_name = "probe"

    def __init__(self) -> None:
        self.trips: list[TripSegment] = []

    async def _search(self, origin, destination, travel_date):
        return list(self.trips)

    def _build_search_url(self, origin, destination, travel_date) -> str:
        return ""


def test_t7_successful_search_records_price_history(tmp_path, monkeypatch):
    """BaseScraper: scrape bem-sucedido (cache miss) grava cache + 1 linha de
    price_history; o hit subsequente não re-grava (ponto novo só em coleta)."""
    db = tmp_path / "t7_flow.db"
    cache = ScraperCache(24, db_path=db)
    monkeypatch.setattr(cache_module, "cache", cache)
    sp = City(name="SP", state="SP", lat=-23.5, lon=-46.6)
    rj = City(name="RJ", state="RJ", lat=-22.9, lon=-43.2)
    scraper = _ProbeScraper()
    scraper.trips = _probe_segments(sp, rj, [110.0, 95.0])
    try:
        trips = asyncio.run(scraper.search(sp, rj, date(2026, 9, 20)))
        assert [t.price_brl for t in trips] == [110.0, 95.0]
        # chave canônica do cache (slug_clickbus ausente -> nome):
        rows = cache.price_history_since("SP", "RJ", 0.0)
        assert len(rows) == 1
        row = rows[0]
        assert (row["source"], row["origin"], row["destination"], row["travel_date"]) == \
            ("probe", "SP", "RJ", DATE)
        assert row["min_price_brl"] == 95.0
        assert row["avg_price_brl"] == 102.5
        assert row["n_segments"] == 2
        # cache HIT: mesmo dado de volta, sem nova linha
        trips2 = asyncio.run(scraper.search(sp, rj, date(2026, 9, 20)))
        assert [t.price_brl for t in trips2] == [110.0, 95.0]
        assert len(cache.price_history_since("SP", "RJ", 0.0)) == 1
    finally:
        cache.close()


def _cache_keys(sp: City, rj: City) -> tuple[str, str, str]:
    """Chaves que o BaseScraper usa no cache/price_history (slug_clickbus)."""
    from src.scrapers import ClickBusScraper
    return ClickBusScraper()._cache_key(sp, rj, date(2026, 9, 20))


def test_t7_price_history_endpoint_returns_seeded_rows(client, tmp_path, monkeypatch, sp, rj):
    db = tmp_path / "t7_api.db"
    cache = ScraperCache(24, db_path=db)
    monkeypatch.setattr(cache_module, "cache", cache)
    # chaves EXATAS que o scraper escreve (slug_clickbus das cidades do db):
    origin_key, dest_key, date_key = _cache_keys(sp, rj)
    cache.record_price_history("clickbus", origin_key, dest_key, date_key,
                               _probe_segments(sp, rj, [150.0, 120.0]))
    cache.record_price_history("buser", origin_key, dest_key, date_key,
                               _probe_segments(sp, rj, [140.0]))
    try:
        resp = client.get("/api/prices/history",
                          params={"origin": ORIGIN, "destination": DESTINATION})
        assert resp.status_code == 200
        body = resp.json()
        assert body["origin"] == ORIGIN and body["destination"] == DESTINATION
        assert body["count"] == 2
        assert len(body["entries"]) == 2
        entries = body["entries"]
        assert {e["source"] for e in entries} == {"clickbus", "buser"}
        clickbus = next(e for e in entries if e["source"] == "clickbus")
        assert clickbus["min_price_brl"] == 120.0  # min(150, 120)
        assert clickbus["avg_price_brl"] == 135.0
        assert clickbus["n_segments"] == 2
        # ts sai em ISO UTC (relógio central)
        datetime.fromisoformat(clickbus["ts"])  # válido
        assert clickbus["ts"].endswith("+00:00")
        assert clickbus["travel_date"] == DATE
    finally:
        cache.close()


def test_t7_price_history_endpoint_days_window_filters(client, tmp_path, monkeypatch, sp, rj):
    """days=N recorta por ts: linha fora da janela não aparece; pair sem
    linhas -> entries [] honesto (não 404 — a rota pode ser inédita)."""
    db = tmp_path / "t7_window.db"
    cache = ScraperCache(24, db_path=db)
    monkeypatch.setattr(cache_module, "cache", cache)
    origin_key, dest_key, date_key = _cache_keys(sp, rj)
    cache.record_price_history("clickbus", origin_key, dest_key, date_key,
                               _probe_segments(sp, rj, [150.0]))
    try:
        from src import utc as _utc
        assert client.get("/api/prices/history",
                          params={"origin": ORIGIN, "destination": DESTINATION,
                                  "days": 30}).json()["count"] == 1
        # retrodata 40 dias -> fora de days=30, dentro de days=60
        cache.conn.execute("UPDATE price_history SET ts = ?",
                           (_utc.agora_utc() - 40 * 86400,))
        cache.conn.commit()
        assert client.get("/api/prices/history",
                          params={"origin": ORIGIN, "destination": DESTINATION,
                                  "days": 30}).json()["count"] == 0
        assert client.get("/api/prices/history",
                          params={"origin": ORIGIN, "destination": DESTINATION,
                                  "days": 60}).json()["count"] == 1
        # par sem nenhuma linha local:
        empty = client.get("/api/prices/history",
                           params={"origin": ORIGIN, "destination": "Curitiba"})
        assert empty.status_code == 200
        assert empty.json()["entries"] == []
        assert empty.json()["count"] == 0
    finally:
        cache.close()


def test_t7_price_history_endpoint_requires_api_key(client, monkeypatch, tmp_path, sp, rj):
    """Mesmas regras de auth dos demais /api: o caminho NÃO é aberto."""
    assert "/api/prices/history" not in OPEN_PATHS
    monkeypatch.setenv("FINDBUS_API_KEY", "chave-secreta")
    db = tmp_path / "t7_auth.db"
    cache = ScraperCache(24, db_path=db)
    monkeypatch.setattr(cache_module, "cache", cache)
    try:
        params = {"origin": ORIGIN, "destination": DESTINATION}
        denied = client.get("/api/prices/history", params=params)
        assert denied.status_code == 401
        wrong = client.get("/api/prices/history",
                           headers={"X-API-Key": "errada"}, params=params)
        assert wrong.status_code == 401
        ok = client.get("/api/prices/history",
                        headers={"X-API-Key": "chave-secreta"}, params=params)
        assert ok.status_code == 200
        assert ok.json()["entries"] == []
    finally:
        cache.close()


def test_t7_price_history_wipe_covers_the_table():
    """Postura documentada: o canal de eliminação (findbus wipe) cobre
    data/*.db — o MESMO arquivo da tabela price_history."""
    from src.main import wipe_targets
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        data = Path(tmp) / "data"
        data.mkdir()
        (data / "scraper_cache.db").write_bytes(b"")
        targets = wipe_targets(data)
        assert any(t.name == "scraper_cache.db" for t in targets), (
            "o wipe não cobre o db do cache — a tabela price_history escaparia da eliminação"
        )


# ======================================================================
# T12 — dedupe: conflito de preço acima do threshold não funde em silêncio
# ======================================================================


def _route(price, source, company="Guaíra", departure="2026-09-20T08:00:00",
           arrival="2026-09-20T09:30:00") -> dict:
    return {
        "type": "direct", "is_direct": True, "is_hub": False,
        "origin": ORIGIN, "destination": DESTINATION,
        "departure": departure, "arrival": arrival,
        "duration_minutes": 90.0, "price_brl": price,
        "bus_company": company, "source": source,
        "booking_url": "https://exemplo.com.br",
    }


def test_t12_identical_prices_merge_silently():
    """Mesmo (empresa, dep, arr) com preços iguais (ou <= threshold): fusão
    antiga — 1 rota, também_providers, SEM bloco price_conflict."""
    routes = [
        _route(100.0, "clickbus"),
        _route(100.0, "buser"),
    ]
    out = main._dedupe_routes(routes)
    assert len(out) == 1
    assert out[0]["also_providers"] == ["clickbus", "buser"]
    assert "price_conflict" not in out[0]
    # 4% de divergência continua dentro do threshold de 5%:
    out = main._dedupe_routes([_route(100.0, "clickbus"), _route(104.0, "buser")])
    assert len(out) == 1 and "price_conflict" not in out[0]
    assert out[0]["price_brl"] == 100.0  # vencedora = a mais barata
    # fronteira: 5% exato NÃO estoura (condição é estrita):
    out = main._dedupe_routes([_route(100.0, "clickbus"), _route(105.0, "buser")])
    assert "price_conflict" not in out[0]


def test_t12_divergent_prices_mark_price_conflict():
    """> 5% de divergência: a fusão NÃO é silenciosa — a vencedora (mais
    barata) carrega o bloco aditivo {price_conflict, preco_min, preco_max,
    por_fornecedor} (menor preço de cada fornecedor no grupo)."""
    out = main._dedupe_routes([
        _route(110.0, "buser"),
        _route(100.0, "clickbus"),
    ])
    assert len(out) == 1
    assert out[0]["price_brl"] == 100.0  # vencedora = mais barata
    assert out[0]["also_providers"] == ["buser", "clickbus"]
    assert out[0]["price_conflict"] == {
        "price_conflict": True,
        "preco_min": 100.0,
        "preco_max": 110.0,
        "por_fornecedor": {"buser": 110.0, "clickbus": 100.0},
    }


def test_t12_unique_routes_have_no_conflict_block():
    """Rota única (grupo de 1) e empresas/horários distintos: nada marcado."""
    out = main._dedupe_routes([
        _route(100.0, "clickbus"),
        _route(90.0, "buser", company="1001", arrival="2026-09-20T10:00:00"),
    ])
    assert len(out) == 2
    assert all("price_conflict" not in r for r in out)


def test_t12_conflict_survives_cache_hit(client, sp, rj, monkeypatch):
    """O bloco é re-derivado no dedupe dos DOIS caminhos (MISS e HIT) —
    o raw espelhado no cache em memória não precisa carregá-lo."""
    trips = [
        _make_trip(sp, rj, 8, 0, 110.0, "buser", "Guaíra"),
        _make_trip(sp, rj, 8, 0, 100.0, "clickbus", "Guaíra"),
    ]

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        return list(trips)

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    payload = {"origin": ORIGIN, "destination": DESTINATION, "date": DATE}
    r1 = client.post("/api/search", params={"pageSize": 100}, json=payload)
    assert r1.status_code == 200
    routes1 = r1.json()["routes"]
    conflict = [r for r in routes1 if r.get("price_conflict")]
    assert len(conflict) == 1
    assert conflict[0]["price_conflict"]["por_fornecedor"] == \
        {"buser": 110.0, "clickbus": 100.0}

    r2 = client.post("/api/search", params={"pageSize": 100}, json=payload)  # HIT
    routes2 = r2.json()["routes"]
    assert routes1 == routes2  # HIT == MISS (shape aditivo idêntico)
    assert routes2[0]["price_conflict"]["preco_max"] == 110.0


# ======================================================================
# CONTRATO T3 — campos de TripSegment nas rotas (aditivo)
# ======================================================================


def test_contract_keys_expose_model_fields():
    """T3/contrato: as chaves novas do contrato existem no modelo
    TripSegment (guarda contra campo fantasma no contrato)."""
    for field in ("bus_type", "stops", "amenities", "terminal", "original_price_brl"):
        assert field in TripSegment.model_fields
        assert field in main._ROUTE_CONTRACT_KEYS
    assert "price_conflict" in main._ROUTE_CONTRACT_KEYS


def test_direct_routes_carry_t3_fields(client, sp, rj, monkeypatch):
    """A rota direta (e as pernas de escala) expõem os dados do trecho já
    pagos pelas BFFs; fonte sem o dado -> None/[] (chave sempre presente)."""
    rich = _make_trip(sp, rj, 8, 0, 150.0, "deonibus", "Itaó",
                      bus_type="Leito", stops=["Campinas"], amenities=["wi-fi", "restroom"],
                      terminal="Rodoviária Tietê", original_price_brl=180.0)
    plain = _make_trip(sp, rj, 21, 0, 99.9, "buser", "1001")

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        src = scraper.source_name
        return [rich] if src == "deonibus" else ([plain] if src == "buser" else [])

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    resp = client.post("/api/search", params={"pageSize": 100},
                       json={"origin": ORIGIN, "destination": DESTINATION, "date": DATE})
    assert resp.status_code == 200
    by_price = {r["price_brl"]: r for r in resp.json()["routes"]}
    rich_route = by_price[150.0]
    assert rich_route["bus_type"] == "Leito"
    assert rich_route["stops"] == ["Campinas"]
    assert rich_route["amenities"] == ["wi-fi", "restroom"]
    assert rich_route["terminal"] == "Rodoviária Tietê"
    assert rich_route["original_price_brl"] == 180.0
    # fonte sem o dado: chaves presentes com default (None/[])
    plain_route = by_price[99.9]
    assert plain_route["bus_type"] is None
    assert plain_route["stops"] == []
    assert plain_route["amenities"] == []
    assert plain_route["terminal"] is None
    assert plain_route["original_price_brl"] is None


def test_combined_route_legs_carry_t3_fields(client, sp, rj, monkeypatch):
    """Pernas da escala combinada também expõem os campos (idêntico shape
    no caminho HIT — o raw espelha o formatter)."""
    from src.core.distance import filter_viable_hubs
    hub = filter_viable_hubs(sp, rj, city_repo.get_hub_cities())[0]
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [hub])
    leg1_rich = _make_trip(sp, hub, 8, 0, 60.0, "clickbus", "Guaíra",
                           bus_type="Rodoviário", terminal="Tietê")
    leg2_plain = _make_trip(hub, rj, 11, 0, 80.0, "clickbus", "Guaíra")  # espera 90 min (45/240)

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        if origin_city.name == ORIGIN and dest_city.name == hub.name:
            return [leg1_rich]
        if dest_city.name == DESTINATION and origin_city.name == hub.name:
            return [leg2_plain]
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    resp = client.post("/api/search", params={"pageSize": 100},
                       json={"origin": ORIGIN, "destination": DESTINATION, "date": DATE})
    combined = [r for r in resp.json()["routes"] if r["type"] == "combined"]
    assert combined, "esperava rota de escala via hub"
    legs = combined[0]["legs"]
    assert legs[0]["bus_type"] == "Rodoviário"
    assert legs[0]["terminal"] == "Tietê"
    assert legs[1]["bus_type"] is None
    assert legs[1]["amenities"] == []
    # HIT: mesmo shape (o raw espelhou os campos — BE-4 preservado)
    resp2 = client.post("/api/search", params={"pageSize": 100},
                       json={"origin": ORIGIN, "destination": DESTINATION, "date": DATE})
    assert resp2.json()["routes"] == resp.json()["routes"]


def test_sse_partial_and_done_carry_t3_fields(client, sp, rj, monkeypatch):
    """SSE: os partials (formatter compartilhado ST-1) e o done carregam os
    campos novos — o payload final segue IDÊNTICO ao POST (compatível)."""
    rich = _make_trip(sp, rj, 8, 0, 150.0, "clickbus", "Guaíra",
                      bus_type="Leito", amenities=["wi-fi"])

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        return [rich] if scraper.source_name == "clickbus" else []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    text = client.get("/api/search/stream",
                      params={"origin": ORIGIN, "destination": DESTINATION, "date": DATE}).text
    events = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        name = data = None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        events.append((name, data))
    partials = [d for n, d in events if n == "partial"]
    done = next(d for n, d in events if n == "done")
    assert partials and done
    partial_routes = [r for p in partials for r in p["routes"]]
    assert any(r["bus_type"] == "Leito" and r["amenities"] == ["wi-fi"] for r in partial_routes)
    for r in done["routes"]:
        for key in ("bus_type", "stops", "amenities", "terminal", "original_price_brl"):
            assert key in r
    # done == corpo do POST (rollback intacto, com os campos novos do lado)
    post = client.post("/api/search",
                       json={"origin": ORIGIN, "destination": DESTINATION, "date": DATE})
    assert post.json() == done


# ======================================================================
# Item 2 — evento SSE inicial "start" (orçamento global, aditivo)
# ======================================================================


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    """Parse do stream no padrão do P5/test_streaming (blocos vazios; cada
    quadro tem 1 linha event: + 1 linha data:)."""
    events: list[tuple[str, dict]] = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        name = data = None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        events.append((name, data))
    return events


def test_sse_start_event_is_first_with_global_budget(client, sp, rj, monkeypatch):
    """Item 2: o 1º quadro do stream é 'start' com o orçamento global em
    segundos — ANTES de qualquer partial e do evento final; o shape de
    partial/done/error segue inalterado (aditivo p/ o consumidor)."""
    import src.config

    rich = _make_trip(sp, rj, 8, 0, 150.0, "clickbus", "Guaíra")

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        return [rich] if scraper.source_name == "clickbus" else []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    monkeypatch.setattr(src.config.settings.scraping, "search_deadline_seconds", 123)

    text = client.get("/api/search/stream",
                      params={"origin": ORIGIN, "destination": DESTINATION, "date": DATE}).text
    events = _parse_sse(text)
    assert events, "stream vazio"
    first_name, first_data = events[0]
    assert first_name == "start"
    assert first_data == {"deadline_s": 123}
    # start é o ÚNICO evento antes dos partials; o final segue 'done'
    names = [n for n, _ in events]
    assert names.count("start") == 1
    assert names[-1] == "done"
    assert all(n in ("partial",) for n in names[1:-1])
    assert "done" not in names[:-1] and "error" not in names[:-1]


def test_sse_start_event_on_validation_error(client, monkeypatch):
    """Item 2: o 'start' sai mesmo no caminho de erro de validação — o
    orçamento é conhecido ANTES de rodar o pipeline (1º quadro garantido)."""
    import src.config

    monkeypatch.setattr(src.config.settings.scraping, "search_deadline_seconds", 240)
    text = client.get("/api/search/stream",
                      params={"origin": "Cidade Que Não Existe Zé",
                              "destination": DESTINATION, "date": DATE}).text
    events = _parse_sse(text)
    assert [n for n, _ in events] == ["start", "error"]
    assert events[0][1] == {"deadline_s": 240}
    assert "error" in events[1][1]


def test_sse_start_event_cache_hit_no_partials(client, sp, rj, monkeypatch):
    """Item 2: no cache HIT (sem partials) o stream é exatamente
    [start, done] — a abertura continua o 1º quadro em todo caminho."""
    rich = _make_trip(sp, rj, 8, 0, 150.0, "clickbus", "Guaíra")

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=45.0, retries=2):
        return [rich] if scraper.source_name == "clickbus" else []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    monkeypatch.setattr(city_repo, "get_hub_cities", lambda: [])
    params = {"origin": ORIGIN, "destination": DESTINATION, "date": DATE}

    events1 = _parse_sse(client.get("/api/search/stream", params=params).text)
    assert [n for n, _ in events1][0] == "start"  # MISS: start + partials + done
    assert "partial" in [n for n, _ in events1]

    events2 = _parse_sse(client.get("/api/search/stream", params=params).text)  # HIT
    assert [n for n, _ in events2] == ["start", "done"]
    done1 = next(d for n, d in events1 if n == "done")
    done2 = next(d for n, d in events2 if n == "done")
    assert done1 == done2  # HIT == MISS (shape intacto)
