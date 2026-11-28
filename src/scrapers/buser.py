"""
Scraper para o site Buser usando browser stealth (patchright, perfil persistente).
Extrai via NUXT State / DOM. API síncrona roda em thread para evitar o
NotImplementedError do subprocesso do asyncio em Windows + Python 3.13.
"""
import asyncio
import logging
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import List, Optional

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings
from src.scrapers.utils.stealth import human_delay_ms, simulate_human_activity, warm_up_home
from src.scrapers.stealth.orchestrator import orchestrator, SearchSession
from src.scrapers.stealth.block_detector import detect_challenge
from src.scrapers.stealth.captcha import try_solve_challenge

log = logging.getLogger(__name__)

# ThreadPool global para rodar Playwright sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=4)

_BUSER_HOME = "https://www.buser.com.br"


def slugify_city(name: str, state: str = 'SP') -> str:
    """Converte nome de cidade em slug Buser (ex: 'São Paulo' -> 'sao-paulo-sp', 'Recife' -> 'recife-pe')."""
    normalized = unicodedata.normalize('NFD', name)
    ascii_name = ''.join(c for c in normalized if unicodedata.category(c) != 'Mn')
    slug_base = ascii_name.lower().strip().replace(' ', '-')
    uf = state.upper().strip()[:2] if state else 'sp'
    return f"{slug_base}-{uf.lower()}"


