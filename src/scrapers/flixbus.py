"""
Scraper para o site FlixBus usando Playwright (browser automation).
Usa a API síncrona do Playwright dentro de thread para evitar NotImplementedError
no subprocesso do asyncio em Windows + Python 3.13.
Nota: FlixBus redireciona para Booking.com, então os dados podem não estar disponíveis.
"""
import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import List, Optional
from playwright.sync_api import sync_playwright

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)

# ThreadPool global para rodar Playwright sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=4)


class FlixBusScraper(BaseScraper):
    """Scraper para o site FlixBus usando Playwright sync."""
    source_name: str = "flixbus"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    def _search_sync(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Executado em thread separada — API síncrona do Playwright."""
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()

            log.info(f"FlixBus: Buscando {origin.name} -> {destination.name}")
            page.context.set_extra_http_headers({
                "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
            })
            page.goto("https://www.flixbus.com.br/", wait_until="domcontentloaded", timeout=30000)

            search_data = None
            final_url = None

            def handle_response(response):
                nonlocal search_data
                if 'api' in response.url and response.status == 200:
                    try:
                        data = response.json()
                        if 'data' in data and 'search' in str(data):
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
                setVal("searchInput-from", "%s");
                setVal("searchInput-to", "%s");
            }''' % (origin.name, destination.name))
            page.wait_for_timeout(1000)

            # Selecionar sugestões
            option = page.locator(f'[role="option"]:has-text("{origin.name}")')
            if option.count() > 0:
                option.first.click()
                page.wait_for_timeout(500)
            option2 = page.locator(f'[role="option"]:has-text("{destination.name}")')
            if option2.count() > 0:
                option2.first.click()
                page.wait_for_timeout(500)

            # Preencher data
            date_str = travel_date.strftime("%d/%m/%Y")
            page.evaluate(f'''() => {{
                const input = document.getElementById("dateInput-from");
                if (input) {{
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    setter.call(input, "{date_str}");
                    input.dispatchEvent(new Event("input", {{ bubbles: true }}));
                    input.dispatchEvent(new Event("change", {{ bubbles: true }}));
                }}
            }}''')
            page.wait_for_timeout(500)

            # Clicar em buscar
            btn = page.locator('button:has-text("Procurar")')
            if btn.count() > 0 and not btn.is_disabled():
                btn.click()
                log.info("FlixBus: Busca iniciada")
                page.wait_for_timeout(8000)

            final_url = page.url
            browser.close()

            # FlixBus redireciona para Booking.com
            if 'booking.com' in final_url:
                log.warning("FlixBus: Redirecionado para Booking.com - dados não disponíveis")
                return []

            if not search_data:
                log.warning("FlixBus: Nenhum dado retornado da API")
                return []

            return self._parse_results(search_data, origin, destination, travel_date)

    async def _search(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)

    def _parse_results(self, data: dict, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Parsear resultados da API do FlixBus."""
        trips: List[TripSegment] = []
        # FlixBus não retorna dados diretamente, apenas redireciona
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
