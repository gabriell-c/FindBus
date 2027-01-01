"""T6: `findbus prime --smart` — rotas derivadas do histórico de preço
(tabela price_history do cache SQLite, T7), + `--days N` (semeia N datas a
partir da base).

Hermetic: o cache aponta p/ tmp_path; o histórico é inserido direto na
tabela (mesmo schema T7); o `safe_search` é mockado no padrão do
test_prime.py (devolve trechos que o fake estoca no cache) — zero
rede/browser.
"""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from src import main as cli
from src.cache.sqlite_cache import ScraperCache
from src.cli_prime import history_route_keys, smart_prime_routes
from src.core.models import City, TripSegment

DAY = 86400.0
NOW = 1_800_000_000.0  # relógio fixo p/ a matemática de recência ser determinística
ORIGIN = "São Paulo"
DESTINATION = "Rio de Janeiro"


def _make_cache(tmp_path, rows):
    """Cache tmp com linhas de price_history já inseridas.

    ``rows``: lista de (source, origin, destination, travel_date, ts)."""
    cache = ScraperCache(6, db_path=tmp_path / "c.db")
    for source, origin, destination, travel_date, ts in rows:
        cache.conn.execute(
            "INSERT INTO price_history (source, origin, destination, travel_date, ts, "
            "min_price_brl, avg_price_brl, n_segments) VALUES (?, ?, ?, ?, ?, 100.0, 120.0, 1)",
            (source, origin, destination, travel_date, ts),
        )
    cache.conn.commit()
    return cache


# ---------------------------------------------------------------- ranking


def test_history_route_keys_rank_by_recency_and_use(tmp_path):
    rows = [
        ("clickbus", "a-b", "c-d", "2027-01-01", NOW - 30 * DAY),   # (A,C): 1 linha antiga
        ("clickbus", "a-b", "c-d", "2027-01-05", NOW - 2 * DAY),    # (A,C): 1 linha recente
        ("buser", "e-f", "g-h", "2027-01-10", NOW - 1 * DAY),       # (E,G): 1 linha mais recente
        ("buson", "i-j", "k-l", "2027-01-12", NOW - 90 * DAY),      # (I,K): muito antigo
    ]
    cache = _make_cache(tmp_path, rows)
    ranked = history_route_keys(cache.db_path, top=5, now=NOW)
    assert [k[:2] for k in ranked] == [("a-b", "c-d"), ("e-f", "g-h"), ("i-j", "k-l")]
    # peso por recência + uso: (A,C) acumula 2 linhas e bate (E,G); (I,K) despenca
    assert ranked[0][2] > ranked[1][2] > ranked[2][2]
    cache.close()


def test_history_route_keys_top_and_deterministic(tmp_path):
    cache = _make_cache(tmp_path, [
        ("clickbus", "z", "y", "2027-01-01", NOW - 1 * DAY),
        ("clickbus", "a", "b", "2027-01-01", NOW - 1 * DAY),  # empate de peso: alfabético
        ("clickbus", "m", "n", "2027-01-01", NOW - 1 * DAY),
    ])
    assert [k[:2] for k in history_route_keys(cache.db_path, top=2, now=NOW)] == [("a", "b"), ("m", "n")]
    cache.close()


@pytest.mark.parametrize("setup", ["missing", "empty"])
def test_history_route_keys_no_history_returns_empty(tmp_path, setup):
    if setup == "missing":
        assert history_route_keys(tmp_path / "nao-existe.db", now=NOW) == []
    else:
        cache = _make_cache(tmp_path, [])
        assert history_route_keys(cache.db_path, now=NOW) == []
        cache.close()


# ---------------------------------------------------------------- resolução p/ nomes


def _fake_repo(cities):
    """Repo fake com a MESMA superfície que smart_prime_routes usa
    (``.cities`` + ``.resolve``)."""
    return SimpleNamespace(
        cities=cities,
        resolve=lambda q: next((c for c in cities if c.name.lower() == str(q).lower()), None),
    )


def test_smart_prime_routes_resolves_slugs_to_city_names(tmp_path):
    sp = City(name="São Paulo", state="SP", latitude=-23.5, longitude=-46.6,
              slug_clickbus="sao-paulo-sp-todos")
    rj = City(name="Rio de Janeiro", state="RJ", latitude=-22.9, longitude=-43.1,
              slug_clickbus="rio-de-janeiro-rj-todos")
    cache = _make_cache(tmp_path, [
        ("clickbus", "sao-paulo-sp-todos", "rio-de-janeiro-rj-todos", "2027-01-01", NOW - 1 * DAY),
    ])
    routes = smart_prime_routes(cache.db_path, top=5, now=NOW, repo=_fake_repo([sp, rj]))
    assert routes == [("São Paulo", "Rio de Janeiro")]
    cache.close()


def test_smart_prime_routes_unresolvable_key_stays_raw(tmp_path):
    cache = _make_cache(tmp_path, [
        ("clickbus", "slug-desconhecido-x", "slug-desconhecido-y", "2027-01-01", NOW - 1 * DAY),
    ])
    routes = smart_prime_routes(cache.db_path, top=5, now=NOW, repo=_fake_repo([]))
    assert routes == [("slug-desconhecido-x", "slug-desconhecido-y")]
    cache.close()


def test_smart_prime_routes_empty_history(tmp_path):
    cache = _make_cache(tmp_path, [])
    assert smart_prime_routes(cache.db_path, now=NOW, repo=_fake_repo([])) == []
    cache.close()


