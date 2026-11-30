"""Buson scraper - API direta com Camoufox."""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from camoufox.sync_api import Camoufox

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper

log = logging.getLogger(__name__)

# ThreadPool global para rodar Camoufox sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=4)


def parse_buson_trip(trip: dict, origin: City, destination: City, travel_date: date) -> TripSegment | None:
    """Extrai uma viagem da resposta da API do Buson."""
    # Extrair informações do segment_xid
    # Formato: COMPANHIA:TIPO:2026-09-29T22:40:00:2026-09-30T05:10:00
    prices = trip.get("prices", [])
    if not prices:
        return None

    price_data = prices[0]
    segment_xid = price_data.get("segment_xids", [""])[0]
    # Formato: COMPANY:TYPE:YYYY-MM-DDTHH:MM:SS:YYYY-MM-DDTHH:MM:SS
    # Usar regex para extrair corretamente os timestamps completos
    match = re.match(
        r"^(.+?):(.+?):(\d{4}-\d{2}-\d{2}T[\d:]+):(\d{4}-\d{2}-\d{2}T[\d:]+)$",
        segment_xid,
    )
    if not match:
        return None

    company = match.group(1)
    bus_type = match.group(2)
    dep_str = match.group(3)
    arr_str = match.group(4)

    try:
        dep = datetime.fromisoformat(dep_str)
        arr = datetime.fromisoformat(arr_str)
        # Verificar se a chegada é no dia seguinte antes de ajustar
        if arr.date() != dep.date():
            # Chegada no dia seguinte - ajustar para o dia da viagem + 1
            arr = arr.replace(year=travel_date.year, month=travel_date.month, day=travel_date.day) + timedelta(days=1)
        else:
            # Mesmo dia - ajustar para o dia da viagem
            arr = arr.replace(year=travel_date.year, month=travel_date.month, day=travel_date.day)
        # Ajustar partida para o dia da viagem
        dep = dep.replace(year=travel_date.year, month=travel_date.month, day=travel_date.day)
    except (ValueError, TypeError):
        return None

    # Extrair preço
    total_cents = price_data.get("total", 0)
    price_brl = total_cents / 100

    return TripSegment(
        origin_city=origin,
        destination_city=destination,
        departure=dep,
        arrival=arr,
        price_brl=round(price_brl, 2),
        bus_company=company,
        source="buson",
        bus_type=bus_type,
    )


class BusonScraper(BaseScraper):
    """Scraper Buson: API direta com Camoufox."""

    source_name: str = "buson"

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        return "https://www.buson.com.br"

    def _search_sync(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Busca via API do Buson."""
        log.info(f"Buson: buscando {origin.name} -> {destination.name} em {travel_date}")

        api_data = None

        def on_response(resp):
            nonlocal api_data
            if "/napi/searches/" in resp.url and resp.status == 200:
                try:
                    data = resp.json()
                    if "trips" in data:
                        api_data = data
                except Exception:
                    pass

        fox = None
        page = None
        try:
            fox = Camoufox(headless=True)
            fox.start()
            browser = fox.browser
            page = browser.new_context().new_page()

            page.on("response", on_response)

            # Abrir página inicial
            page.goto("https://www.buson.com.br", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)

            # Remover banner de cookies
            page.evaluate("""() => {
                const banner = document.querySelector('.consent-banner-backdrop');
                if (banner) banner.remove();
                const btn = Array.from(document.querySelectorAll('button')).find(b =>
                    (b.innerText || '').toLowerCase().includes('continuar')
                );
                if (btn) btn.click();
            }""")
            page.wait_for_timeout(2000)

            # Preencher origem
            origin_input = page.query_selector('input[placeholder*="Origem" i]')
            if origin_input:
                origin_input.fill(origin.name)
                page.wait_for_timeout(1500)
                page.keyboard.press("ArrowDown")
                page.wait_for_timeout(500)
                page.keyboard.press("Enter")
                page.wait_for_timeout(2000)

            # Preencher destino
            dest_input = page.query_selector('input[placeholder*="Destino" i]')
            if dest_input:
                dest_input.fill(destination.name)
                page.wait_for_timeout(1500)
                page.keyboard.press("ArrowDown")
                page.wait_for_timeout(500)
                page.keyboard.press("Enter")
                page.wait_for_timeout(2000)

            # Submeter formulário
            form = page.query_selector("form")
            if form:
                form.evaluate("form => form.submit()")

            # Aguardar resposta da API (até 20 segundos)
            for _ in range(20):
                if api_data:
                    break
                page.wait_for_timeout(1000)

            if not api_data:
                log.warning("Buson: nenhuma resposta da API capturada")
                return []

            trips = []
            seen: set[tuple] = set()
            for trip in api_data.get("trips", []):
                segment = parse_buson_trip(trip, origin, destination, travel_date)
                if segment:
                    key = (segment.bus_company, segment.departure.strftime("%H:%M"), segment.arrival.strftime("%H:%M"), segment.price_brl)
                    if key not in seen:
                        seen.add(key)
                        trips.append(segment)

            log.info(f"Buson: {len(trips)} trechos extraídos")
            return trips

        except Exception as e:
            log.error(f"Buson: erro na busca: {e}")
            return []
        finally:
            try:
                if page is not None:
                    page.close()
            except Exception:
                pass
            # fox.__exit__ fecha o browser E para o driver sync do Playwright.
            # É obrigatório: só isso impede o vazamento do event loop que quebra
            # toda Camoufox seguinte na thread reutilizável do backend
            # ("Sync API inside the asyncio loop", camoufox#82).
            if fox is not None:
                try:
                    fox.__exit__(None, None, None)
                except Exception:
                    pass

    async def _search(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)
