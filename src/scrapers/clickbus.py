"""ClickBus scraper - HTML scraping como primário, API v6 como fallback."""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import List, Optional

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings

log = logging.getLogger(__name__)

_API_TRIPS_PATTERN = "bff.clickbus.com/web/api/v6/trips"
_BOOKING_BASE = "https://www.clickbus.com.br"
_SEARCH_BASE = "https://www.clickbus.com.br/onibus"

# Seletores HTML do DOM real do ClickBus
_CARD_SELECTORS = [
    '[data-slot="connection-card"]',
    '[data-slot="itinerary-card"]',
    'div[class*="bg-neutral-white-100"]',
]
_TIME_SELECTOR = 'time[datetime]'
_PRICE_SELECTOR = 'span[class*="font-bold"][class*="text-xl"]'
_COMPANY_IMG_SELECTOR = 'img[src*="travel-company-logos"]'
_COMPANY_NAME_SELECTOR = 'span[class*="text-xs"][class*="font-normal"]'


def _slug_for_clickbus(city: City) -> Optional[str]:
    """Retorna o slug ClickBus da cidade ou None."""
    return getattr(city, "slug_clickbus", None)


def build_clickbus_url(origin: City, destination: City, travel_date: date) -> Optional[str]:
    """URL de busca ClickBus usando os slugs das cidades."""
    orig_slug = _slug_for_clickbus(origin)
    dest_slug = _slug_for_clickbus(destination)
    if not orig_slug or not dest_slug:
        return None
    date_str = travel_date.strftime("%Y-%m-%d")
    return f"https://www.clickbus.com.br/onibus/{orig_slug}/{dest_slug}?departureDate={date_str}"


# ── Parser de API (mantido para fallback) ──────────────────────────────────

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

        results.append({
            "departure": dep_hhmm,
            "arrival": arr_hhmm,
            "price": float(trip_price),
            "company": company.strip() if company else "ClickBus",
            "bus_type": bus_type,
            "trip_type": trip_type,
            "booking_url": _BOOKING_BASE,
        })

    return results


# ── Parser de HTML (caminho primário) ──────────────────────────────────────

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
        price_el = card.select_one(_PRICE_SELECTOR)
        if not price_el:
            continue
        price_text = price_el.get_text(strip=True)
        price_match = re.search(r"([\d]+),(\d{2})", price_text)
        if not price_match:
            continue
        price_brl = float(f"{price_match.group(1)}.{price_match.group(2)}")

        # Empresa
        company = "ClickBus"
        company_img = card.select_one(_COMPANY_IMG_SELECTOR)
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
            company_el = card.select_one(_COMPANY_NAME_SELECTOR)
            if company_el:
                company = company_el.get_text(strip=True) or "ClickBus"

        # Busca URL de booking no card (link do botão "Selecionar passagem")
        booking_url = None
        # Procura <a> com href contendo /onibus/
        link_el = card.select_one('a[href*="/onibus/"]')
        if not link_el:
            # fallback: div clickable-item dentro de <a>
            clickable = card.select_one('[data-slot="clickable-item"]')
            if clickable:
                parent_a = clickable.find_parent('a')
                if parent_a and parent_a.get('href'):
                    link_el = parent_a
        if link_el:
            href = link_el.get("href") or link_el.get("data-href")
            if href and href.startswith("/"):
                from urllib.parse import urljoin
                booking_url = urljoin(_BOOKING_BASE, href)

        try:
            dep = datetime.fromisoformat(dep_dt_str)
            arr = datetime.fromisoformat(arr_dt_str)
            # Horários já vêm em BRT (UTC-3) no HTML da API
            dep = dep.replace(tzinfo=None)
            arr = arr.replace(tzinfo=None)
            if arr <= dep:
                arr += timedelta(days=1)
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
            "booking_url": booking_url,
        })

    return trips


# ── Scraper ────────────────────────────────────────────────────────────────

class ClickBusScraper(BaseScraper):
    """Scraper ClickBus: HTML scraping como primário, API como fallback."""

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

    async def _fetch_html(self, url: str) -> str:
        """Navega e retorna o HTML da página de resultados."""
        from camoufox.async_api import AsyncCamoufox

        fox = await AsyncCamoufox(headless=True).start()
        try:
            page = await fox.new_page()

            # Homepage primeiro para session/cookies
            await page.goto(_BOOKING_BASE, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(2000)

            # Página de resultados
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            # Aguarda o React renderizar os cards
            try:
                await page.wait_for_selector('[data-slot="connection-card"]', timeout=20000)
            except Exception:
                log.warning(f"ClickBus: cards não apareceram em {url}")
            await page.wait_for_timeout(2000)

            return await page.content()
        finally:
            await fox.close()

    async def _fetch_api_data(self, url: str) -> Optional[dict]:
        """Navega via Camoufox e captura a resposta da API de trips (fallback)."""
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

            await page.goto(_BOOKING_BASE, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(2000)
            await page.goto(url, wait_until="networkidle", timeout=60000)
            await page.wait_for_timeout(3000)

            return api_data
        finally:
            await fox.close()

    async def _search(self, origin: City, destination: City, travel_date: date) -> List[TripSegment]:
        url = self._build_search_url(origin, destination, travel_date)
        log.info(f"ClickBus: buscando {origin.name} -> {destination.name} em {travel_date}")

        # ── Caminho primário: HTML scraping ──────────────────────────────
        log.info("ClickBus: tentando HTML scraping...")
        try:
            html = await self._fetch_html(url)
            raw_trips = parse_clickbus_html(html)
            log.info(f"ClickBus: {len(raw_trips)} trechos via HTML")

            if raw_trips:
                trips = self._raw_to_segments(raw_trips, origin, destination, travel_date, url)
                if trips:
                    return trips
                log.warning("ClickBus: HTML trouxe dados brutos mas nenhum segmento válido")
            else:
                log.info("ClickBus: HTML não retornou trechos, tentando API...")
        except Exception as e:
            log.warning(f"ClickBus: HTML falhou ({e}), tentando API...")

        # ── Fallback: API interception ───────────────────────────────────
        log.info("ClickBus: tentando API fallback...")
        try:
            api_data = await self._fetch_api_data(url)
            if api_data:
                raw_trips = parse_clickbus_api(api_data)
                log.info(f"ClickBus: {len(raw_trips)} trechos via API")
                trips = self._raw_to_segments(raw_trips, origin, destination, travel_date, url)
                if trips:
                    return trips
        except Exception as e:
            log.error(f"ClickBus: API fallback também falhou: {e}")

        log.info("ClickBus: nenhuma fonte retornou trechos")
        return []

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

            trips.append(TripSegment(
                origin_city=origin,
                destination_city=destination,
                departure=departure,
                arrival=arrival,
                price_brl=round(float(item["price"]), 2),
                bus_company=item["company"],
                source="clickbus",
                booking_url=item.get("booking_url") or url,
            ))
        return trips
