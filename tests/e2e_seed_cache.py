"""Seed determinístico do cache de scrapers para o e2e offline do CI.

O job ``e2e`` de ``.github/workflows/integration-daily.yml`` precisa exercer o
fluxo completo (API + webapp + browser) SEM rede real — nenhum scraper pode
raspar OTA no runner. Para isso, este script insere direto em
``data/scraper_cache.db`` (o MESMO caminho que ``src/cache/sqlite_cache.py``
usa por padrão) trechos de ônibus sintéticos, determinísticos e cobertos por
TTL, para as rotas/datas que ``tests/test_e2e_browser.py`` exerce:

* ``São Paulo -> Curitiba`` e ``São Paulo -> Rio de Janeiro``
* As pernas de VOLTA (``Curitiba -> São Paulo`` e ``Rio de Janeiro -> São
  Paulo``) nas mesmas datas — o fluxo ida & volta (P06) também fica offline
* data de HOJE (o front usa ``new Date()`` como default de partida e o teste
  não toca na grade de datas) + AMANHÃ (se a execução do CI estourar a
  meia-noite UTC, o browser passa a buscar a data seguinte — o seed cobre)

O timestamp de cada registro é o momento da escrita, então, dentro do
``settings.scraping.cache_ttl_hours`` (6h), a busca da API acerta o cache
(``BaseScraper._search_with_cache``) e nenhum scraper toca a rede.

Uso::

    uv run python tests/e2e_seed_cache.py [caminho_do_db]

(Sem argumento, escreve no ``data/scraper_cache.db`` — o caminho padrão do
módulo de cache. O argumento opcional permite apontar para outro db, ex.:
em testes. No runner do CI este passo roda antes de subir a API e o webapp;
localmente o ``data/scraper_cache.db`` é runtime, gitignored.)
"""

import sys
from datetime import date, datetime, timedelta
from pathlib import Path

if sys.platform == "win32":
    # Console nativo pode não ser UTF-8; o seed termina com print de texto
    # acentuado (mesmo padrão defensivo de tests/test_e2e_browser.py).
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# O installável do projeto (editable pth) expõe o CONTEÚDO de src/ —
# ``import src`` só resolve se a raiz estiver no sys.path (mesmo padrão
# defensivo que backend/main.py).
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import utc
from src.cache.sqlite_cache import ScraperCache
from src.config import settings
from src.core.distance import CityRepository, filter_viable_hubs
from src.core.models import City, TripSegment
from src.scrapers import (
    BlaBlaCarScraper,
    BusBudScraper,
    BuserScraper,
    BusonScraper,
    ClickBusScraper,
    DeOnibusScraper,
    FlixBusScraper,
    QueroPassagemScraper,
)

# Rotas buscadas pelo e2e browser (tests/test_e2e_browser.py + fluxo de ida &
# volta P06 no webapp): origem/destino preenchidos via JS, data = default do
# front ("hoje"). As pernas de volta (rota invertida) mantêm a busca de
# return_date 100% offline.
E2E_ROUTES: tuple[tuple[str, str], ...] = (
    ("São Paulo", "Curitiba"),
    ("São Paulo", "Rio de Janeiro"),
    # Pernas de VOLTA (return_date do fluxo ida & volta):
    ("Curitiba", "São Paulo"),
    ("Rio de Janeiro", "São Paulo"),
)

# 3 trechos diretos por provider, por rota (21 no total por rota — o
# dedupe P35 da API funde as cópias idênticas em 1 card com
# ``also_providers``). 21 >= 15 faz o backend considerar SÓ o hub mais
# próximo (``_execute_search`` em backend/main.py), então as pernas de hub
# abaixo bastam para o caminho combinado.
_DIRECT_DEPARTURES: tuple[tuple[str, float, int], ...] = (
    # (partida "HH:MM", price_brl, duração em minutos)
    ("08:00", 89.90, 240),
    ("08:45", 104.50, 240),
    ("09:30", 120.00, 240),
)
# Pernas do hub (O->H e H->D): janelas de conexão 45/45/90 min (dentro do
# settings.rules.min/max_connection_minutes) e combinadas mais baratas que a
# direta (economia >= min_savings_brl) → a UI exibe a rota com escala.
_HUB_LEG_1_DEPARTURES: tuple[tuple[str, float, int], ...] = (
    ("09:00", 34.90, 90),
    ("09:45", 39.90, 90),
)
_HUB_LEG_2_DEPARTURES: tuple[tuple[str, float, int], ...] = (
    ("11:15", 29.90, 120),
    ("12:00", 34.90, 120),
)

# Empresa por provider — valores fixos, só para o card ter ``bus_company``.
_BUS_COMPANIES: dict[str, str] = {
    "clickbus": "Guaíra",
    "buser": "1001",
    "flixbus": "FlixBus",
    "queropassagem": "Cometa",
    "deonibus": "Itaó",
    "buson": "Marataísa",
    "blablacar": "BlaBlaCar",
    # T14: mesma empresa dos fixtures do BFF (tests/test_busbud_bff.py).
    "busbud": "Expresso do Sul",
}

