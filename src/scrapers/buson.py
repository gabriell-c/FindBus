"""Buson scraper - Camoufox no DOM real, sem fallback mentiroso."""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import List, Optional
from urllib.parse import quote

import httpx

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper

log = logging.getLogger(__name__)

_TRIP_SELECTOR = '[data-cy-type="departure-card"]'
_SUGGESTIONS_URL = (
    "https://www.buson.com.br/napi/flex/suggestions/points-of-interest"
)


def build_buson_url(origin_uuid: str, dest_uuid: str, travel_date: date) -> str:
    date_str = travel_date.strftime("%Y-%m-%d")
    return (
        f"https://www.buson.com.br/pt/bus-schedules-results/{origin_uuid}/{dest_uuid}"
        f"?outbound_date={date_str}&adults=1"
    )


async def buson_resolve_city_uuid(city: City) -> Optional[str]:
    """Resolve cidade para UUID do Buson.

    A URL de busca usa o UUID da cidade (`parent_id`), não o da estação.
    """
    if city.slug_buson:
        return city.slug_buson

    lat = city.lat or 0.0
    lon = city.lon or 0.0
    query = quote(city.name[:40])
    url = f"{_SUGGESTIONS_URL}?lat={lat}&lon={lon}&q={query}&maxResults=5"

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        log.error(f"Buson: erro ao resolver UUID para {city.name}: {e}")
        return None

    suggestions = data.get("suggestions") or []
    city_name = city.name.casefold()
    for sug in suggestions:
        parent_id = sug.get("parent_id")
        label = (sug.get("label") or "").casefold()
        if parent_id and (city_name in label or label in city_name):
            log.info(f"Buson: UUID {parent_id} para {city.name}")
            return parent_id

    for sug in suggestions:
        parent_id = sug.get("parent_id")
        if parent_id:
            log.info(f"Buson: UUID fallback {parent_id} para {city.name}")
            return parent_id

    log.warning(f"Buson: não encontrou UUID para {city.name}")
    return None


def _parse_price(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    cleaned = str(text).strip().replace("R$", "").replace(" ", "")
    cleaned = cleaned.replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return value if value > 0 else None


def parse_buson_html(html: str) -> List[dict]:
    """Extrai trechos reais dos cards data-cy. Só retorna card com horário + preço."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    trips: List[dict] = []
    seen: set[tuple] = set()

    for card in soup.select(_TRIP_SELECTOR):
        name = (card.get("data-cy-name") or "").strip()
        price_btn = card.select_one('[data-cy="select-departure"]')
        price = _parse_price(price_btn.get_text(" ", strip=True) if price_btn else None)
        if price is None:
            continue

        locations = card.select_one('[data-cy="departure-card-locations"]')
        if locations is None:
            continue

        loc_text = locations.get_text(" ", strip=True)
        loc_clean = loc_text.replace(" ", " ").replace(" ", " ")

        dep_match = re.search(r"sa[íi]da\s*(\d{1,2}:\d{2})", loc_clean, re.IGNORECASE)
        arr_match = re.search(r"cheg[áa]da\s*(\d{1,2}:\d{2})", loc_clean, re.IGNORECASE)
        if not dep_match or not arr_match:
            continue

        key = (name, dep_match.group(1), arr_match.group(1), price)
        if key in seen:
            continue
        seen.add(key)

        trips.append({
            "departure": dep_match.group(1),
            "arrival": arr_match.group(1),
            "price": price,
            "company": name or "Buson",
        })

    return trips


class BusonScraper(BaseScraper):
    """Scraper Buson: Camoufox abre a URL de resultados e lê os cards."""

    source_name: str = "buson"

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        origin_uuid = origin.slug_buson or "origin"
        dest_uuid = destination.slug_buson or "destination"
        return build_buson_url(origin_uuid, dest_uuid, travel_date)

    async def _fetch_html(self, url: str) -> str:
        from camoufox.async_api import AsyncCamoufox

        fox = await AsyncCamoufox(headless=True).start()
        try:
            page = await fox.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=40000)
            try:
                await page.wait_for_selector(_TRIP_SELECTOR, timeout=20000)
            except Exception as e:
                log.warning(f"Buson: cards não apareceram em {url}: {e}")
            for _ in range(6):
                await page.evaluate("window.scrollBy(0, 900)")
                await page.wait_for_timeout(400)
            await page.wait_for_timeout(800)
            return await page.content()
        finally:
            await fox.close()

    async def _search(self, origin: City, destination: City, travel_date: date) -> List[TripSegment]:
        origin_uuid = origin.slug_buson or await buson_resolve_city_uuid(origin)
        dest_uuid = destination.slug_buson or await buson_resolve_city_uuid(destination)

        if not origin_uuid or not dest_uuid:
            log.error(
                f"Buson: não conseguiu resolver UUIDs para {origin.name} -> {destination.name}"
            )
            return []

        url = build_buson_url(origin_uuid, dest_uuid, travel_date)
        log.info(f"Buson: acessando {url}")

        try:
            html = await self._fetch_html(url)
        except Exception as e:
            log.error(f"Buson: erro Camoufox: {e}")
            return []

        raw_trips = parse_buson_html(html)
        log.info(f"Buson: {len(raw_trips)} trechos extraídos de {origin.name} -> {destination.name}")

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
                booking_url=url,
            ))
        return trips
