"""T11 (metade CLI): `findbus watch add/list/check/remove` — alertas de
preço locais (a metade API vive em tests/test_watches.py).

Hermetic: o cache aponta p/ tmp_path (monkeypatch do singleton); o
`--refresh` mocka o `safe_search` no padrão do test_cli_prime.py — zero
rede/browser.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src import main as cli
from src.cache.sqlite_cache import ScraperCache
from src.cli_watch import WATCHES_MAX, main as watch_main
from src.core.models import City, TripSegment

ORIGIN = "São Paulo"
DESTINATION = "Rio de Janeiro"
TRAVEL_DATE = "2031-07-10"


@pytest.fixture
def watch_env(tmp_path, monkeypatch):
    """Cache tmp com watches + price_history (o MESMO db do endpoint) e
    `safe_search` fake que REGISTRA no histórico (mesmo efeito do
    pipeline real, hermetic)."""
    import backend.main as backend_main
    import src.cache.sqlite_cache as cache_module

    cache = ScraperCache(24, db_path=tmp_path / "watches.db")
    monkeypatch.setattr(cache_module, "cache", cache)
    calls: list[dict] = []

    async def fake_safe_search(scraper, origin_city, dest_city, travel_date,
                               timeout=None, retries=None):
        from datetime import datetime
        dep_date = datetime.fromisoformat(f"{travel_date.isoformat()}T08:00:00")
        trip = TripSegment(
            origin_city=origin_city, destination_city=dest_city,
            departure=dep_date, arrival=dep_date,
            price_brl=110.0, bus_company="Guaíra", source=scraper.source_name,
            booking_url=f"https://exemplo.com.br/{scraper.source_name}",
        )
        cache.record_price_history(
            scraper.source_name,
            getattr(origin_city, "slug_clickbus", None) or origin_city.name,
            getattr(dest_city, "slug_clickbus", None) or dest_city.name,
            travel_date.isoformat(),
            [trip],
        )
        calls.append({"origin": origin_city.name, "dest": dest_city.name,
                     "date": travel_date})
        return [trip]

    monkeypatch.setattr(backend_main, "safe_search", fake_safe_search)
    return SimpleNamespace(cache=cache, calls=calls)


def _city_key(name: str) -> str:
    """Chave canônica que o add grava (slug_clickbus da cidade do catálogo)."""
    from src.core.distance import CityRepository
    city = CityRepository().resolve(name)
    return getattr(city, "slug_clickbus", None) or city.name


# ---------------------------------------------------------------- singleton (16)


def test_city_repository_singleton_lazy_and_process_local(monkeypatch):
    """16: get_city_repository constrói NO 1º uso e REUSA a instância
    (lazy por processo, padrão do backend/main.py:71) — cada `watch add`
    não repaga o load do catálogo. O fake hermetiza a construção (zero
    leitura de 2,3 MB)."""
    import src.cli_repo as cli_repo

    built: list[object] = []

    class FakeRepo:
        def __init__(self) -> None:
            built.append(self)

    monkeypatch.setattr(cli_repo, "CityRepository", FakeRepo)
    monkeypatch.setattr(cli_repo, "_repo", None)

    r1 = cli_repo.get_city_repository()
    r2 = cli_repo.get_city_repository()
    assert r1 is r2
    assert len(built) == 1  # construiu UMA vez, mesmo com 2 chamadas


def test_city_repository_singleton_reset_isolates(monkeypatch):
    """16: _reset_city_repository derruba a instância (hermetic entre
    suítes) e o próximo get reconstrói — o conftest de sessão continua
    isolado sem conhecer o detalhe."""
    import src.cli_repo as cli_repo

    class FakeRepo:
        pass

    monkeypatch.setattr(cli_repo, "CityRepository", FakeRepo)
    monkeypatch.setattr(cli_repo, "_repo", None)

    r1 = cli_repo.get_city_repository()
    cli_repo._reset_city_repository()
    r2 = cli_repo.get_city_repository()
    assert r2 is not r1  # reconstruiu após o reset


def test_cli_watch_uses_singleton_not_fresh_repo(monkeypatch):
    """16: o caminho da CLI (`_resolve_city`) vai pelo singleton — um
    repo injetado em src.cli_repo._repo é o que a CLI usa (se a CLI
    criasse um CityRepository() novo, o sentinel não seria visto)."""
    import src.cli_repo as cli_repo
    import src.cli_watch as cli_watch_mod

    sentinel = SimpleNamespace(resolve=lambda name: "resolved")
    monkeypatch.setattr(cli_repo, "_repo", sentinel)
    assert cli_watch_mod._resolve_city("qualquer") == "resolved"
    assert cli_repo.get_city_repository() is sentinel


# ---------------------------------------------------------------- add


def test_add_creates_watch_with_canonical_key(watch_env, capsys):
    rc = watch_main(["add", ORIGIN, DESTINATION, TRAVEL_DATE, "--below", "150"])
    assert rc == 0
    rows = watch_env.cache.list_watches()
    assert len(rows) == 1
    assert rows[0]["origin"] == _city_key(ORIGIN)
    assert rows[0]["destination"] == _city_key(DESTINATION)
    assert rows[0]["travel_date"] == TRAVEL_DATE
    assert rows[0]["below_brl"] == 150.0


def test_add_same_triple_updates_threshold_not_new_watch(watch_env):
    assert watch_main(["add", ORIGIN, DESTINATION, TRAVEL_DATE, "--below", "150"]) == 0
    assert watch_main(["add", ORIGIN, DESTINATION, TRAVEL_DATE, "--below", "120"]) == 0
    rows = watch_env.cache.list_watches()
    assert len(rows) == 1
    assert rows[0]["below_brl"] == 120.0


def test_add_caps_at_watches_max(watch_env, capsys):
    o, d = _city_key(ORIGIN), _city_key(DESTINATION)
    for i in range(WATCHES_MAX):
        watch_env.cache.upsert_watch(origin=o, destination=d, travel_date=f"2031-08-{i + 1:02d}",
                                     below_brl=100.0, created_at=1.0)
    assert watch_main(["add", ORIGIN, DESTINATION, "2031-09-01", "--below", "100"]) == 2
    assert "teto de 10 vigias" in capsys.readouterr().out
    # MESMO triplo vigiado continua atualizando (não estoura o teto):
    assert watch_main(["add", ORIGIN, DESTINATION, "2031-08-01", "--below", "90"]) == 0
    assert watch_env.cache.list_watches()[0]["below_brl"] == 90.0


def test_add_invalid_date_and_bad_city_exit_2(watch_env):
    assert watch_main(["add", ORIGIN, DESTINATION, "31/07/2031", "--below", "150"]) == 2
    assert watch_main(["add", "Cidade Inexistente XYZ", DESTINATION, TRAVEL_DATE, "--below", "150"]) == 2
    assert watch_main(["add", ORIGIN, DESTINATION, TRAVEL_DATE, "--below", "0"]) == 2


# ---------------------------------------------------------------- list


def test_list_shows_last_price_and_triggered(watch_env, capsys):
    watch_main(["add", ORIGIN, DESTINATION, TRAVEL_DATE, "--below", "150"])
    o, d = _city_key(ORIGIN), _city_key(DESTINATION)
    from datetime import datetime
    dep = datetime(2031, 7, 10, 8, 0)
    trip = TripSegment(origin_city=City(name=ORIGIN, state="SP", lat=0, lon=0),
                       destination_city=City(name=DESTINATION, state="RJ", lat=0, lon=0),
                       departure=dep, arrival=dep, price_brl=140.0,
                       bus_company="Guaíra", source="clickbus",
                       booking_url="https://exemplo.com.br")
    watch_env.cache.record_price_history("clickbus", o, d, TRAVEL_DATE, [trip])
    assert watch_main(["list"]) == 0
    out = capsys.readouterr().out
    assert "R$ 140.00" in out and "DISPAROU" in out  # 140 < 150

    out_json = None
    assert watch_main(["list", "--json"]) == 0
    out_json = capsys.readouterr().out
    assert '"triggered": true' in out_json


# ---------------------------------------------------------------- check


def test_check_triggered_exit_1(watch_env, capsys):
    watch_main(["add", ORIGIN, DESTINATION, TRAVEL_DATE, "--below", "150"])
    o, d = _city_key(ORIGIN), _city_key(DESTINATION)
    from datetime import datetime
    dep = datetime(2031, 7, 10, 8, 0)
    trip = TripSegment(origin_city=City(name=ORIGIN, state="SP", lat=0, lon=0),
                       destination_city=City(name=DESTINATION, state="RJ", lat=0, lon=0),
                       departure=dep, arrival=dep, price_brl=90.0,
                       bus_company="Guaíra", source="clickbus",
                       booking_url="https://exemplo.com.br")
    watch_env.cache.record_price_history("clickbus", o, d, TRAVEL_DATE, [trip])
    assert watch_main(["check"]) == 1
    assert "1/1 disparou" in capsys.readouterr().out


def test_check_not_triggered_exit_0(watch_env, capsys):
    watch_main(["add", ORIGIN, DESTINATION, TRAVEL_DATE, "--below", "80"])
    o, d = _city_key(ORIGIN), _city_key(DESTINATION)
    from datetime import datetime
    dep = datetime(2031, 7, 10, 8, 0)
    trip = TripSegment(origin_city=City(name=ORIGIN, state="SP", lat=0, lon=0),
                       destination_city=City(name=DESTINATION, state="RJ", lat=0, lon=0),
                       departure=dep, arrival=dep, price_brl=150.0,
                       bus_company="Guaíra", source="clickbus",
                       booking_url="https://exemplo.com.br")
    watch_env.cache.record_price_history("clickbus", o, d, TRAVEL_DATE, [trip])
    assert watch_main(["check"]) == 0
    assert "0/1 disparou" in capsys.readouterr().out


def test_check_without_watches_exit_0(watch_env, capsys):
    assert watch_main(["check"]) == 0
    assert "Nenhum watch" in capsys.readouterr().out


def test_check_unknown_id_exit_2(watch_env, capsys):
    assert watch_main(["check", "4242"]) == 2
    assert "4242" in capsys.readouterr().out


def test_check_refresh_runs_pipeline_and_comparers_new_price(watch_env, capsys):
    """--refresh: re-rode o pipeline (safe_search fake) e o preço NOVO do
    price_history decide o disparo."""
    watch_main(["add", ORIGIN, DESTINATION, TRAVEL_DATE, "--below", "150"])
    # sem histórico ainda → antes do refresh, "aguardando preço":
    assert watch_main(["check"]) == 0
    assert watch_main(["check", "--refresh"]) == 1  # fake grava R$ 110 < 150
    out = capsys.readouterr().out
    assert "reprocessando" in out
    assert "1/1 disparou" in out
    assert watch_env.calls  # o pipeline rodou de fato


# ---------------------------------------------------------------- remove


def test_remove_watches(watch_env, capsys):
    watch_main(["add", ORIGIN, DESTINATION, TRAVEL_DATE, "--below", "150"])
    wid = watch_env.cache.list_watches()[0]["id"]
    assert watch_main(["remove", str(wid)]) == 0
    assert watch_env.cache.count_watches() == 0
    assert watch_main(["remove", str(wid)]) == 2  # já removido


# ---------------------------------------------------------------- dispatch

def test_cli_dispatch_registers_watch(monkeypatch):
    """O dispatch de src/main.py conhece 'watch' e delega ao cli_watch.main."""
    import sys

    import src.cli_watch as cli_watch_mod

    seen: dict = {}

    def fake_main(argv):
        seen["argv"] = argv
        return 0

    monkeypatch.setattr(cli_watch_mod, "main", fake_main)
    monkeypatch.setattr(sys, "argv", ["findbus", "watch", "add", "x", "y", "2031-07-10", "--below", "1"])
    with pytest.raises(SystemExit) as excinfo:
        cli.cli_entrypoint()  # dispatch termina com sys.exit(rc)
    assert excinfo.value.code == 0
    # argv do findbus = ["findbus", "watch", ...] — o dispatch delega args[1:]:
    assert seen["argv"] == ["add", "x", "y", "2031-07-10", "--below", "1"]
