"""ClickBus scraper - Camoufox acessando a API v6 de trips via captura de rede."""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import List, Optional

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)

_API_TRIPS_PATTERN = "bff.clickbus.com/web/api/v6/trips"
_BOOKING_BASE = "https://www.clickbus.com.br"


def _slug_for_clickbus(city: City) -> Optional[str]:
    """Retorna o slug ClickBus da cidade ou None."""
    return getattr(city, "slug_clickbus", None)


def build_clickbus_url(origin: City, destination: City, travel_date: date) -> Optional[str]:
    """URL de busca ClickBus usando os slugs das cidades.

    Retorna None se alguma cidade não tiver slug.
    """
    orig_slug = _slug_for_clickbus(origin)
    dest_slug = _slug_for_clickbus(destination)
    if not orig_slug or not dest_slug:
        return None
    date_str = travel_date.strftime("%Y-%m-%d")
    return f"https://www.clickbus.com.br/onibus/{orig_slug}/{dest_slug}?departureDate={date_str}"


def parse_clickbus_api(data: dict) -> List[dict]:
    """Extrai trechos da resposta da API v6 do ClickBus."""
    trips_json: List[dict] = data.get("trips", [])
    results: List[dict] = []
    seen: set[tuple] = set()

    for trip in trips_json:
        trip_price = trip.get("price")
        if trip_price is None or trip_price <= 0:
            continue
        trip_type = trip.get("type", "direct")

        for part in trip.get("parts", []):
            dep_time = (part.get("departure") or {}).get("time", "")
            arr_time = (part.get("arrival") or {}).get("time", "")
            if not dep_time or not arr_time:
                continue

            company = (part.get("travelCompany") or {}).get("name", "ClickBus")
            bus_type = (part.get("serviceClass") or {}).get("name")
            part_price = part.get("price") or trip_price

            # Hora simples HH:MM (ignoramos timezone)
            dep_hhmm = dep_time[:5]
            arr_hhmm = arr_time[:5]

            key = (company, dep_hhmm, arr_hhmm, part_price, bus_type, trip_type)
            if key in seen:
                continue
            seen.add(key)

            results.append({
                "departure": dep_hhmm,
                "arrival": arr_hhmm,
                "price": float(part_price),
                "company": company.strip() if company else "ClickBus",
                "bus_type": bus_type,
                "trip_type": trip_type,
                "booking_url": _BOOKING_BASE,
            })

    return results


class ClickBusScraper(BaseScraper):
    """Scraper ClickBus: Camoufox acessa homepage, depois a URL de resultados
    e captura a resposta da API v6/trips via network interception."""

    source_name: str = "clickbus"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        url = build_clickbus_url(origin, destination, travel_date)
        if not url:
            raise ValueError(
                f"ClickBus: slug não encontrado para "
                f"{origin.name} ({origin.state}) -> {destination.name} ({destination.state})"
            )
        return url

    async def _fetch_api_data(self, url: str) -> Optional[dict]:
        """Navega via Camoufox e captura a resposta da API de trips."""
        from camoufox.async_api import AsyncCamoufox

        fox = await AsyncCamoufox(headless=True).start()
        try:
            page = await fox.new_page()

            api_data: Optional[dict] = None

            async def on_response(resp):
                nonlocal api_data
                try:
                    resp_url = resp.url
                    if _API_TRIPS_PATTERN in resp_url and resp.status == 200:
                        body = await resp.text()
                        try:
                            parsed = json.loads(body)
                            if isinstance(parsed, dict) and parsed.get("trips"):
                                api_data = parsed
                        except json.JSONDecodeError:
                            pass
                except Exception:
                    pass

            page.on("response", on_response)

            # 1) Homepage para cookies/session
            await page.goto(_BOOKING_BASE, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(3000)

            # 2) URL de resultados (dispara a chamada da API)
            await page.goto(url, wait_until="networkidle", timeout=60000)
            await page.wait_for_timeout(5000)

            return api_data
        finally:
            await fox.close()

    async def _search(self, origin: City, destination: City, travel_date: date) -> List[TripSegment]:
        url = self._build_search_url(origin, destination, travel_date)
        log.info(f"ClickBus: buscando {origin.name} -> {destination.name} em {travel_date}")

        try:
            api_data = await self._fetch_api_data(url)
        except Exception as e:
            log.error(f"ClickBus: erro Camoufox: {e}")
            return []

        if api_data is None:
            log.warning(f"ClickBus: nenhuma resposta da API capturada para {url}")
            return []

        raw_trips = parse_clickbus_api(api_data)
        log.info(
            f"ClickBus: {len(raw_trips)} trechos extraídos de {origin.name} -> {destination.name}"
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
            # Se chegou no dia seguinte (hora menor que saída)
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
