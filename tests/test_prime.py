"""PR-1: `findbus prime` — pré-estoca as top rotas no cache SQLite via o
MESMO pipeline do /api/search (backend.safe_search → scraper com cache).

Pipeline mockado: ``safe_search`` é trocada por um fake que estoca no MESMO
padrão do real (scraper.search() chama cache.set) — zero rede, zero browser,
e o cache apontado para um tmp_path (data/ do repositório nunca é tocada).
"""
import sys
from datetime import date, datetime, timedelta

import pytest

from src import main as cli
from src.cache.sqlite_cache import ScraperCache
from src.core.models import TripSegment
from src.scrapers import ClickBusScraper

ORIGIN = "São Paulo"
DESTINATION = "Rio de Janeiro"
PRIME_DATE = date(2026, 10, 1)


def _trip(origin_city, dest_city, source) -> TripSegment:
    """Mesmo padrão do pipeline real: cache.set recebe TripSegment."""
    departure = datetime(2026, 10, 1, 8, 0)
    return TripSegment(
        origin_city=origin_city,
        destination_city=dest_city,
        departure=departure,
        arrival=departure + timedelta(hours=3),
        price_brl=120.0,
        bus_company="Guaíra",
        source=source,
        booking_url=f"https://exemplo.com.br/reserva-{source}",
    )


@pytest.fixture
def prime_env(monkeypatch, tmp_path):
    """Ambiente isolado do prime: cache tmp + safe_search mockada (chamadas
    registradas em ``calls``; estoca no cache como o pipeline real)."""
    import backend.main as backend_main
    import src.cache.sqlite_cache as cache_module

    cache = ScraperCache(24, db_path=tmp_path / "prime.db")
    monkeypatch.setattr(cache_module, "cache", cache)

    calls: list[dict] = []

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=None, retries=None):
        calls.append({
            "source": scraper.source_name,
            "origin": origin_city.name,
            "dest": dest_city.name,
            "date": travel_date,
        })
        trips = [_trip(origin_city, dest_city, scraper.source_name)]
        cache.set(scraper.source_name, *scraper._cache_key(origin_city, dest_city, travel_date), trips)
        return trips

    monkeypatch.setattr(backend_main, "safe_search", fake_safe_search)
    yield cache, calls, backend_main
    cache.close()


# ---------------------------------------------------------------- execução


def test_prime_stores_top_route_in_cache(prime_env):
    cache, calls, backend_main = prime_env
    rc = cli._prime_run([(ORIGIN, DESTINATION)], PRIME_DATE, force=False)
    assert rc == 0
    # cada fonte habilitada passou uma vez pela perna O->D na data certa:
    enabled = backend_main.get_enabled_scrapers()
    assert len(calls) == len(enabled)
    assert all(c["date"] == PRIME_DATE for c in calls)
    assert {c["source"] for c in calls} == {name for name, _ in enabled}
    # e a entrada ficou FRESCA no cache SQLite (API pública has_fresh_entries):
    sp = backend_main.city_repo.resolve(ORIGIN)
    rj = backend_main.city_repo.resolve(DESTINATION)
    key = ClickBusScraper()._cache_key(sp, rj, PRIME_DATE)
    for name, _ in enabled:
        assert cache.has_fresh_entries(*key, sources=[name]), f"{name} não estocou"


def test_prime_skips_fresh_without_force(prime_env):
    cache, calls, _ = prime_env
    assert cli._prime_run([(ORIGIN, DESTINATION)], PRIME_DATE, force=False) == 0
    first_pass = len(calls)
    assert first_pass > 0
    # segunda rodada: tudo fresco → nada reprocessado
    assert cli._prime_run([(ORIGIN, DESTINATION)], PRIME_DATE, force=False) == 0
    assert len(calls) == first_pass


