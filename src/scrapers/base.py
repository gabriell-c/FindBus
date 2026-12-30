import abc
import logging
from datetime import date, datetime
from src.core.models import City, TripSegment

import src.cache.sqlite_cache as cache_module

log = logging.getLogger(__name__)

class BaseScraper(abc.ABC):
    """Interface abstrata para todos os scrapers de fontes de passagens."""
    source_name: str = "base"

    async def search(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Public method that uses cache and calls the concrete scraper implementation."""
        return await self._search_with_cache(origin, destination, travel_date)

    @abc.abstractmethod
    async def _search(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Buscar trechos de ônibus entre origem e destino na data informada.

        Deve retornar uma lista de objetos ``TripSegment`` contendo ao menos:
        - ``origin_city``
        - ``destination_city``
        - ``departure`` (datetime)
        - ``arrival`` (datetime)
        - ``price_brl`` (float)
        - ``bus_company`` (str)
        - ``source`` (identificador da fonte, ex.: "clickbus")
        """
        raise NotImplementedError

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        """Constrói a URL de busca baseada nos parâmetros.

        Deve ser sobrescrito por cada scraper concreto.
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} must implement _build_search_url()"
        )

    def _cache_key(self, origin: City, destination: City, travel_date: date) -> tuple:
        """Create a deterministic cache key tuple.

        Q3/CR-2: a data é normalizada para date → um único isoformat
        "YYYY-MM-DD". O backend chama os scrapers com datetime
        (``datetime.combine`` em safe_search) e testes/CLI com date; sem a
        normalização geravam duas linhas de cache para o mesmo dia
        ('2026-07-01' vs '2026-07-01T00:00:00') e re-scrape à toa.
        """
        # Convert string dates (DD/MM/YYYY) to date objects for consistent key
        if isinstance(travel_date, str):
            if '/' in travel_date:
                day, month, year = travel_date.split('/')
                travel_date = date(int(year), int(month), int(day))
            else:
                travel_date = date.fromisoformat(travel_date)
        elif isinstance(travel_date, datetime):
            travel_date = travel_date.date()
        origin_key = getattr(origin, "slug_clickbus", None) or origin.name
        dest_key = getattr(destination, "slug_clickbus", None) or destination.name
        date_key = travel_date.isoformat()
        return (origin_key, dest_key, date_key)

    async def _search_with_cache(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Check cache before delegating to the concrete scraper implementation."""
        key = self._cache_key(origin, destination, travel_date)

        cached = cache_module.cache.get(self.source_name, *key)
        if cached is not None:
            log.info("%s: cache hit", self.source_name)
            return cached
        log.debug("%s: cache miss", self.source_name)
        trips = await self._search(origin, destination, travel_date)
        # Lista vazia = scrape falhou ou não há oferta. Não cachear, senão
        # um 404/timeout envenena a busca por horas.
        if trips:
            cache_module.cache.set(self.source_name, *key, trips)
        return trips