# Espelha ``get_enabled_scrapers`` (backend/main.py): os 8 providers
# habilitados em config/default_settings.yaml (T14 acrescentou o busbud).
SCRAPER_CLASSES = (
    ClickBusScraper,
    BuserScraper,
    FlixBusScraper,
    QueroPassagemScraper,
    DeOnibusScraper,
    BusonScraper,
    BlaBlaCarScraper,
    BusBudScraper,
)


def _make_segment(
    origin: City,
    dest: City,
    travel_date: date,
    source: str,
    hhmm: str,
    price_brl: float,
    duration_minutes: int,
) -> TripSegment:
    """Trecho determinístico: partida no dia ``travel_date``, duração fixa."""
    hour, minute = (int(part) for part in hhmm.split(":"))
    departure = datetime(travel_date.year, travel_date.month, travel_date.day, hour, minute)
    return TripSegment(
        origin_city=origin,
        destination_city=dest,
        departure=departure,
        arrival=departure + timedelta(minutes=duration_minutes),
        price_brl=price_brl,
        bus_company=_BUS_COMPANIES[source],
        source=source,
        # booking_url=None: a API preenche via build_real_booking_url
        # (determinístico por slugs da cidade).
    )


def _segments_for(
    origin: City,
    dest: City,
    travel_date: date,
    source: str,
    spec: tuple[tuple[str, float, int], ...],
) -> list[TripSegment]:
    return [
        _make_segment(origin, dest, travel_date, source, hhmm, price, duration)
        for hhmm, price, duration in spec
    ]


def api_travel_datetime(travel_date: date) -> datetime:
    """MESMO valor que o backend passa aos scrapers (backend/main.py):
    ``datetime.combine(date, min.time())``. A chave do cache no SQLite é
    normalizada para o único isoformat de data ("YYYY-MM-DD") em
    ``BaseScraper._cache_key`` (Q3/CR-2) — date e datetime são equivalentes
    na chave, então o espelho em datetime segue válido."""
    return datetime.combine(travel_date, datetime.min.time())


def _seed_route(cache: ScraperCache, keyer: ClickBusScraper, repo: CityRepository,
                origin: City, dest: City, travel_date: date) -> int:
    """Semeia trechos diretos (1 entrada por provider) + pernas do hub mais próximo."""
    inserted = 0
    key_date = api_travel_datetime(travel_date)
    for cls in SCRAPER_CLASSES:
        source = cls.source_name
        cache.set(source, *keyer._cache_key(origin, dest, key_date),
                  _segments_for(origin, dest, travel_date, source, _DIRECT_DEPARTURES))
        inserted += len(_DIRECT_DEPARTURES)

    hubs = filter_viable_hubs(origin, dest, repo.get_hub_cities())
    if not hubs:
        return inserted
    hub = hubs[0]
    for cls in SCRAPER_CLASSES:
        source = cls.source_name
        cache.set(source, *keyer._cache_key(origin, hub, key_date),
                  _segments_for(origin, hub, travel_date, source, _HUB_LEG_1_DEPARTURES))
        cache.set(source, *keyer._cache_key(hub, dest, key_date),
                  _segments_for(hub, dest, travel_date, source, _HUB_LEG_2_DEPARTURES))
        inserted += len(_HUB_LEG_1_DEPARTURES) + len(_HUB_LEG_2_DEPARTURES)
    return inserted


def seed_e2e_cache(db_path: Path | None = None, travel_date: date | None = None) -> tuple[int, Path]:
    """Insere os trechos determinísticos no cache de scrapers.

    - ``db_path=None`` → o caminho padrão do módulo (``data/scraper_cache.db``,
      o mesmo que a API consulta).
    - ``travel_date=None`` → data local de hoje (``src.utc.data_hoje_brt()``);
      a data seguinte (amanhã) também é semeada, para cobrir execução de CI
      que estoura a meia-noite.

    Zero rede, determinístico (dados e horários fixos; só timestamp e as
    datas cobertas variam). A expiração gravada pelo ``cache.set`` é
    **UTC-epoch (float unix)** via ``ScraperCache`` (UT-2) — as datas de
    busca continuam sendo datas de calendário local.
    Retorna ``(total_registros, db_path_efetivo)``.
    """
    base = travel_date or utc.data_hoje_brt()
    repo = CityRepository()
    keyer = ClickBusScraper()  # _cache_key é o mesmo em todos os scrapers (BaseScraper)
    cache = ScraperCache(settings.scraping.cache_ttl_hours, db_path=db_path)
    try:
        inserted = 0
        for day in (base, base + timedelta(days=1)):
            for origin_name, dest_name in E2E_ROUTES:
                origin = repo.resolve(origin_name)
                dest = repo.resolve(dest_name)
                if origin is None or dest is None:
                    raise LookupError(
                        f"cidade não resolvida para o seed: {origin_name!r} -> {dest_name!r} "
                        "(verifique data/cidades_brazil.json)"
                    )
                inserted += _seed_route(cache, keyer, repo, origin, dest, day)
        return inserted, cache.db_path
    finally:
        cache.close()


def main() -> int:
    args = sys.argv[1:]
    db_path = Path(args[0]) if args else None
    inserted, db_efetivo = seed_e2e_cache(db_path=db_path)
    print(f"[e2e-seed] {inserted} registros inseridos em {db_efetivo}")
    print(f"[e2e-seed] datas cobertas: hoje e amanhã (TTL {settings.scraping.cache_ttl_hours}h, sem rede)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
