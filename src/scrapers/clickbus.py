"""ClickBus scraper - HTML scraping usando Playwright sync em thread."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import List, Optional

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)

_API_TRIPS_PATTERN = "bff.clickbus.com/web/api/v6/trips"
_BOOKING_BASE = "https://www.clickbus.com.br"
_SEARCH_BASE = "https://www.clickbus.com.br/onibus"

# ThreadPool global para rodar Playwright sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=2)


def slugify(text: str) -> str:
    """Converte texto em slug (remover acentos, lowercase, replace espaços)."""
    normalized = unicodedata.normalize('NFD', text)
    ascii_name = ''.join(c for c in normalized if unicodedata.category(c) != 'Mn')
    return ascii_name.lower().strip().replace(' ', '-').replace('/', '-').replace("'", '')


def slug_for_clickbus(city: City) -> Optional[str]:
    """Retorna o slug ClickBus da cidade ou None."""
    return getattr(city, "slug_clickbus", None)


def build_clickbus_url(origin: City, destination: City, travel_date: date) -> Optional[str]:
    """URL de busca ClickBus usando os slugs das cidades."""
    orig_slug = slug_for_clickbus(origin)
    dest_slug = slug_for_clickbus(destination)
    if not orig_slug or not dest_slug:
        return None
    date_str = travel_date.strftime("%Y-%m-%d")
    return f"https://www.clickbus.com.br/onibus/{orig_slug}/{dest_slug}?departureDate={date_str}"


# ── Parser de API (fallback) ───────────────────────────────────────

def parse_clickbus_api(data: dict) -> List[dict]:
    """Extrai trechos da resposta da API v6 do ClickBus.

    Para trips `one_stop` (com escala), combina as partes em um único trecho
    usando a saída da primeira parte e a chegada da última parte.
    Os horários vêm em UTC e precisam ser convertidos para BRT (UTC-3).
    """
    trips_json: List[dict] = data.get("trips", [])
    results: List[dict] = []
    seen: set[tuple] = set()

    for trip in trips_json:
        trip_price = trip.get("price")
        if trip_price is None or trip_price <= 0:
            continue
        trip_type = trip.get("type", "direct")
        parts = trip.get("parts", [])
        if not parts:
            continue

        # Pegamos dados da primeira parte (empresa e tipo de classe)
        first = parts[0]
        company = (first.get("travelCompany") or {}).get("name", "ClickBus")
        bus_type = (first.get("serviceClass") or {}).get("name")

        # Combina todas as partes em um único trecho
        dep_time = (first.get("departure") or {}).get("time", "")
        arr_time = (parts[-1].get("arrival") or {}).get("time", "")
        if not dep_time or not arr_time:
            continue

        dep_hhmm = dep_time[:5]
        arr_hhmm = arr_time[:5]

        key = (company, dep_hhmm, arr_hhmm, trip_price, bus_type, trip_type)
        if key in seen:
            continue
        seen.add(key)

        # UTC → BRT conversion (simplificado: ajustar hora)
        # ClickBus retorna horários em UTC-3 no HTML da API
        results.append({
            "departure": dep_hhmm,
            "arrival": arr_hhmm,
            "price": float(trip_price),
            "company": company.strip() if company else "ClickBus",
            "bus_type": bus_type,
            "trip_type": trip_type,
        })

    return results


# ── Parser de HTML (caminho primário) ───────────────────────────────

def parse_clickbus_html(html: str) -> List[dict]:
    """Extrai trechos do HTML de resultados do ClickBus (React SPA)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    trips: List[dict] = []
    seen: set[tuple] = set()

    # O ClickBus renderiza cards de viagem no HTML inicial.
    # Procura os containers de conexão/itinerário.
    cards = soup.select('[data-slot="connection-card"]')
    if not cards:
        # fallback: procura por divs com clase de itinerário
        cards = soup.select('[data-slot="itinerary-card"]')
    if not cards:
        # fallback: divs com bg-neutral-white-100
        cards = soup.select('div[class*="bg-neutral-white-100"]')

    for card in cards:
        # Horário de partida
        dep_time_el = card.select_one('time[datetime]')
        if not dep_time_el:
            continue
        dep_dt_str = dep_time_el.get("datetime", "")
        if not dep_dt_str:
            continue

        # Horário de chegada
        arr_time_el = card.select_one('[data-slot="arrival-time"] time[datetime], time[datetime]')
        # Se não encontrou time separado, tenta o próximo time dentro do card
        if not arr_time_el or arr_time_el == dep_time_el:
            all_times = card.select('time[datetime]')
            if len(all_times) >= 2:
                arr_time_el = all_times[1]
            else:
                continue

        arr_dt_str = arr_time_el.get("datetime", "")
        if not arr_dt_str:
            continue

        # Preço
        price_el = card.select_one('span[class*="font-bold"][class*="text-xl"]')
        if not price_el:
            continue
        price_text = price_el.get_text(strip=True)
        price_match = re.search(r"([\d]+),(\d{2})", price_text)
        if not price_match:
            continue
        price_brl = float(f"{price_match.group(1)}.{price_match.group(2)}")

        # Empresa
        company = "ClickBus"
        company_img = card.select_one('img[src*="travel-company-logos"]')
        if company_img:
            alt = company_img.get("alt", "").strip()
            if alt:
                company = alt
            else:
                # tenta o título do SVG embeddado
                company = company_img.get("src", "").split("/")[-1].replace(".svg", "").strip()
                if company:
                    company = company.replace("-", " ").title()
        else:
            # fallback: span de nome da empresa
            company_el = card.select_one('span[class*="text-xs"][class*="font-normal"]')
            if company_el:
                company = company_el.get_text(strip=True) or "ClickBus"

        try:
            dep = datetime.fromisoformat(dep_dt_str)
            arr = datetime.fromisoformat(arr_dt_str)
            if arr <= dep:
                arr += timedelta(days=1)
            dep = dep.replace(tzinfo=None)
            arr = arr.replace(tzinfo=None)
        except (ValueError, TypeError):
            continue

        key = (company, dep.strftime("%H:%M"), arr.strftime("%H:%M"), price_brl)
        if key in seen:
            continue
        seen.add(key)

        trips.append({
            "departure": dep.strftime("%H:%M"),
            "arrival": arr.strftime("%H:%M"),
            "price": price_brl,
            "company": company,
        })

    return trips


