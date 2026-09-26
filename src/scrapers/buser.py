"""
Scraper para o site Buser usando Playwright (NUXT State / HTML Direct Inspection).
Usa a API síncrona do Playwright dentro de thread para evitar NotImplementedError
no subprocesso do asyncio em Windows + Python 3.13.
"""
import asyncio
import logging
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import List, Optional
from playwright.sync_api import sync_playwright

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)

# ThreadPool global para rodar Playwright sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=4)


def slugify_city(name: str) -> str:
    """Converte nome de cidade em slug Buser (ex: 'São Paulo' -> 'sao-paulo-sp', 'Ribeirão Preto' -> 'ribeirao-preto-sp')."""
    normalized = unicodedata.normalize('NFD', name)
    ascii_name = ''.join(c for c in normalized if unicodedata.category(c) != 'Mn')
    slug_base = ascii_name.lower().strip().replace(' ', '-')

    if not slug_base.endswith(('-sp', '-rj', '-mg', '-pr', '-sc', '-rs', '-go', '-ba')):
        state_map = {
            'curitiba': 'pr',
            'rio-de-janeiro': 'rj',
            'belo-horizonte': 'mg',
            'florianopolis': 'sc',
            'porto-alegre': 'rs',
            'goiania': 'go',
            'brasilia': 'df',
            'campinas': 'sp',
            'ribeirao-preto': 'sp',
            'sao-paulo': 'sp',
            'santos': 'sp',
            'sorocaba': 'sp'
        }
        uf = state_map.get(slug_base, 'sp')
        return f"{slug_base}-{uf}"
    return slug_base


class BuserScraper(BaseScraper):
    """Scraper para o site Buser usando Playwright (API síncrona em thread)."""
    source_name: str = "buser"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    def _search_sync(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Executado em thread separada — API síncrona do Playwright."""
        try:
            origin_slug = slugify_city(origin.name)
            dest_slug = slugify_city(destination.name)
            date_str = travel_date.strftime("%Y-%m-%d")

            target_url = f"https://www.buser.com.br/onibus/{origin_slug}/{dest_slug}?data={date_str}"
            log.info(f"BuserScraper: Acessando {target_url}")

            trips_found: List[TripSegment] = []

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(viewport={'width': 1280, 'height': 800})
                page = context.new_page()

                try:
                    page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
                    page.wait_for_timeout(3000)
                except Exception as e:
                    log.warning(f"BuserScraper: Timeout ao carregar {target_url}: {e}")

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

                raw_trips = page.evaluate(extraction_script)
                browser.close()

            log.info(f"BuserScraper: {len(raw_trips)} passagens extraídas de {origin.name} -> {destination.name}")

            for item in raw_trips:
                dep_dt = self._parse_datetime(item.get("departure"))
                arr_dt = self._parse_datetime(item.get("arrival"))

                if not dep_dt or not arr_dt:
                    continue

                orig_s = item.get("orig_slug") or origin_slug
                dest_s = item.get("dest_slug") or dest_slug
                from src.utils.booking_urls import build_buser_url
                booking_url = build_buser_url(origin, destination, travel_date)

                trips_found.append(TripSegment(
                    origin_city=origin,
                    destination_city=destination,
                    departure=dep_dt,
                    arrival=arr_dt,
                    price_brl=round(item["price"], 2),
                    bus_company=item.get("company") or "Buser",
                    source=self.source_name,
                    booking_url=booking_url,
                ))

            return trips_found

        except Exception as e:
            log.error(f"BuserScraper error: {e}", exc_info=True)
            return []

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
