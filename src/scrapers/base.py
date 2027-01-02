import abc
import logging
from datetime import date, datetime
from typing import Any, Callable, Mapping

from src.core.models import City, TripSegment

import src.cache.sqlite_cache as cache_module
from src.scrapers.stealth.audit import record_bff_drift
from src.scrapers.stealth.orchestrator import orchestrator, SearchSession

log = logging.getLogger(__name__)

class BaseScraper(abc.ABC):
    """Interface abstrata para todos os scrapers de fontes de passagens."""
    source_name: str = "base"
    # T10: número de passageiros da busca (default 1 = comportamento antigo
    # exato, inclusive a chave de cache). O backend define por request na
    # INSTÂNCIA (os scrapers são instanciados por chamada em
    # get_enabled_scrapers — sem estado global). Os BFFs que aceitam o
    # parâmetro (buson/busbud/deonibus/flixbus) repassam
    # ``self.passengers`` no fetch; as demais fontes (BFF sem o parâmetro)
    # seguem buscando para 1 passageiro.
    passengers: int = 1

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
        # T10: separação por passageiros (ADITIVA): só com >1 o sufixo _p{N}
        # muda a chave — a chave default (1 passageiro) fica byte-idêntica à
        # antiga, então as linhas antigas do cache seguem válidas e o
        # price_history (que usa as mesmas chaves) não mistura séries.
        if self.passengers > 1:
            date_key = f"{date_key}_p{self.passengers}"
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
            # 14: 1 SCRAPE = 1 COMMIT — a linha de cache e a linha do
            # histórico de preço (T7) saem na mesma transação (antes era
            # set() + record_price_history() = 2 commits por scrape, cada
            # um com fsync próprio — no OneDrive os fsyncs serializavam as
            # 32 threads de busca). Falha de gravação degrada p/ warning
            # lá dentro (nunca quebra a busca).
            cache_module.cache.record_scrape(self.source_name, *key, trips)
        return trips

    def _scrape_with_direct_retry(
        self,
        session: SearchSession,
        scrape_once: Callable[..., tuple],
        *scrape_args,
    ) -> list[TripSegment]:
        """Passada principal pela saída do par + retry por IP direto (padrão de todas as fontes).

        ``scrape_once(session, *scrape_args)`` deve retornar ``(trechos, sinais)``.
        Com trechos na 1ª passada: reporta a sessão principal e devolve.
        Sem trechos e saída não-direta: tenta o retry por IP direto
        (mesma identidade, outra rota de rede) — trechos do retry vencem;
        caso contrário reporta os sinais de cada passada e devolve a lista
        (vazia) da passada principal.

        T2 (métricas por fonte): o caminho browser é marcado com
        ``path="browser"`` nos sinais antes de cada report — o lado BFF é
        marcado com ``path="bff"`` pelos próprios scrapers. A auditoria
        grava o campo no evento success/failure.
        """
        trips, signals = scrape_once(session, *scrape_args)
        signals["path"] = "browser"
        if trips:
            session.report(**signals)
            return trips

        # Saída do par falhou (proxy grátis é instável): retry por IP direto
        if session.exit_key != "direct":
            retry = orchestrator.retry_direct(self.source_name)
            if retry is not None:
                retry_trips, retry_signals = scrape_once(retry, *scrape_args)
                retry_signals["path"] = "browser"
                if retry_trips:
                    retry.report(**retry_signals)
                    return retry_trips
                retry.report(**retry_signals)

        session.report(**signals)
        return trips

    def _bff_first_search(
        self,
        session: SearchSession,
        fetch_bff: Callable[..., dict | None],
        parse_bff: Callable[..., list[TripSegment]],
        scrape_fn: Callable[..., tuple],
        origin: City,
        destination: City,
        travel_date: date | datetime,
        *,
        shape_fp: Callable[[dict], str],
        missing_keys_fn: Callable[[dict], list[str]],
        bff_kwargs: Mapping[str, Any] | None = None,
        parse_kwargs: Mapping[str, Any] | None = None,
        browser_args: tuple = (),
        on_bff_trips: Callable[[list[TripSegment]], list[TripSegment]] | None = None,
        label: str | None = None,
        fallback_label: str = "browser",
    ) -> list[TripSegment]:
        """Item 19: BFF-em-1o + fallback browser — a orquestração que os 6
        ``_search_sync`` com BFF (blablacar/flixbus/buson/deonibus/
        queropassagem/busbud) duplicavam (~180 linhas), com o MESMO contrato:

        - BFF com trechos → ``session.report(path="bff")`` e devolve os
          trechos SEM abrir browser (T2: ``path="bff"`` + ``duration_s``
          automática da sessão — os eventos de auditoria saem iguais aos de
          cada fonte antes da extração);
        - BFF respondeu mas o parser zerou → ``record_bff_drift`` com a
          sentinela da PRÓPRIA fonte (``shape_fp``/``missing_keys_fn`` = o
          ``shape_fingerprint``/``bff_missing_keys`` do módulo BFF dela, T1)
          ANTES do fallback;
        - BFF indisponível (None) → fallback direto;
        - fallback = ``_scrape_with_direct_retry`` (passada principal +
          retry por IP direto; ``path="browser"``, T2), com ``browser_args``
          (ex.: a URL de navegação) e, para a queropassagem, a ``scrape_fn``
          do POST HTML legado;
        - qualquer exceção (BFF, parse, browser) →
          ``report(timeout=True, zero_results=True)`` e ``[]`` — a busca
          nunca vaza exceção pro chamador.

        ``label`` mantém o prefixo de log da fonte ("FlixBus:", "Buson:",
        ...); ``fallback_label`` o nome do fallback no log ("browser" ou
        "POST legado"). ``on_bff_trips`` é um pós-processo opcional nos
        trechos da BFF (ex.: selar o ``booking_url`` do FlixBus).
        """
        name = label or self.source_name
        kwargs: dict[str, Any] = dict(bff_kwargs or {})
        kwargs.setdefault("proxies", session.proxies)
        try:
            # 1) Tentativa barata: BFF direta pela saída do par.
            bff_data = fetch_bff(origin, destination, travel_date, **kwargs)
            if bff_data:
                bff_trips = parse_bff(bff_data, origin, destination, travel_date, **(parse_kwargs or {}))
                if bff_trips:
                    if on_bff_trips is not None:
                        bff_trips = on_bff_trips(bff_trips)
                    log.info(f"{name}: {len(bff_trips)} trechos via BFF direta (sem browser)")
                    session.report(path="bff")
                    return bff_trips
                # T1 (sentinela de drift): a BFF respondeu mas o parser
                # zerou — grava o shape ANTES do fallback.
                log.warning(f"{name}: BFF trouxe dados mas nenhum trecho válido — bff_drift (T1), usando {fallback_label}")
                record_bff_drift(
                    source=self.source_name,
                    exit_key=session.exit_key,
                    shape_hash=shape_fp(bff_data),
                    missing_keys=missing_keys_fn(bff_data),
                )
            else:
                log.info(f"{name}: BFF indisponível — usando {fallback_label}")

            # 2) Passada principal + retry por IP direto (fluxo centralizado).
            return self._scrape_with_direct_retry(
                session, scrape_fn, origin, destination, travel_date, *browser_args
            )
        except Exception as e:
            log.error(f"{name}: erro na busca: {e}")
            session.report(timeout=True, zero_results=True)
            return []
