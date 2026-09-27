"""BlaBlaCar scraper - Camoufox no DOM real, sem fallback mentiroso."""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import List, Optional
from urllib.parse import quote, urljoin

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper

log = logging.getLogger(__name__)

_TRIP_SELECTOR = '[data-testid="e2e-srp-card"]'
_BASE = "https://www.blablacar.com.br"


def build_blablacar_url(origin: City, destination: City, travel_date: date) -> str:
    """URL real de busca de ônibus.

    https://www.blablacar.com.br/search?fn={origem}&tn={destino}&db=YYYY-MM-DD
      &seats=1&search_origin=BUS_HOME&transport_type=BUS
    """
    origin_name = origin.name.strip()
    dest_name = destination.name.strip()
    date_str = travel_date.strftime("%Y-%m-%d")
    return (
        f"{_BASE}/search"
        f"?fn={quote(origin_name)}"
        f"&tn={quote(dest_name)}"
        f"&db={date_str}"
        f"&seats=1&search_origin=BUS_HOME&transport_type=BUS"
    )


def _parse_price(raw: Optional[str]) -> Optional[float]:
    if raw is None:
        return None
    text = str(raw).replace("\xa0", " ").replace("R$", "").strip()
    text = re.sub(r"[^\d,.-]", "", text)
    if not text:
        return None
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value > 0 else None


def parse_blablacar_html(html: str) -> List[dict]:
    """Extrai trechos reais dos cards e2e-srp-card."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    trips: List[dict] = []
    seen: set[tuple] = set()

    for card in soup.select(_TRIP_SELECTOR):
        dep_el = card.select_one('[data-testid="e2e-itinerary-departure-time"]')
        arr_el = card.select_one('[data-testid="e2e-itinerary-arrival-time"]')
        price_el = card.select_one('[data-testid="e2e-tripcard-price-price-value"]')
        if price_el is None:
            price_el = card.select_one('[data-testid="ab-tripcard-discounted-price"]')
        class_el = card.select_one('[data-testid="e2e-tripcard-price-class"]')
        carrier = card.select_one('img[data-testid="e2e-carrier-data"]')
        link = card.select_one('a[href*="/trip"]')

        dep_text = dep_el.get_text(" ", strip=True) if dep_el else ""
        arr_text = arr_el.get_text(" ", strip=True) if arr_el else ""
        dep_match = re.search(r"(\d{1,2}:\d{2})", dep_text)
        arr_match = re.search(r"(\d{1,2}:\d{2})", arr_text)
        price = _parse_price(price_el.get_text(" ", strip=True) if price_el else None)
        if not dep_match or not arr_match or price is None:
            continue

        company = (carrier.get("alt") if carrier else None) or "BlaBlaCar"
        bus_type = class_el.get_text(" ", strip=True) if class_el else None
        href = link.get("href") if link else None
        booking_url = urljoin(_BASE, href) if href else None

        key = (company, dep_match.group(1), arr_match.group(1), price, bus_type)
        if key in seen:
            continue
        seen.add(key)

        trips.append({
            "departure": dep_match.group(1),
            "arrival": arr_match.group(1),
            "price": price,
            "company": company.strip(),
            "bus_type": bus_type or None,
            "booking_url": booking_url,
        })

    return trips


class BlaBlaCarScraper(BaseScraper):
    """Scraper BlaBlaCar: Camoufox abre a busca de ônibus e lê os cards."""

    source_name: str = "blablacar"

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        return build_blablacar_url(origin, destination, travel_date)

    async def _fetch_html(self, url: str) -> str:
        from camoufox.async_api import AsyncCamoufox

        fox = await AsyncCamoufox(headless=True).start()
        try:
            page = await fox.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=40000)
            try:
                await page.wait_for_selector(_TRIP_SELECTOR, timeout=25000)
            except Exception as e:
                log.warning(f"BlaBlaCar: cards não apareceram em {url}: {e}")
            await page.wait_for_timeout(1500)
            return await page.content()
        finally:
            await fox.close()

    async def _search(self, origin: City, destination: City, travel_date: date) -> List[TripSegment]:
        url = self._build_search_url(origin, destination, travel_date)
        log.info(f"BlaBlaCar: acessando {url}")

        try:
            html = await self._fetch_html(url)
        except Exception as e:
            log.error(f"BlaBlaCar: erro Camoufox: {e}")
            return []

        raw_trips = parse_blablacar_html(html)
        log.info(
            f"BlaBlaCar: {len(raw_trips)} trechos extraídos de {origin.name} -> {destination.name}"
        )

        trips: List[TripSegment] = []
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
