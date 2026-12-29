"""QueroPassagem scraper - server-rendered POST form.

A chamada HTTP bloqueante roda em thread pool global (mesmo padrão dos
demais scrapers) e o pacing vem do orquestrador: par (saída, identidade) +
pacer de ritmo humano.
"""
import logging
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.scrapers.stealth.block_detector import detect_challenge
from src.scrapers.stealth.orchestrator import orchestrator, SearchSession
from src.config import settings

log = logging.getLogger(__name__)

# ThreadPool global: o urlopen bloqueante não pode rodar no event loop
_executor = ThreadPoolExecutor(max_workers=4)

_RESULT_URL = "https://www.queropassagem.com.br/onibus?search=true"


class QueroPassagemScraper(BaseScraper):
    """Scraper para o site QueroPassagem."""
    source_name: str = "queropassagem"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    async def _search(self, origin: City, destination: City, travel_date: datetime) -> list[TripSegment]:
        """Async wrapper que roda a busca bloqueante em thread separada."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)

    def _search_sync(self, origin: City, destination: City, travel_date: datetime) -> list[TripSegment]:
        """Executado em thread separada — par (saída, identidade) via orquestrador."""
        log.info(f"QueroPassagem: buscando {origin.name} -> {destination.name} em {travel_date}")

        session = orchestrator.begin_search(self.source_name)
        try:
            trips, signals = self._scrape_once(session, origin, destination, travel_date)
            if trips:
                session.report(**signals)
                return trips

            # Saída do par falhou (proxy grátis é instável): retry por IP direto
            if session.exit_key != "direct":
                retry = orchestrator.retry_direct(self.source_name)
                if retry is not None:
                    retry_trips, retry_signals = self._scrape_once(retry, origin, destination, travel_date)
                    if retry_trips:
                        retry.report(**retry_signals)
                        return retry_trips
                    retry.report(**retry_signals)

            session.report(**signals)
            return trips
        except Exception as e:
            log.error(f"QueroPassagem: erro total na busca: {e}")
            session.report(timeout=True, zero_results=True)
            return []

    def _scrape_once(self, session: SearchSession, origin: City, destination: City,
                     travel_date: datetime) -> tuple:
        """Uma passada pela saída do par. Retorna (trechos, sinais)."""
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": True}
        try:
            content = self._fetch_results(session, origin, destination, travel_date, signals)
        except Exception as e:
            log.warning(f"QueroPassagem: falha HTTP pela saída '{session.exit_key}': {e}")
            signals["timeout"] = True
            return [], signals

        trips = self._parse_results(content, origin, destination, travel_date)
        if trips:
            signals["zero_results"] = False
        return trips, signals

    def _fetch_results(self, session: SearchSession, origin: City, destination: City,
                       travel_date: datetime, signals: dict) -> str:
        """POST na página de resultados server-rendered, pela saída do par.

        Só é chamado de dentro de uma thread de trabalho (o ``_search`` envia
        o ``_search_sync`` para o ``_executor``) — nunca no event loop.
        """
        data = urllib.parse.urlencode({
            "origem": origin.name,
            "destino": destination.name,
            "data_ida": travel_date.strftime("%Y-%m-%d"),
        }).encode()

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "pt-BR,pt;q=0.9",
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": "https://www.queropassagem.com.br/",
        }

        req = urllib.request.Request(
            _RESULT_URL,
            data=data,
            headers=headers,
            method="POST",
        )

        if session.proxies:
            # saída com proxy do par: mesmo POST, outra rota de rede
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler(session.proxies)
            )
            with opener.open(req, timeout=settings.scraping.timeout_seconds) as r:
                content = r.read().decode("utf-8", errors="ignore")
        else:
            with urllib.request.urlopen(req, timeout=settings.scraping.timeout_seconds) as r:
                content = r.read().decode("utf-8", errors="ignore")

        if detect_challenge(content):
            signals["challenge"] = True
        return content

    def _format_city_name(self, city_name: str) -> str:
        """Format city name to URL-friendly format."""
        import unicodedata
        normalized = unicodedata.normalize('NFKD', city_name).encode('ASCII', 'ignore').decode('ASCII')
        return normalized.lower().replace(' ', '-')

    def _parse_results(self, html: str, origin: City, destination: City, travel_date) -> list[TripSegment]:
        """Parse do HTML de resultados do QueroPassagem.

        As cards ``trechos dlBuscaPassagemPadrao`` expõem só a DATA de
        partida (``dl-partida``, DD/MM/YYYY) e o preço — a lista server-
        rendered NÃO traz horário de saída nem de chegada. Como fabricar
        horários fixos (ex.: 06:00/14:00) poluiria o grafo com trechos que
        não existem, a fonte sem horários não entra nos resultados: este
        parser devolve [] mesmo quando encontra cards com preço, e o caso é
        sinalizado em log para acompanhamento.
        """
        # Card: <div class="trechos dlBuscaPassagemPadrao" dl-origem="..."
        #        dl-destino="..." dl-partida="DD/MM/YYYY">
        card_pattern = re.compile(
            r'class="trechos dlBuscaPassagemPadrao"\s*'
            r'dl-origem="([^"]+)"\s*'
            r'dl-destino="([^"]+)"\s*'
            r'dl-partida="([^"]+)"',
            re.DOTALL,
        )

        found = 0
        for match in card_pattern.finditer(html):
            orig, dest, _partida = match.groups()
            if orig != origin.name or dest != destination.name:
                continue
            found += 1

        if found:
            log.info(
                "QueroPassagem: %d trecho(s) encontrado(s) sem horários de "
                "saída/chegada na fonte — sem horas não há trecho válido; "
                "nenhum resultado é fabricado", found,
            )
        return []
