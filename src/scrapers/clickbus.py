"""
Scraper para o site ClickBus usando Playwright (browser automation).
Usa a API síncrona do Playwright dentro de thread para evitar NotImplementedError
no subprocesso do asyncio em Windows + Python 3.13.
Nota: ClickBus retorna apenas preços por data via API low-fare, sem horários específicos.
"""
import asyncio
import logging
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


class ClickBusScraper(BaseScraper):
    """Scraper para o site ClickBus usando Playwright sync."""
    source_name: str = "clickbus"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    def _search_sync(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Executado em thread separada — API síncrona do Playwright."""
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()

            log.info(f"ClickBus: Buscando {origin.name} -> {destination.name}")
            page.context.set_extra_http_headers({
                "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
            })
            page.goto("https://www.clickbus.com.br/", wait_until="domcontentloaded", timeout=30000)

            search_data = None

            def handle_response(response):
                nonlocal search_data
                if 'bff.clickbus.com' in response.url and 'low-fare' in response.url:
                    try:
                        data = response.json()
                        if isinstance(data, list):
                            search_data = data
                    except Exception:
                        pass

            page.on('response', handle_response)

            # Preencher formulário
            page.evaluate('''() => {
                const setVal = (id, val) => {
                    const el = document.getElementById(id);
                    if (el) {
                        el.value = val;
                        el.dispatchEvent(new Event("input", { bubbles: true }));
                        el.dispatchEvent(new Event("change", { bubbles: true }));
                    }
                };
                setVal("origin", "%s");
                setVal("destination", "%s");
                setVal("departure-date", "%s");
                setVal("origin-final", "%s");
                setVal("destination-final", "%s");
                setVal("departure-date-final", "%s");
            }''' % (
                origin.name,
                destination.name,
                travel_date.strftime("%d/%m/%Y"),
                origin.slug_clickbus or origin.name.lower().replace(' ', '-'),
                destination.slug_clickbus or destination.name.lower().replace(' ', '-'),
                travel_date.strftime("%Y-%m-%d"),
            ))
            page.wait_for_timeout(2000)

            # Clicar em buscar
            btn = page.locator('button:has-text("Buscar")')
            if btn.count() > 0 and not btn.is_disabled():
                btn.click()
                log.info("ClickBus: Busca iniciada")
                page.wait_for_timeout(8000)

            browser.close()

            if search_data:
                return self._parse_results(search_data, origin, destination, travel_date)
            return []

    async def _search(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)

    def _parse_results(self, data: list, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Parsear resultados da API low-fare do ClickBus."""
        trips: List[TripSegment] = []

        # Encontrar a rota específica (origem -> destino)
        target_route = None
        for route in data:
            if not isinstance(route, dict):
                continue
            origin_slug = route.get('origin', {}).get('slug', '')
            dest_slug = route.get('destination', {}).get('slug', '')
            if origin_slug == (origin.slug_clickbus or origin.name.lower().replace(' ', '-')) and \
               dest_slug == (destination.slug_clickbus or destination.name.lower().replace(' ', '-')):
                target_route = route
                break

        if not target_route:
            log.warning("ClickBus: Rota não encontrada nos dados low-fare")
            return []

        # Processar departures para a data solicitada
        departures = target_route.get('departures', [])
        travel_date_str = travel_date.strftime("%Y-%m-%d")

        for dep in departures:
            if dep.get('date') != travel_date_str:
                continue

            price = dep.get('price')
            if not price or price < 10.0:
                continue

            # ClickBus não fornece horários reais na API low-fare
            # Criar trecho estimado com horário padrão
            departure = datetime(travel_date.year, travel_date.month, travel_date.day, 8, 0)
            # Estimativa de duração: 70km/h como média
            from src.core.distance import haversine_distance
            dist = haversine_distance(origin, destination)
            duration_hours = int(dist / 70)
            duration_minutes = int((dist / 70 % 1) * 60)
            arrival = departure + timedelta(hours=duration_hours, minutes=duration_minutes)

            trips.append(TripSegment(
                origin_city=origin,
                destination_city=destination,
                departure=departure,
                arrival=arrival,
                price_brl=round(float(price), 2),
                bus_company="ClickBus",
                source=self.source_name,
                booking_url=None,
            ))

        return trips

    def _parse_datetime(self, dt_str: str, travel_date: datetime) -> Optional[datetime]:
        """Parsear string de datetime."""
        if not dt_str:
            return None
        try:
            dt = datetime.fromisoformat(dt_str.replace('Z', '+00:00'))
            return dt.replace(tzinfo=None)
        except (ValueError, AttributeError):
            return None