# ---------------------------------------------------------------- integração c/ _run_prime


@pytest.fixture
def prime_env(tmp_path, monkeypatch):
    """Ambiente isolado do prime --smart: cache tmp + safe_search fake que
    estoca no cache (mesmo padrão do test_prime.py)."""
    import backend.main as backend_main
    import src.cache.sqlite_cache as cache_module

    cache = ScraperCache(24, db_path=tmp_path / "prime.db")
    monkeypatch.setattr(cache_module, "cache", cache)
    calls: list[dict] = []

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=None, retries=None):
        departure = datetime(2027, 1, 1, 8, 0)
        trip = TripSegment(
            origin_city=origin_city, destination_city=dest_city,
            departure=departure, arrival=departure + timedelta(hours=3),
            price_brl=120.0, bus_company="Guaíra", source=scraper.source_name,
            booking_url=f"https://exemplo.com.br/{scraper.source_name}",
        )
        cache.set(scraper.source_name, *scraper._cache_key(origin_city, dest_city, travel_date), [trip])
        calls.append({"source": scraper.source_name, "origin": origin_city.name,
                     "dest": dest_city.name, "date": travel_date})
        return [trip]

    monkeypatch.setattr(backend_main, "safe_search", fake_safe_search)
    yield SimpleNamespace(cache=cache, calls=calls)
    cache.close()


def test_run_prime_smart_uses_history_routes(monkeypatch, prime_env, tmp_path):
    """--smart: as rotas vêm do smart_prime_routes (mockado p/ lista fixa)
    e entram no pipeline (não as 5 fixas)."""
    import src.cli_prime as cli_prime

    seen: dict = {}

    def fake_smart(db_path, top=5, **kw):
        seen.update(db_path=db_path, top=top)
        return [(ORIGIN, DESTINATION)]

    monkeypatch.setattr(cli_prime, "smart_prime_routes", fake_smart)
    rc = cli._run_prime(["--smart"])
    assert rc == 0
    assert seen["top"] == 5
    assert seen["db_path"] == prime_env.cache.db_path
    assert {(c["origin"], c["dest"]) for c in prime_env.calls} == {(ORIGIN, DESTINATION)}


def test_run_prime_smart_top_flag(monkeypatch, prime_env):
    import src.cli_prime as cli_prime

    seen: dict = {}

    def fake_smart(db_path, top=5, **kw):
        seen.update(top=top)
        return [(ORIGIN, DESTINATION)]

    monkeypatch.setattr(cli_prime, "smart_prime_routes", fake_smart)
    assert cli._run_prime(["--smart", "--top", "7"]) == 0
    assert seen["top"] == 7


def test_run_prime_smart_falls_back_to_defaults_without_history(monkeypatch, prime_env, capsys):
    """Sem histórico → aviso + as 5 rotas fixas do PR-1."""
    import src.cli_prime as cli_prime

    monkeypatch.setattr(cli_prime, "smart_prime_routes", lambda *a, **kw: [])
    rc = cli._run_prime(["--smart"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "sem histórico" in out and "rotas fixas" in out
    # fallback = as 5 fixas do PR-1
    assert len({(c["origin"], c["dest"]) for c in prime_env.calls}) == len(cli.PRIME_DEFAULT_ROUTES)


def test_run_prime_manual_routes_beat_smart(monkeypatch, prime_env):
    """--routes manual continua valendo: com --smart presente, o manual vence
    e o smart_prime_routes NUNCA é chamado."""
    import src.cli_prime as cli_prime

    def boom(*a, **kw):
        raise AssertionError("smart não deve rodar com --routes manual")

    monkeypatch.setattr(cli_prime, "smart_prime_routes", boom)
    rc = cli._run_prime(["--smart", "--routes", f"{ORIGIN} -> {DESTINATION}"])
    assert rc == 0
    assert {(c["origin"], c["dest"]) for c in prime_env.calls} == {(ORIGIN, DESTINATION)}


def test_run_prime_days_two_seeds_tomorrow_and_day_after(monkeypatch, prime_env):
    """--days 2: duas datas (amanhã e depois de amanhã), base padrão intacta."""
    monkeypatch.setattr(cli, "data_hoje_brt", lambda: date(2027, 5, 4))
    rc = cli._run_prime(["--routes", f"{ORIGIN} -> {DESTINATION}", "--days", "2"])
    assert rc == 0
    assert {c["date"] for c in prime_env.calls} == {date(2027, 5, 5), date(2027, 5, 6)}


def test_run_prime_days_with_explicit_date_base(monkeypatch, prime_env):
    """--date vira a BASE da janela --days."""
    monkeypatch.setattr(cli, "data_hoje_brt", lambda: date(2027, 1, 1))
    rc = cli._run_prime(["--routes", f"{ORIGIN} -> {DESTINATION}",
                        "--date", "2027-03-01", "--days", "3"])
    assert rc == 0
    assert {c["date"] for c in prime_env.calls} == {date(2027, 3, 1), date(2027, 3, 2), date(2027, 3, 3)}


def test_run_prime_days_zero_clamps_to_one(monkeypatch, prime_env):
    """--days 0/negativo volta ao padrão (1 data) — nunca semeia menos que a base."""
    monkeypatch.setattr(cli, "data_hoje_brt", lambda: date(2027, 5, 4))
    cli._run_prime(["--routes", f"{ORIGIN} -> {DESTINATION}", "--days", "0"])
    assert {c["date"] for c in prime_env.calls} == {date(2027, 5, 5)}
