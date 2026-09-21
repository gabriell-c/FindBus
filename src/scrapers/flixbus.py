import logging
from datetime import datetime
from typing import List

from scrapling.fetchers.stealth_chrome import StealthyFetcher

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)

class FlixBusScraper(BaseScraper):
    """Scraper para o site FlixBus usando Scrapling para evitar anti-bot."""
    source_name: str = "flixbus"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    def _search(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        url = self._build_search_url(origin, destination, travel_date)
        try:
            html = self._fetch_page(url)
            return self._parse_results(html, origin, destination)
        except RuntimeError:
            # Re-raise anti-bot errors
            raise
        except Exception as e:
            log.warning(f"FlixBusScraper error: {e}")
            return []

    def _build_search_url(self, origin: City, destination: City, travel_date: datetime) -> str:
        # Use slugs if available, otherwise use formatted city names
        origin_slug = getattr(origin, 'slug_flixbus', None) or self._format_city_name(origin.name)
        dest_slug = getattr(destination, 'slug_flixbus', None) or self._format_city_name(destination.name)

        return f"https://www.flixbus.com.br/busca?from={origin_slug}&to={dest_slug}&date={travel_date.strftime('%Y-%m-%d')}"

    def _format_city_name(self, city_name: str) -> str:
        """Format city name to URL-friendly format."""
        import unicodedata
        # Remove accents and spaces
        normalized = unicodedata.normalize('NFKD', city_name).encode('ASCII', 'ignore').decode('ASCII')
        # Convert to lowercase and replace spaces with hyphens
        return normalized.lower().replace(' ', '-')

    def _fetch_page(self, url: str) -> str:
        """Fetch page using Scrapling with anti-bot protection."""
        response = StealthyFetcher.fetch(
            url,
            useragent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            extra_headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
                "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
            },
            timeout=settings.scraping.timeout_seconds * 1000,
        )

        status = getattr(response, "status", None)
        if not isinstance(status, int):
            status = getattr(response, "status_code", 200)
        if status == 429:
            raise RuntimeError("Bloqueio anti-bot Detectado (HTTP 429)")
        if status == 404:
            return ""
        if hasattr(response, "raise_for_status"):
            response.raise_for_status()
        if hasattr(response, "html") and isinstance(response.html, str):
            return response.html
        if hasattr(response, "body") and isinstance(response.body, bytes):
            return response.body.decode("utf-8", errors="ignore")
        return str(getattr(response, "html_content", getattr(response, "text", response)))

    def _parse_results(self, html: str, origin: City, destination: City) -> List[TripSegment]:
        from bs4 import BeautifulSoup
        from datetime import datetime

        soup = BeautifulSoup(html, "html.parser")
        trips: List[TripSegment] = []
        travel_date = datetime.now().date()

        for item in soup.select("div.result-item"):
            try:
                dep_str = item.select_one(".departure-time").get_text(strip=True)
                arr_str = item.select_one(".arrival-time").get_text(strip=True)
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
