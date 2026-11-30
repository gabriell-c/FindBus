"""BlaBlaCar scraper - Camoufox sync no DOM real."""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from urllib.parse import quote

from camoufox.sync_api import Camoufox

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper

log = logging.getLogger(__name__)

_TRIP_SELECTOR = 'article[data-testid="e2e-srp-card"]'
_BASE = "https://www.blablacar.com.br"

# ThreadPool global para rodar Camoufox sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=4)


def build_blablacar_url(origin: City, destination: City, travel_date: date) -> str:
    """URL real de busca de ônibus.

    https://www.blablacar.com.br/search?fn={origem}&tn={destino}&db=YYYY-MM-DD
      &seats=1&search_origin=BUS_HOME&transport_type=BUS
    """
    origin_name = quote(origin.name, safe=':/.!~*();,@&=+$?')
    dest_name = quote(destination.name, safe=':/.!~*();,@&=+$?')
    date_str = travel_date.strftime("%Y-%m-%d")
    return (
        f"{_BASE}/search?fn={origin_name}&tn={dest_name}&db={date_str}"
        f"&seats=1&search_origin=BUS_HOME&transport_type=BUS"
    )


def parse_blablacar_html(html: str) -> list[dict]:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    trips: list[dict] = []
    seen: set[tuple] = set()

    for article in soup.select(_TRIP_SELECTOR):
        # Extrair dados dos data-testid
        dep_time_el = article.select_one('[data-testid="e2e-itinerary-departure-time"]')
        if not dep_time_el:
            continue
        dep_time = dep_time_el.get_text(strip=True)

        arr_time_el = article.select_one('[data-testid="e2e-itinerary-arrival-time"]')
        if not arr_time_el:
            continue
        arr_time = arr_time_el.get_text(strip=True)

        price_el = article.select_one('[data-testid="e2e-tripcard-price-price-value"]')
        if not price_el:
            continue
        price_text = price_el.get_text(strip=True)
        price_match = re.search(r"R\$\s*([\d]+),(\d{2})", price_text)
        if not price_match:
            continue
        price = float(f"{price_match.group(1)}.{price_match.group(2)}")

        # Extrair empresa
        carrier_img = article.find("img", class_=re.compile("carrier"))
        company = carrier_img.get("alt", "BlaBlaCar") if carrier_img else "BlaBlaCar"

        key = (company, dep_time, arr_time, price)
        if key in seen:
            continue
        seen.add(key)

        trips.append({
            "departure": dep_time,
            "arrival": arr_time,
            "price": price,
            "company": company.strip(),
            "bus_type": None,
            "booking_url": None,
        })

    return trips


class BlaBlaCarScraper(BaseScraper):
    """Scraper BlaBlaCar: Camoufox abre a busca de ônibus e lê os cards."""

    source_name: str = "blablacar"

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        return build_blablacar_url(origin, destination, travel_date)

    def _fetch_html(self, url: str) -> str:
        """Camoufox sync para buscar HTML.

        ``with Camoufox(...) as browser:`` é obrigatório: só o ``__exit__``
        para o driver sync do Playwright. O padrão antigo (``fox.start()`` +
        ``browser.close()``) vazava o event loop na thread reutilizável do
        backend e quebrava toda Camoufox seguinte no processo com
        "Sync API inside the asyncio loop" (camoufox#82).
        """
        with Camoufox(headless=True) as browser:
            page = browser.new_context().new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                try:
                    page.wait_for_selector(_TRIP_SELECTOR, timeout=40000)
                except Exception as e:
                    log.warning(f"BlaBlaCar: cards não apareceram em {url}: {e}")
                page.wait_for_timeout(2000)
                return page.content()
            finally:
                page.close()

    def _search_sync(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Executado em thread separada."""
        url = self._build_search_url(origin, destination, travel_date)
        log.info(f"BlaBlaCar: acessando {url}")

        try:
            html = self._fetch_html(url)
        except Exception as e:
            log.error(f"BlaBlaCar: erro Camoufox: {e}")
            return []

        raw_trips = parse_blablacar_html(html)
        log.info(
            f"BlaBlaCar: {len(raw_trips)} trechos extraídos de {origin.name} -> {destination.name}"
        )

        trips: list[TripSegment] = []
        for item in raw_trips:
            dep_hour, dep_min = map(int, item["departure"].split(":"))
            arr_hour, arr_min = map(int, item["arrival"].split(":"))
            departure = datetime(
                travel_date.year, travel_date.month, travel_date.day, dep_hour, dep_min
            )
            arrival = datetime(
                travel_date.year, travel_date.month, travel_date.day, arr_hour, arr_min
            )
            if arrival <= departure:
                arrival += timedelta(days=1)

            trips.append(TripSegment(
                origin_city=origin,
                destination_city=destination,
                departure=departure,
                arrival=arrival,
                price_brl=round(float(item["price"]), 2),
                bus_company=item["company"],
                source=self.source_name,
                bus_type=item.get("bus_type"),
                booking_url=item.get("booking_url") or url,
            ))
        return trips

    async def _search(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)