class BuserScraper(BaseScraper):
    """Scraper para o site Buser usando Playwright (API síncrona em thread)."""
    source_name: str = "buser"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    def _search_sync(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Executado em thread separada — par (saída IP, identidade) via orquestrador."""
        try:
            origin_slug = slugify_city(origin.name, origin.state)
            dest_slug = slugify_city(destination.name, destination.state)
            date_str = travel_date.strftime("%Y-%m-%d")

            target_url = f"https://www.buser.com.br/onibus/{origin_slug}/{dest_slug}?data={date_str}"
            log.info(f"BuserScraper: Acessando {target_url}")

            trips_found: List[TripSegment] = []

            session = orchestrator.begin_search(self.source_name)
            raw_trips, signals = self._scrape_via_browser(session, target_url)
            trips_found = self._raw_to_segments(raw_trips, origin, destination, travel_date)
            if trips_found:
                session.report(**signals)
                return trips_found

            # Saída do par falhou (proxy grátis é instável): retry por IP direto
            if session.exit_key != "direct":
                retry = orchestrator.retry_direct(self.source_name)
                if retry is not None:
                    retry_raw, retry_signals = self._scrape_via_browser(retry, target_url)
                    retry_trips = self._raw_to_segments(retry_raw, origin, destination, travel_date)
                    if retry_trips:
                        retry.report(**retry_signals)
                        return retry_trips
                    retry.report(**retry_signals)

            session.report(**signals)
            return trips_found

        except Exception as e:
            log.error(f"BuserScraper error: {e}", exc_info=True)
            return []

    def _scrape_via_browser(self, session: SearchSession, target_url: str) -> tuple:
        """Passada de browser da identidade. Retorna (raw_trips, sinais)."""
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": True}
        raw_trips: List[dict] = []
        with session.browser() as context:
            page = context.new_page()

            # Comportamento humano: chega pela home antes do deep-link
            warm_up_home(page, _BUSER_HOME)

            try:
                resp = page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
                signals["http_error"] = resp is not None and resp.status >= 400
            except Exception as e:
                signals["timeout"] = True
                log.warning(f"BuserScraper: Timeout ao carregar {target_url}: {e}")

            page.wait_for_timeout(human_delay_ms())
            simulate_human_activity(page)
            html = page.content()
            signals["challenge"] = detect_challenge(html)

            # Challenge: tenta resolver (só se provider+chave configurados), senão rotaciona
            if signals["challenge"] and try_solve_challenge(page, self.source_name):
                page.wait_for_timeout(human_delay_ms())
                html = page.content()
                signals["challenge"] = detect_challenge(html)

            extraction_script = """() => {
                const pinia = window.__NUXT__?.pinia?.search;
                if (!pinia) return [];

                const groups = pinia.gruposTrechoPesquisado || pinia.gruposFiltrados || [];
                const trips = [];

                for (const g of groups) {
                    const items = g.grupos || [];
                    for (const item of items) {
                        const price = item.ref_split_value || item.preco_base || item.preco_rodoviaria || 0;
                        if (!price || price <= 0) continue;

                        trips.push({
                            departure: item.datetime_ida || item.horario_saida || '',
                            arrival: item.chegada_ida || item.horario_chegada || '',
                            price: parseFloat(price),
                            company: item.company_name || item.company_friendly_name || 'Buser',
                            orig_slug: item.cidade_origem_slug || '',
                            dest_slug: item.cidade_destino_slug || ''
                        });
                    }
                }
                return trips;
            }"""

            raw_trips = page.evaluate(extraction_script) or []

        log.info(f"BuserScraper: {len(raw_trips)} passagens extraídas via {session.exit_key}")
        if raw_trips:
            signals["zero_results"] = False
        return raw_trips, signals

    def _raw_to_segments(self, raw_trips: List[dict], origin: City, destination: City,
                        travel_date: datetime) -> List[TripSegment]:
        """Converte os dicts do NUXT em TripSegments."""
        trips: List[TripSegment] = []
        for item in raw_trips:
            dep_dt = self._parse_datetime(item.get("departure"))
            arr_dt = self._parse_datetime(item.get("arrival"))
            if not dep_dt or not arr_dt:
                continue

            from src.utils.booking_urls import build_buser_url
            booking_url = build_buser_url(origin, destination, travel_date)

            trips.append(TripSegment(
                origin_city=origin,
                destination_city=destination,
                departure=dep_dt,
                arrival=arr_dt,
                price_brl=round(item["price"], 2),
                bus_company=item.get("company") or "Buser",
                source=self.source_name,
                booking_url=booking_url,
            ))
        return trips

    async def _search(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)

    def _parse_datetime(self, dt_str: str) -> Optional[datetime]:
        """Parsear string de datetime ISO."""
        if not dt_str:
            return None
        try:
            dt = datetime.fromisoformat(dt_str.replace('Z', '+00:00'))
            return dt.replace(tzinfo=None)
        except Exception:
            return None

    def _parse_results(self, data: dict, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Parsear dados da API (para compatibilidade com testes)."""
        trips: List[TripSegment] = []
        if not isinstance(data, dict):
            return trips

        groups = data.get("groups_by_date", [])
        date_str = travel_date.strftime("%Y-%m-%d")

        for group in groups:
            for g in group.get("grupos", []):
                price_obj = g.get("extra_mkp_extra", {})
                price = price_obj.get("preco_final") or g.get("ref_split_value") or g.get("preco_base") or 0.0
                if price <= 0:
                    continue

                dep_str = g.get("datetime_ida")
                arr_str = g.get("chegada_ida")
                dep_dt = self._parse_datetime(dep_str)
                arr_dt = self._parse_datetime(arr_str)

                if not dep_dt:
                    dep_dt = datetime.combine(
                        travel_date.date() if isinstance(travel_date, datetime) else travel_date,
                        datetime.min.time().replace(hour=8)
                    )
                if not arr_dt:
                    arr_dt = dep_dt + timedelta(hours=4)

                company = g.get("company_name") or g.get("company_friendly_name") or "Buser"
                orig_slug = origin.slug_buser or origin.name.lower().replace(' ', '-')
                dest_slug = destination.slug_buser or destination.name.lower().replace(' ', '-')
                from src.utils.booking_urls import build_buser_url
                booking_url = build_buser_url(origin, destination, travel_date)

                trips.append(TripSegment(
                    origin_city=origin,
                    destination_city=destination,
                    departure=dep_dt,
                    arrival=arr_dt,
                    price_brl=round(float(price), 2),
                    bus_company=company,
                    source=self.source_name,
                    booking_url=booking_url,
                ))

        return trips