# ── Scraper ───────────────────────────────────────────────────────────────

class ClickBusScraper(BaseScraper):
    """Scraper ClickBus: HTML scraping usando Playwright sync em thread."""

    source_name: str = "clickbus"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    def _search_sync(self, origin: City, destination: City, travel_date: datetime) -> List[TripSegment]:
        """Executado em thread separada — API síncrona do Playwright."""
        from playwright.sync_api import sync_playwright

        try:
            url = build_clickbus_url(origin, destination, travel_date.date())
            if not url:
                log.warning(f"ClickBus: slug não encontrado para {origin.name} -> {destination.name}")
                return []

            log.info(f"ClickBus: buscando {origin.name} -> {destination.name}")

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(viewport={'width': 1280, 'height': 800})
                page = context.new_page()

                subsets = ['null', 'de-de', 'es-es', 'en-gb']
                from urllib.parse import quote_plus
                result_url = url + "&subset=" + quote_plus(subsets[0])
                page.goto(result_url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(3000)

                html = page.content()
                browser.close()

                # Parse HTML
                raw_trips = parse_clickbus_html(html)
                log.info(f"ClickBus: {len(raw_trips)} trechos via HTML")

                if raw_trips:
                    trips = self._raw_to_segments(raw_trips, origin, destination, travel_date.date(), url)
                    if trips:
                        return trips
                    log.warning("ClickBus: HTML trouxe dados brutos mas nenhum segmento válido")
                else:
                    log.info("ClickBus: HTML não retornou trechos, tentando API...")

                # API fallback
                try:
                    api_data = self._fetch_api_sync_inner(url)
                    if api_data:
                        raw_trips_api = parse_clickbus_api(api_data)
                        log.info(f"ClickBus: {len(raw_trips_api)} trechos via API")
                        trips_api = self._raw_to_segments(raw_trips_api, origin, destination, travel_date.date(), url)
                        if trips_api:
                            return trips_api
                except Exception as e:
                    log.warning(f"ClickBus: API fallback falhou ({e})")

            log.info("ClickBus: nenhuma fonte retornou trechos")
            return []
        except Exception as e:
            log.error(f"ClickBus: erro total {e}")
            return []

    async def _fetch_html(self, url: str) -> str:
        """Navega e retorna o HTML da página de resultados (decorator para thread)."""
        try:
            html = await asyncio.to_thread(self._fetch_html_sync_inner, url)
            return html or ""
        except Exception as e:
            log.warning(f"ClickBus: _fetch_html falhou ({e})")
            return ""

    def _fetch_html_sync_inner(self, url: str) -> str:
        """Executado em thread sync — roda Playwright sync."""
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={'width': 1280, 'height': 800})
            page = context.new_page()

            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)

            html = page.content()
            browser.close()
            return html

    async def _fetch_api_data(self, url: str) -> Optional[dict]:
        """Navega via Playwright e captura a resposta da API de trips (fallback)."""
        try:
            api_data = await asyncio.to_thread(self._fetch_api_sync_inner, url)
            return api_data
        except Exception as e:
            log.warning(f"ClickBus: _fetch_api_data falhou ({e})")
            return None

    def _fetch_api_sync_inner(self, url: str) -> Optional[dict]:
        """Executado em thread sync — intercepta API via Playwright."""
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={'width': 1280, 'height': 800})
            page = context.new_page()

            api_data = None

            def on_response(resp):
                nonlocal api_data
                try:
                    resp_url = resp.url
                    if _API_TRIPS_PATTERN in resp_url and resp.status == 200:
                        body = resp.text()
                        try:
                            parsed = json.loads(body)
                            if isinstance(parsed, dict) and parsed.get("trips"):
                                api_data = parsed
                        except json.JSONDecodeError:
                            pass
                except Exception:
                    pass

            page.on("response", on_response)

            page.goto(_BOOKING_BASE, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2000)
            page.goto(url, wait_until="networkidle", timeout=60000)
            page.wait_for_timeout(3000)

            browser.close()
            return api_data  # type: ignore[return-value]

    async def _search(self, origin: City, destination: City, travel_date: date) -> List[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)

    @staticmethod
    def _raw_to_segments(
        raw_trips: List[dict],
        origin: City,
        destination: City,
        travel_date: date,
        url: str,
    ) -> List[TripSegment]:
        """Converte dict brutos (HTML ou API) em TripSegments."""
        trips: List[TripSegment] = []
        for item in raw_trips:
            dep_h, dep_m = map(int, item["departure"].split(":"))
            arr_h, arr_m = map(int, item["arrival"].split(":"))
            departure = datetime(travel_date.year, travel_date.month, travel_date.day, dep_h, dep_m)
            arrival = datetime(travel_date.year, travel_date.month, travel_date.day, arr_h, arr_m)
            if arrival <= departure:
                arrival += timedelta(days=1)

            # Extrair host do booking_url
            booking_url = None
            if item.get("booking_url"):
                booking_url = item["booking_url"]
            elif url:
                booking_url = url

            trips.append(TripSegment(
                origin_city=origin,
                destination_city=destination,
                departure=departure,
                arrival=arrival,
                price_brl=round(float(item["price"]), 2),
                bus_company=item["company"] or "ClickBus",
                source="clickbus",
                booking_url=booking_url,
            ))
        return trips