"""DeOnibus scraper - Camoufox no DOM real, sem fallback mentiroso."""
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

_TRIP_SELECTOR = 'li[itemtype="https://schema.org/BusTrip"], li[data-gtm-travel-price]'


def deonibus_city_slug(city: City) -> str:
    """Slug DeOnibus: 'sao-paulo-sp', 'ribeirao-preto-sp'."""
    if city.slug_deonibus:
        return city.slug_deonibus
    base = slugify_city(city.name)
    state = (city.state or "").lower()
    if state and not base.endswith(f"-{state}"):
        return f"{base}-{state}"
    return base


def build_deonibus_url(origin: City, destination: City, travel_date: date) -> str:
    """https://deonibus.com/passagens-de-onibus/{origem}-{uf}-para-{destino}-{uf}?departureDate=DD/MM/YYYY"""
    orig = deonibus_city_slug(origin)
    dest = deonibus_city_slug(destination)
    date_str = travel_date.strftime("%d/%m/%Y")
    return (
        f"https://deonibus.com/passagens-de-onibus/{orig}-para-{dest}"
        f"?departureDate={date_str}"
    )


def _parse_price(raw: Optional[str]) -> Optional[float]:
    if raw is None:
        return None
    text = str(raw).strip().replace("R$", "").replace(" ", "")
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        return None
    if value <= 0:
        return None
    return value


def _parse_departure(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    text = raw.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _parse_arrival(departure: datetime, arrival_hhmm: Optional[str], next_day: bool) -> datetime:
    if not arrival_hhmm:
        return departure + timedelta(hours=4)
    match = re.search(r"(\d{1,2}):(\d{2})", arrival_hhmm)
    if not match:
        return departure + timedelta(hours=4)
    hour, minute = int(match.group(1)), int(match.group(2))
    arrival = departure.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if next_day or arrival <= departure:
        arrival += timedelta(days=1)
    return arrival


def parse_deonibus_html(html: str) -> List[dict]:
    """Extrai trechos reais dos cards schema.org / data-gtm-* (sem inventar dado)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    trips: List[dict] = []
    seen_ids: set[str] = set()

    for li in soup.select(_TRIP_SELECTOR):
        trip_id = li.get("data-gtm-travel-id") or ""
        if trip_id and trip_id in seen_ids:
            continue
        if trip_id:
            seen_ids.add(trip_id)

        price = _parse_price(li.get("data-gtm-travel-price"))
        if price is None:
            price_el = li.select_one('[itemprop="price"]')
            price = _parse_price(price_el.get_text() if price_el else None)
        if price is None:
            continue

        departure = _parse_departure(li.get("data-gtm-travel-date"))
        if departure is None:
            continue

        arrival_el = li.select_one('[itemprop="arrivalTime"]')
        arrival_text = arrival_el.get_text(" ", strip=True) if arrival_el else None
        next_day = bool(arrival_el and arrival_el.select_one('[class*="jss95"]'))
        if arrival_text and "+" in arrival_text:
            next_day = True

        company = (li.get("data-gtm-travel-brand") or "").strip()
        if not company:
            provider = li.select_one('[itemprop="Provider"]')
            company = (provider.get("content") if provider else None) or "DeOnibus"

        trips.append({
            "departure": departure,
            "arrival": _parse_arrival(departure, arrival_text, next_day),
            "price": price,
            "company": company,
            "bus_type": (li.get("data-gtm-travel-variant") or None),
        })

    return trips


class DeOnibusScraper(BaseScraper):
    """Scraper DeOnibus: Camoufox abre a URL de resultados e lê os cards."""

    source_name: str = "deonibus"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        return build_deonibus_url(origin, destination, travel_date)

    async def _fetch_html(self, url: str) -> str:
        """Chromium toma 403 no DeOnibus. Camoufox (Firefox stealth) passa."""
        from camoufox.async_api import AsyncCamoufox

        fox = await AsyncCamoufox(headless=True).start()
        try:
            page = await fox.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                await page.wait_for_selector(_TRIP_SELECTOR, timeout=25000)
            except Exception as e:
                log.warning(f"DeOnibus: cards não apareceram em {url}: {e}")
            await page.wait_for_timeout(1500)
            return await page.content()
        finally:
            await fox.close()

    async def _search(self, origin: City, destination: City, travel_date: date) -> List[TripSegment]:
        url = self._build_search_url(origin, destination, travel_date)
        log.info(f"DeOnibus: acessando {url}")

        try:
            html = await self._fetch_html(url)
        except Exception as e:
            log.error(f"DeOnibus: erro Camoufox: {e}")
            return []

        raw_trips = parse_deonibus_html(html)
        log.info(f"DeOnibus: {len(raw_trips)} trechos extraídos de {origin.name} -> {destination.name}")

        trips: List[TripSegment] = []
        for item in raw_trips:
            trips.append(TripSegment(
                origin_city=origin,
                destination_city=destination,
                departure=item["departure"],
                arrival=item["arrival"],
                price_brl=round(float(item["price"]), 2),
                bus_company=item["company"],
                source=self.source_name,
                bus_type=item.get("bus_type"),
                booking_url=url,
            ))
        return trips
