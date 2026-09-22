"""
Scraper para o site Buser usando Playwright (browser automation).
"""
import logging
from datetime import datetime, timedelta
from typing import List, Optional
from playwright.async_api import async_playwright

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)


class BuserScraper(BaseScraper):
    """Scraper para o site Buser usando Playwright."""
    source_name: str = "buser"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    async def _search(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Buscar trechos no Buser usando Playwright."""
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page = await browser.new_page()

                log.info(f"Buser: Buscando {origin.name} -> {destination.name}")
                await page.context.set_extra_http_headers({
                    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
                })
                await page.goto("https://www.buser.com.br/", wait_until="domcontentloaded", timeout=30000)

                search_data = None

                async def handle_response(response):
                    nonlocal search_data
                    if 'api/search?origemSlug' in response.url and response.status == 200:
                        try:
                            search_data = await response.json()
                        except Exception:
                            pass

                page.on('response', handle_response)

                # Preencher origem
                origin_input = page.locator('input[id="origem"]')
                await origin_input.click()
                await page.wait_for_timeout(500)

                # Selecionar sugestão
                suggestion = page.locator(f'[role="option"]:has-text("{origin.name}")')
                if await suggestion.count() > 0:
                    await suggestion.first.click()
                    await page.wait_for_timeout(500)
                else:
                    await origin_input.fill(origin.name)
                    await page.wait_for_timeout(1000)
                    suggestion = page.locator(f'[role="option"]:has-text("{origin.name.split()[0]}")')
                    if await suggestion.count() > 0:
                        await suggestion.first.click()
                        await page.wait_for_timeout(500)

                # Preencher destino
                dest_input = page.locator('input[id="destino"]')
                await dest_input.click()
                await dest_input.fill(destination.name)
                await page.wait_for_timeout(1000)

                suggestion2 = page.locator(f'[role="option"]:has-text("{destination.name}")')
                if await suggestion2.count() > 0:
                    await suggestion2.first.click()
                    await page.wait_for_timeout(500)

                # Preencher data
                date_input = page.locator('input[id="ada-input-87"]')
                date_str = travel_date.strftime("%d/%m/%Y")
                await page.evaluate(f'''() => {{
                    const input = document.getElementById("ada-input-87");
                    if (input) {{
                        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                        setter.call(input, "{date_str}");
                        input.dispatchEvent(new Event("input", {{ bubbles: true }}));
                        input.dispatchEvent(new Event("change", {{ bubbles: true }}));
                    }}
                }}''')
                await page.wait_for_timeout(500)

                # Clicar em buscar
                btn = page.locator('button:has-text("Buscar")')
                if await btn.count() > 0 and not await btn.is_disabled():
                    await btn.click()
                    log.info("Buser: Busca iniciada")
                    await page.wait_for_timeout(8000)

                await browser.close()
                if search_data:
                    return self._parse_results(search_data, origin, destination, travel_date)
                return []

        except Exception as e:
            log.error(f"BuserScraper error: {e}")
            return []

    def _parse_results(self, data: dict, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Parsear resultados da API do Buser."""
        trips: List[TripSegment] = []

        # Buser retorna trechos em groups_by_date
        groups_by_date = data.get('groups_by_date', [])
        if not groups_by_date:
            log.warning("Buser: Nenhum grupo encontrado em groups_by_date")
            return []

        # Mapear company_id para nomes
        company_map = {
            860: "Buser",
            1: "Viação",
            2: "Expresso",
            3: "Gontijo",
            4: "Pássaro",
            5: "Cometa",
            6: "Penha",
            7: "Catarinense",
            8: "São Luiz",
            9: "Unicadros",
            10: "Eucatur",
        }

        for group in groups_by_date:
            if not isinstance(group, dict):
                continue

            # Pegar a lista de grupos (trechos) para esta data
            grupos = group.get('grupos', [])
            if not isinstance(grupos, list):
                continue

            for trecho in grupos[:15]:  # Limitar a 15 trechos
                try:
                    # Extrair preço
                    extra = trecho.get('extra_mkp_extra', {})
                    price = extra.get('preco_final') or trecho.get('preco_rodoviaria')
                    if not price or price < 10.0:
                        continue

                    # Extrair horários
                    departure_str = trecho.get('datetime_ida', '')
                    arrival_str = trecho.get('chegada_ida', '')

                    departure = self._parse_datetime(departure_str, travel_date)
                    arrival = self._parse_datetime(arrival_str, travel_date)

                    if not departure or not arrival:
                        continue

                    # Extrair empresa
                    company_id = trecho.get('company_id')
                    company = company_map.get(company_id, "Buser")

                    trips.append(TripSegment(
                        origin_city=origin,
                        destination_city=destination,
                        departure=departure,
                        arrival=arrival,
                        price_brl=round(float(price), 2),
                        bus_company=company,
                        source=self.source_name,
                        booking_url=None,
                    ))
                except Exception as e:
                    log.debug(f"Erro ao extrair trecho: {e}")
                    continue

        return trips

    def _parse_datetime(self, dt_str: str, travel_date: datetime) -> Optional[datetime]:
        """Parsear string de datetime."""
        if not dt_str:
            return None
        try:
            # Format: "2026-09-28T20:30:00-03:00"
            dt = datetime.fromisoformat(dt_str.replace('Z', '+00:00'))
            return dt.replace(tzinfo=None)
        except (ValueError, AttributeError):
            return None