def test_prime_force_reprocesses_every_source(prime_env):
    cache, calls, _ = prime_env
    cli._prime_run([(ORIGIN, DESTINATION)], PRIME_DATE, force=False)
    first_pass = len(calls)
    # --force: reprocessa todas as fontes (entradas frescas voltam do cache
    # interno do scraper — no mock, a chamada é registrada de novo)
    assert cli._prime_run([(ORIGIN, DESTINATION)], PRIME_DATE, force=True) == 0
    assert len(calls) == first_pass * 2


def test_prime_unknown_city_fails_cleanly(prime_env):
    cache, calls, _ = prime_env
    rc = cli._prime_run([("Cidade Fantasma ZZZ", DESTINATION)], PRIME_DATE, force=False)
    assert rc == 1
    assert calls == []  # a rota mal resolvida não chega no pipeline


def test_prime_no_trips_counts_as_missing(prime_env, monkeypatch):
    """Fonte que devolve [] não estoca nada (mesma regra do pipeline real:
    lista vazia não envenena o cache) — o prime reporta a falha."""
    import backend.main as backend_main

    async def empty_safe_search(scraper, origin_city, dest_city, travel_date,
                                timeout=None, retries=None):
        return []

    monkeypatch.setattr(backend_main, "safe_search", empty_safe_search)
    assert cli._prime_run([(ORIGIN, DESTINATION)], PRIME_DATE, force=False) == 1


# ---------------------------------------------------------------- CLI


def test_prime_default_date_is_tomorrow(prime_env, monkeypatch):
    cache, calls, _ = prime_env
    # UTC-1: "amanhã" sai do relógio central (src.utc.data_hoje_brt, injetada
    # em src.main) — data fixa p/ o teste ser determinístico em qualquer dia.
    fixed = date(2027, 5, 4)
    monkeypatch.setattr(cli, "data_hoje_brt", lambda: fixed)
    assert cli._run_prime(["--routes", f"{ORIGIN} -> {DESTINATION}"]) == 0
    assert {c["date"] for c in calls} == {fixed + timedelta(days=1)}


def test_prime_routes_flag_overrides_default(prime_env):
    cache, calls, _ = prime_env
    rc = cli._run_prime(["--routes", f"{ORIGIN} -> {DESTINATION}",
                        "--date", "2027-02-03", "--force"])
    assert rc == 0
    assert all(c["date"] == date(2027, 2, 3) for c in calls)
    assert {(c["origin"], c["dest"]) for c in calls} == {(ORIGIN, DESTINATION)}


def test_prime_bad_args_exit_nonzero(prime_env):
    # --routes sem par válido e --date malformado: saída 1 sem tocar o pipeline
    assert cli._run_prime(["--routes", "banana"]) == 1
    assert cli._run_prime(["--routes", f"{ORIGIN} -> {DESTINATION}",
                           "--date", "31/02/2027"]) == 1


def test_prime_cli_dispatch(monkeypatch, prime_env):
    """`findbus prime` entra na dispatch do cli_entrypoint (e sys.exit o rc)."""
    argv = ["findbus", "prime", "--routes", f"{ORIGIN} -> {DESTINATION}",
            "--date", "2027-01-01"]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as exc:
        cli.cli_entrypoint()
    assert exc.value.code == 0


# ---------------------------------------------------------------- parser/const


def test_parse_prime_routes():
    pairs = cli._parse_prime_routes("São Paulo -> Rio de Janeiro, Curitiba -> Belo Horizonte")
    assert pairs == [("São Paulo", "Rio de Janeiro"), ("Curitiba", "Belo Horizonte")]
    # par malformado é pulado; o resto segue:
    assert cli._parse_prime_routes("lixo, A -> B,  ") == [("A", "B")]
    assert cli._parse_prime_routes("   ") == []


def test_prime_default_routes_are_top_sp_pairs():
    origins = [o for o, _ in cli.PRIME_DEFAULT_ROUTES]
    dests = [d for _, d in cli.PRIME_DEFAULT_ROUTES]
    assert origins == ["São Paulo"] * 5
    assert dests == ["Rio de Janeiro", "Curitiba", "Belo Horizonte", "Fortaleza", "Porto Alegre"]
