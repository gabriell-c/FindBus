import logging
from datetime import datetime
from typing import List

import requests
from bs4 import BeautifulSoup

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)

class BuserScraper(BaseScraper):
    """Scraper MVP para o site Buser (versão simplificada)."""
    source_name: str = "buser"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    def _search(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        url = self._build_search_url(origin, destination, travel_date)
        html = self._fetch_page(url)
        return self._parse_results(html, origin, destination, travel_date)

    def _build_search_url(self, origin: City, destination: City, travel_date: datetime) -> str:
        # TODO: Implementar lógica real de construção da URL
        return f"https://www.buser.com.br/busca?from={origin.slug_buser}&to={destination.slug_buser}&date={travel_date.strftime('%Y-%m-%d')}"

    def _fetch_page(self, url: str) -> str:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; FindBus/0.1)"}
        response = requests.get(url, headers=headers, timeout=settings.scraping.timeout_seconds)
        if response.status_code == 429:
            raise RuntimeError("Bloqueio anti‑bot Detectado (HTTP 429)")
        response.raise_for_status()
        return response.text

    def _parse_results(self, html: str, origin: City, destination: City, travel_date) -> List[TripSegment]:
        """Parse HTML and return list of TripSegment.
        travel_date can be a datetime or date; only the date part is used.
        """
        import re
        from datetime import date as _date, datetime as _datetime, time as _time
        soup = BeautifulSoup(html, "html.parser")
        trips: List[TripSegment] = []

        base_date = travel_date.date() if isinstance(travel_date, _datetime) else travel_date

        # Tenta selecionar tanto pelo padrão legado quanto pelo padrão atualizado (grupo-novo-card)
        cards = soup.select(".grupo-novo-card, div.item")
        for item in cards:
            try:
                txt = item.get_text(" ", strip=True)

                # Extrair horários no formato HH:MM
                times = re.findall(r"\b([0-1]?[0-9]|2[0-3]):([0-5][0-9])\b", txt)
                if not times or len(times) < 1:
                    continue

                dep_hour, dep_min = int(times[0][0]), int(times[0][1])
                departure = _datetime.combine(base_date, _time(dep_hour, dep_min))

                if len(times) >= 2:
                    arr_hour, arr_min = int(times[1][0]), int(times[1][1])
                    arrival = _datetime.combine(base_date, _time(arr_hour, arr_min))
                else:
                    arrival = departure

                # Extrair preço R$ XX,YY
                price_match = re.search(r"R\$\s*([\d\.,]+)", txt)
                if price_match:
                    price_str = price_match.group(1).replace(".", "").replace(",", ".")
                    price = float(price_str)
                else:
                    price = 0.0

                # Bus company/service provider name
                company = "Buser"
                company_el = item.select_one(".empresa, .company, [class*='company'], [class*='empresa']")
                if company_el:
                    company = company_el.get_text(strip=True)

                # Bus type (e.g. Leito, Semi-Leito, Executivo)
                bus_type = None
                bus_type_el = item.select_one(".tipo-onibus, .bus-type, [class*='tipo'], [class*='categoria']")
                if bus_type_el:
                    bus_type = bus_type_el.get_text(strip=True)

                # Booking URL
                booking_url = None
                link_el = item.select_one("a[href*='buser.com.br'], a[href*='/comprar'], a[href*='/reserva']")
                if link_el and link_el.has_attr("href"):
                    booking_url = link_el["href"]
                    if not booking_url.startswith("http"):
                        booking_url = f"https://www.buser.com.br{booking_url}"

                # Stops / Connections
                stops = []
                stops_el = item.select(".parada, .stop, [class*='parada'], [class*='conexao']")
                for s in stops_el:
                    txt = s.get_text(strip=True)
                    if txt:
                        stops.append(txt)

                trips.append(
                    TripSegment(
                        origin_city=origin,
                        destination_city=destination,
                        departure=departure,
                        arrival=arrival,
                        price_brl=price,
                        bus_company=company,
                        source=self.source_name,
                        bus_type=bus_type,
                        booking_url=booking_url,
                        stops=stops,
                    )
                )
            except Exception as exc:
                log.warning("Falha ao parsear item no BuserScraper: %s", exc)
                continue

        return trips

    def _search(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        try:
            url = self._build_search_url(origin, destination, travel_date)
            html = self._fetch_page(url)
            return self._parse_results(html, origin, destination, travel_date)
        except Exception as e:
            log.warning(f"BuserScraper error: {e}")
            return []
