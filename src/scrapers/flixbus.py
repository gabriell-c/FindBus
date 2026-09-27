"""FlixBus scraper - Camoufox no DOM real, sem fallback mentiroso."""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import List, Optional

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.scrapers.utils.slugify import slugify_city
from src.config import settings

log = logging.getLogger(__name__)

_HOME_URL = "https://www.flixbus.com.br"
_RESULT_SELECTOR = '[data-e2e="search-result-item"]'


def _slug_for_flixbus(city: City) -> Optional[str]:
    """Retorna o slug FlixBus da cidade ou None."""
    return getattr(city, "slug_flixbus", None)


def build_flixbus_url(origin: City, destination: City, travel_date: date) -> Optional[str]:
    """URL de busca FlixBus usando os slugs das cidades."""
    orig_slug = _slug_for_flixbus(origin)
    dest_slug = _slug_for_flixbus(destination)
    if not orig_slug or not dest_slug:
        return None
    date_str = travel_date.strftime("%d.%m.%Y")
    return f"https://shop.flixbus.com.br/search?departureCity={orig_slug}&arrivalCity={dest_slug}&rideDate={date_str}"


def parse_flixbus_html(html: str, origin: City, destination: City, travel_date: date) -> List[TripSegment]:
    """Extrai trechos do HTML de resultados do FlixBus."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    trips: List[TripSegment] = []
    seen: set[tuple] = set()

    for card in soup.select(_RESULT_SELECTOR):
        # Hora de partida
        dep_time_el = card.select_one('[data-e2e="search-result-departure-time"] time')
        if not dep_time_el:
            continue
        dep_dt_str = dep_time_el.get("datetime", "")
        if not dep_dt_str:
            continue

        # Hora de chegada
        arr_time_el = card.select_one('[data-e2e="search-result-arrival-time"] time')
        if not arr_time_el:
            continue
        arr_dt_str = arr_time_el.get("datetime", "")
        if not arr_dt_str:
            continue

        # Preço
        price_el = card.select_one('[data-e2e="search-result-prices"]')
        if not price_el:
            continue
        price_text = price_el.get_text(strip=True)
        price_match = re.search(r"R\$\s*([\d]+),(\d{2})", price_text)
        if not price_match:
            continue
        price_brl = float(f"{price_match.group(1)}.{price_match.group(2)}")

        # Empresa é FlixBus
        company = "FlixBus"

        try:
            dep = datetime.fromisoformat(dep_dt_str)
            arr = datetime.fromisoformat(arr_dt_str)
            # Converter UTC para horário local (Brasil = UTC-3)
            dep = dep.replace(tzinfo=None) - timedelta(hours=3)
            arr = arr.replace(tzinfo=None) - timedelta(hours=3)
            # Se chegou no dia seguinte
            if arr <= dep:
                arr += timedelta(days=1)
        except (ValueError, TypeError):
            continue

        key = (company, dep.strftime("%H:%M"), arr.strftime("%H:%M"), price_brl)
        if key in seen:
            continue
        seen.add(key)

        trips.append(TripSegment(
            origin_city=origin,
            destination_city=destination,
            departure=dep,
            arrival=arr,
            price_brl=price_brl,
            bus_company=company,
            source="flixbus",
        ))
    return trips


class FlixBusScraper(BaseScraper):
    """Scraper para o site FlixBus usando Camoufox."""
    source_name: str = "flixbus"

    async def _search(self, origin: City, destination: City, travel_date: date) -> List[TripSegment]:
        url = build_flixbus_url(origin, destination, travel_date)
        log.info(f"FlixBus: buscando {origin.name} -> {destination.name} em {travel_date}")

        if not url:
            log.warning(f"FlixBus: cidade sem slug_flixbus — {origin.name} ou {destination.name}")
            return []

        try:
            from camoufox.async_api import AsyncCamoufox

            fox = await AsyncCamoufox(headless=True).start()
            try:
                page = await fox.new_page()

                # Navegar para a homepage
                await page.goto(_HOME_URL, wait_until="domcontentloaded", timeout=30000)
                await page.wait_for_timeout(3000)

                # Fechar popup de cookies se existir
                try:
                    accept_btn = await page.query_selector("#usercentrics-root button, .uc-banner__btn--accept-all")
                    if accept_btn:
                        await accept_btn.click()
                        await page.wait_for_timeout(1000)
                except Exception:
                    pass

                # Preencher origem
                from_field = await page.query_selector("#searchInput-from")
                if from_field:
                    await from_field.click()
                    await page.wait_for_timeout(500)
                    await from_field.type(origin.name)
                    await page.wait_for_timeout(1000)
                    # Selecionar primeira suggestion
                    suggestion = await page.query_selector(".hcr-list-box__scrollable-content li, .hcr-autocomplete__list-box li")
                    if suggestion:
                        await suggestion.click()
                        await page.wait_for_timeout(1000)

                # Preencher destino
                to_field = await page.query_selector("#searchInput-to")
                if to_field:
                    await to_field.click()
                    await page.wait_for_timeout(500)
                    await to_field.type(destination.name)
                    await page.wait_for_timeout(1000)
                    suggestion = await page.query_selector(".hcr-list-box__scrollable-content li, .hcr-autocomplete__list-box li")
                    if suggestion:
                        await suggestion.click()
                        await page.wait_for_timeout(1000)

                # Preencher data
                date_field = await page.query_selector("#dateInput-from")
                if date_field:
                    await date_field.click()
                    await page.wait_for_timeout(1000)
                    # Tentar clicar no dia no calendário
                    day_btn = await page.query_selector(f'button[aria-label*="{travel_date.day}"]')
                    if day_btn:
                        await day_btn.click()
                        await page.wait_for_timeout(2000)
                    else:
                        # Tentar input direto
                        await date_field.fill(travel_date.strftime("%d/%m/%Y"))
                        await page.wait_for_timeout(1000)

                # Clicar "Procurar"
                search_btn = await page.query_selector('[data-e2e="search-button"] button')
                if not search_btn:
                    search_btn = await page.query_selector("button:has-text('Procurar')")
                if not search_btn:
                    log.error("FlixBus: botão de busca não encontrado")
                    return []

                await search_btn.click()
                log.info("FlixBus: buscando passagens...")

                # Aguardar redirecionamento para shop.flixbus.com.br
                await page.wait_for_timeout(5000)

                # Verificar se estamos na página correta
                current_url = page.url
                if "shop.flixbus.com.br" not in current_url:
                    log.warning(f"FlixBus: não redirecionou para shop.flixbus.com.br — URL atual: {current_url}")
                    return []

                # Aguardar carregamento dos resultados
                await page.wait_for_timeout(3000)

                # Capturar HTML dos resultados
                html = await page.content()

                # Parsear resultados
                trips = parse_flixbus_html(html, origin, destination, travel_date)
                log.info(f"FlixBus: {len(trips)} trechos extraídos")
                return trips

            finally:
                await fox.close()

        except Exception as e:
            log.error(f"FlixBus: erro Camoufox: {e}")
            return []
