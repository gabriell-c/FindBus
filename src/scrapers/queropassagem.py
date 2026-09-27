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

        # Find trip sections - look for price patterns and company names
        # Pattern: R$ X.XXX,XX followed by company name
        price_pattern = re.compile(r'R\$\s*([\d\.]+),(\d{2})')
        company_pattern = re.compile(r'(?:Viação|Company|Empresa)?\s*([A-ZÀ-Úa-zá-ú][^<"]{3,40})(?=["\s<])', re.MULTILINE)
        time_pattern = re.compile(r'\b([0-1]?[0-9]|2[0-3]):([0-5][0-9])\b')

        # Split by common trip separators
        # Look for patterns like: time, company, price in sequence
        lines = html.split('\n')

        i = 0
        while i < len(lines):
            line = lines[i]

            # Look for price in this line
            price_match = price_pattern.search(line)
            if not price_match:
                i += 1
                continue

            # Extract price
            price_str = price_match.group(1) + "." + price_match.group(2)
            try:
                price = float(price_str)
            except ValueError:
                i += 1
                continue

            # Look for times in surrounding lines
            context = '\n'.join(lines[max(0, i-5):i+10])
            times = time_pattern.findall(context)

            if len(times) >= 2:
                dep_hour, dep_min = int(times[0][0]), int(times[0][1])
                arrival_hour, arrival_min = int(times[-1][0]), int(times[-1][1])

                departure = datetime.combine(base_date, datetime.strptime(f"{dep_hour:02d}:{dep_min:02d}", "%H:%M").time())
                arrival = datetime.combine(base_date, datetime.strptime(f"{arrival_hour:02d}:{arrival_min:02d}", "%H:%M").time())

                # Extract company
                company_match = company_pattern.search(context)
                company = company_match.group(1).strip() if company_match else "QueroPassagem"

                trips.append(TripSegment(
                    origin_city=origin,
                    destination_city=destination,
                    departure=departure,
                    arrival=arrival,
                    price_brl=price,
                    bus_company=company,
                    source=self.source_name,
                ))

            i += 1

        return trips
