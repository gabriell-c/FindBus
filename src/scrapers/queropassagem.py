"""QueroPassagem scraper - server-rendered POST form."""
import logging
from datetime import datetime
from typing import List
import re

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)


class QueroPassagemScraper(BaseScraper):
    """Scraper para o site QueroPassagem."""
    source_name: str = "queropassagem"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    async def _search(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        import urllib.request
        import urllib.parse

        origin_slug = self._format_city_name(origin.name)
        dest_slug = self._format_city_name(destination.name)

        data = urllib.parse.urlencode({
            "origem": origin.name,
            "destino": destination.name,
            "data_ida": travel_date.strftime("%Y-%m-%d")
        }).encode()

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "pt-BR,pt;q=0.9",
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": "https://www.queropassagem.com.br/",
        }

        try:
            req = urllib.request.Request(
                "https://www.queropassagem.com.br/onibus?search=true",
                data=data,
                headers=headers,
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=settings.scraping.timeout_seconds) as r:
                content = r.read().decode("utf-8", errors="ignore")

            return self._parse_results(content, origin, destination, travel_date)
        except Exception as e:
            log.warning(f"QueroPassagemScraper error: {e}")
            return []

    def _format_city_name(self, city_name: str) -> str:
        """Format city name to URL-friendly format."""
        import unicodedata
        normalized = unicodedata.normalize('NFKD', city_name).encode('ASCII', 'ignore').decode('ASCII')
        return normalized.lower().replace(' ', '-')

    def _parse_results(self, html: str, origin: City, destination: City, travel_date) -> List[TripSegment]:
        """Parse QueroPassagem HTML results."""
        trips: List[TripSegment] = []
        base_date = travel_date.date() if isinstance(travel_date, datetime) else travel_date

        # Find trecho cards: <div class="trechos dlBuscaPassagemPadrao" dl-origem="..." dl-destino="..." dl-partida="...">
        card_pattern = re.compile(
            r'class="trechos dlBuscaPassagemPadrao"\s*'
            r'dl-origem="([^"]+)"\s*'
            r'dl-destino="([^"]+)"\s*'
            r'dl-partida="([^"]+)"',
            re.DOTALL
        )

        # Price pattern: <span class="preco">X,XX</span>
        price_pattern = re.compile(r'<span class="preco">([\d.]+),(\d{2})</span>')

        for match in card_pattern.finditer(html):
            orig, dest, partida = match.groups()
            # Only include trips matching the search
            if orig != origin.name or dest != destination.name:
                continue

            # Get card content (next ~500 chars after the match)
            card_start = match.end()
            card_content = html[card_start:card_start + 800]

            # Find price
            price_match = price_pattern.search(card_content)
            if not price_match:
                continue
            price_str = price_match.group(1) + "." + price_match.group(2)
            try:
                price = float(price_str)
            except ValueError:
                continue

            # Parse departure date from dl-partida (format: DD/MM/YYYY)
            try:
                day, month, year = partida.split('/')
                trip_date = datetime(int(year), int(month), int(day)).date()
            except ValueError:
                continue

            # Use noon as default departure time (no time info in list view)
            departure = datetime.combine(trip_date, datetime.strptime("06:00", "%H:%M").time())
            arrival = datetime.combine(trip_date, datetime.strptime("14:00", "%H:%M").time())

            trips.append(TripSegment(
                origin_city=origin,
                destination_city=destination,
                departure=departure,
                arrival=arrival,
                price_brl=price,
                bus_company="QueroPassagem",
                source=self.source_name,
            ))

        return trips
