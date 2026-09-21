import logging
from datetime import datetime
from typing import List

import requests
from bs4 import BeautifulSoup

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)

class FlixBusScraper(BaseScraper):
    """Scraper MVP para o site FlixBus (versão simplificada)."""
    source_name: str = "flixbus"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    def _search(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        url = self._build_search_url(origin, destination, travel_date)
        html = self._fetch_page(url)
        return self._parse_results(html, origin, destination)

    def _build_search_url(self, origin: City, destination: City, travel_date: datetime) -> str:
        # TODO: Implementar lógica real de construção da URL
        return f"https://www.flixbus.com.br/busca?from={origin.slug_flixbus}&to={destination.slug_flixbus}&date={travel_date.strftime('%Y-%m-%d')}"

    def _fetch_page(self, url: str) -> str:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7"
        }
        response = requests.get(url, headers=headers, timeout=settings.scraping.timeout_seconds)
        if response.status_code == 429:
            raise RuntimeError("Bloqueio anti‑bot Detectado (HTTP 429)")
        if response.status_code == 404:
            # Treat not found as empty result set
            return ""
        response.raise_for_status()
        return response.text

    def _parse_results(self, html: str, origin: City, destination: City) -> List[TripSegment]:
        soup = BeautifulSoup(html, "html.parser")
        trips: List[TripSegment] = []
        for item in soup.select("div.result-item"):
            try:
                dep_str = item.select_one(".departure-time").get_text(strip=True)
                arr_str = item.select_one(".arrival-time").get_text(strip=True)
                travel_date = datetime.now().date()
                departure = datetime.combine(travel_date, datetime.strptime(dep_str, "%H:%M").time())
                arrival = datetime.combine(travel_date, datetime.strptime(arr_str, "%H:%M").time())
                price_raw = item.select_one(".price").get_text(strip=True).replace("R$", "").replace(",", ".")
                price = float(price_raw)
                company = "FlixBus"
                link_tag = item.select_one("a.book")
                booking_url = link_tag["href"] if link_tag else None
                segment = TripSegment(
                    origin_city=origin,
                    destination_city=destination,
                    departure=departure,
                    arrival=arrival,
                    price_brl=price,
                    bus_company=company,
                    source=self.source_name,
                    booking_url=booking_url,
                )
                trips.append(segment)
            except Exception as exc:
                log.debug("Falha ao parsear item de FlixBus: %s", exc)
                continue
        return trips

    def _search(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        try:
            url = self._build_search_url(origin, destination, travel_date)
            html = self._fetch_page(url)
            return self._parse_results(html, origin, destination)
        except Exception as e:
            log.warning(f"FlixBusScraper error: {e}")
            return []
