"""ClickBus scraper - browser stealth (patchright) com perfil persistente."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from urllib.parse import quote_plus

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.scrapers.utils.fingerprint import shape_fingerprint as _fp_core
from src.scrapers.utils.stealth import (
    fetch_clickbus_bff,
    human_delay_ms,
    simulate_human_activity,
    warm_up_home,
    type_like_human,
    click_like_human,
    pick_autocomplete_option,
)
from src.scrapers.stealth.orchestrator import orchestrator, SearchSession
from src.scrapers.stealth.block_detector import detect_challenge
from src.scrapers.stealth.captcha import try_solve_challenge
from src.scrapers.stealth.audit import record_bff_drift

log = logging.getLogger(__name__)

_API_TRIPS_PATTERN = "bff.clickbus.com/web/api/v6/trips"
_CLICKBUS_HOME = "https://www.clickbus.com.br/onibus"

# ThreadPool global para rodar browser sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=4)


def slugify(text: str) -> str:
    """Converte texto em slug (remover acentos, lowercase, replace espaços)."""
    normalized = unicodedata.normalize('NFD', text)
    ascii_name = ''.join(c for c in normalized if unicodedata.category(c) != 'Mn')
    return ascii_name.lower().strip().replace(' ', '-').replace('/', '-').replace("'", '')


def slug_for_clickbus(city: City) -> str | None:
    """Retorna o slug ClickBus da cidade ou None."""
    return getattr(city, "slug_clickbus", None)


def build_clickbus_url(origin: City, destination: City, travel_date: date) -> str | None:
    """URL de busca ClickBus usando os slugs das cidades."""
    orig_slug = slug_for_clickbus(origin)
    dest_slug = slug_for_clickbus(destination)
    if not orig_slug or not dest_slug:
        return None
    date_str = travel_date.strftime("%Y-%m-%d")
    return f"https://www.clickbus.com.br/onibus/{orig_slug}/{dest_slug}?departureDate={date_str}"


# ── Parser de API (fallback) ───────────────────────────────────────

def _part_destination_name(part: dict) -> str | None:
    """Nome do lugar onde o part termina (parada intermediária em one-stop).

    A BFF v6 traz ``parts[].destination`` (ninho ``station``/``city`` com
    ``name``). Sem o dado no payload, devolve None — nunca inventa.
    """
    destination = part.get("destination")
    if not isinstance(destination, dict):
        return None
    for key in ("station", "city"):
        node = destination.get(key)
        if isinstance(node, dict):
            name = str(node.get("name") or node.get("label") or "").strip()
            if name:
                return name
    name = str(destination.get("name") or destination.get("label") or "").strip()
    return name or None


def parse_clickbus_api(data: dict) -> list[dict]:
    """Extrai trechos da resposta da API v6 do ClickBus.

    T3 (aditivo): em trip com mais de 1 part (one-stop), a chegada de cada
    part intermediária vira ``stops`` (paradas de baldeação).
    """
    trips_json: list[dict] = data.get("trips", [])
    results: list[dict] = []
    seen: set[tuple] = set()

    for trip in trips_json:
        trip_price = trip.get("price")
        if trip_price is None or trip_price <= 0:
            continue
        trip_type = trip.get("type", "direct")
        parts = trip.get("parts", [])
        if not parts:
            continue

        first = parts[0]
        company = (first.get("travelCompany") or {}).get("name", "ClickBus")
        bus_type = (first.get("serviceClass") or {}).get("name")

        dep_time = (first.get("departure") or {}).get("time", "")
        arr_time = (parts[-1].get("arrival") or {}).get("time", "")
        if not dep_time or not arr_time:
            continue

        dep_hhmm = dep_time[:5]
        arr_hhmm = arr_time[:5]

        # T3: paradas intermediárias (chegada de cada part, exceto a última,
        # que é o destino final da viagem)
        stops = [
            name for name in (_part_destination_name(p) for p in parts[:-1]) if name
        ]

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
            "stops": stops,
        })

    return results


# ── Parser de HTML (caminho primário) ───────────────────────────────

def parse_clickbus_html(html: str) -> list[dict]:
    """Extrai trechos do HTML de resultados do ClickBus (React SPA)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    trips: list[dict] = []
    seen: set[tuple] = set()

    cards = soup.select('[data-slot="connection-card"]')
    if not cards:
        cards = soup.select('[data-slot="itinerary-card"]')
    if not cards:
        cards = soup.select('div[class*="bg-neutral-white-100"]')

    for card in cards:
        dep_time_el = card.select_one('time[datetime]')
        if not dep_time_el:
            continue
        dep_dt_str = dep_time_el.get("datetime", "")
        if not dep_dt_str:
            continue

        arr_time_el = card.select_one('[data-slot="arrival-time"] time[datetime], time[datetime]')
        if not arr_time_el or arr_time_el == dep_time_el:
            all_times = card.select('time[datetime]')
            if len(all_times) >= 2:
                arr_time_el = all_times[1]
            else:
                continue

        arr_dt_str = arr_time_el.get("datetime", "")
        if not arr_dt_str:
            continue

        price_el = card.select_one('span[class*="font-bold"][class*="text-xl"]')
        if not price_el:
            continue
        price_text = price_el.get_text(strip=True)
        price_match = re.search(r"([\d]+),(\d{2})", price_text)
        if not price_match:
            continue
        price_brl = float(f"{price_match.group(1)}.{price_match.group(2)}")

        company = "ClickBus"
        company_img = card.select_one('img[src*="travel-company-logos"]')
        if company_img:
            alt = company_img.get("alt", "").strip()
            if alt:
                company = alt
            else:
                company = company_img.get("src", "").split("/")[-1].replace(".svg", "").strip()
                if company:
                    company = company.replace("-", " ").title()
        else:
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
    """Scraper ClickBus: BFF direta (curl_cffi) + browser stealth com perfil persistente."""

    source_name: str = "clickbus"

    def _search_sync(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Executado em thread separada — par (saída IP, identidade) via orquestrador."""
        try:
            url = build_clickbus_url(origin, destination, travel_date)
            if not url:
                log.warning(f"ClickBus: slug não encontrado para {origin.name} -> {destination.name}")
                return []

            log.info(f"ClickBus: buscando {origin.name} -> {destination.name}")
            session = orchestrator.begin_search(self.source_name)

            # 1) Tentativa barata: BFF direta via curl_cffi (mesma saída do par)
            from_slug = slug_for_clickbus(origin)
            to_slug = slug_for_clickbus(destination)
            if from_slug and to_slug:
                api_data = fetch_clickbus_bff(
                    from_slug, to_slug, travel_date,
                    proxies=session.proxies,
                    identity_seed=session.identity.seed if session.identity else None,
                )
                if api_data:
                    raw_trips_api = parse_clickbus_api(api_data)
                    log.info(f"ClickBus: {len(raw_trips_api)} trechos via BFF direta")
                    trips_api = self._raw_to_segments(raw_trips_api, origin, destination, travel_date, url)
                    if trips_api:
                        session.report(path="bff")
                        return trips_api
                    # T1 (sentinela de drift): a BFF respondeu mas o parser
                    # zerou — grava o shape p/ o doctor/detector (atribuição
                    # do zero_results à fonte, não ao IP) antes do fallback.
                    log.warning("ClickBus: BFF direta trouxe dados mas nenhum segmento válido — bff_drift (T1)")
                    record_bff_drift(
                        source=self.source_name,
                        exit_key=session.exit_key,
                        shape_hash=shape_fingerprint(api_data),
                        missing_keys=bff_missing_keys(api_data),
                    )
                else:
                    log.info("ClickBus: BFF direta indisponível (204/fingerprint), usando browser")

            # 2) Browser da identidade + retry por IP direto (fluxo centralizado)
            trips = self._scrape_with_direct_retry(
                session, self._scrape_browser, url, origin, destination, travel_date
            )
            if not trips:
                log.info("ClickBus: nenhuma fonte retornou trechos")
            return trips
        except Exception as e:
            log.error(f"ClickBus: erro total {e}")
            return []

    def _try_form_search(
        self, page, origin: City, destination: City, travel_date: date
    ) -> bool:
        """Preenche o formulário da home como um humano e chega à página de
        resultados. Retorna True se o navegador chegou em resultados; False se
        qualquer passo falhar (o caller usa o deep-link de fallback).

        Seletores descobertos do formulário ClickBus:
        - origem:  input#origin  (autocomplete lista #origin-suggestions)
        - destino: input#destination (autocomplete)
        - data:    input#departure-date (aceita DD/MM/AAAA)
        - buscar:  button#search-box-button
        """
        log = logging.getLogger(__name__)
        t0 = time.time()

        def _done() -> bool:
            """Navegou pra página de resultados (URL de busca)?"""
            return "/onibus/" in page.url and page.url.count("/") > 2 and "departureDate" in page.url

        try:
            # origem
            page.click("#origin", timeout=10000)
            type_like_human(page, "#origin", origin.name)
            page.wait_for_timeout(4000)
            pick_autocomplete_option(page, "#origin-suggestions [role='option']", origin.name)

            # destino
            page.click("#destination", timeout=10000)
            type_like_human(page, "#destination", destination.name)
            page.wait_for_timeout(4000)
            pick_autocomplete_option(page, "#destination-suggestions [role='option']", destination.name)

            # data (DD/MM/AAAA — formato exibido pelo input)
            date_str = travel_date.strftime("%d/%m/%Y")
            page.click("#departure-date", timeout=10000)
            type_like_human(page, "#departure-date", date_str)
            page.wait_for_timeout(1500)

            # buscar
            click_like_human(page, "#search-box-button")

            # espera a navegação pros resultados (teto ~20s)
            while time.time() - t0 < 20:
                if _done():
                    log.info(f"ClickBus: formulário levou o browser a {page.url}")
                    return True
                page.wait_for_timeout(1500)
            log.warning(f"ClickBus: formulário não chegou a resultados em 20s ({page.url})")
            return False
        except Exception as e:
            log.warning(f"ClickBus: formulário falhou ({type(e).__name__}: {e}) — usando deep-link")
            return False

    def _scrape_browser(
        self, session: SearchSession, url: str, origin: City, destination: City, travel_date: date
    ) -> tuple:
        """Passada de browser: HTML + BFF interceptada. Retorna (trechos, sinais)."""
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": True}
        trips: list[TripSegment] = []
        with session.browser() as context:
            page = context.new_page()
            bff_data: dict = {}

            def on_response(resp):
                nonlocal bff_data
                try:
                    if _API_TRIPS_PATTERN in resp.url and resp.status == 200:
                        parsed = json.loads(resp.text())
                        if isinstance(parsed, dict) and parsed.get("trips"):
                            bff_data = parsed
                except Exception as e:
                    # resposta não-JSON/ilegível: ignora a captura, o HTML segue
                    log.debug(f"ClickBus: resposta da BFF interceptada ignorada "
                              f"({type(e).__name__}) em {resp.url[:120]}")

            page.on("response", on_response)

            # Comportamento humano: chega pela home antes do deep-link e interage
            warm_up_home(page, _CLICKBUS_HOME)

            # 1) Tenta como humano: preenche o formulário da home (digitação real)
            form_ok = self._try_form_search(page, origin, destination, travel_date)

            # 2) Deep-link de resultados (fallback: caminho comprovado que entrega trechos)
            if not form_ok:
                log.info("ClickBus: formulário não chegou a resultados — deep-link de fallback")
                result_url = url + "&subset=" + quote_plus("null")
                try:
                    resp = page.goto(result_url, wait_until="domcontentloaded", timeout=60000)
                    signals["http_error"] = resp is not None and resp.status >= 400
                except Exception as e:
                    signals["timeout"] = True
                    log.debug(f"ClickBus: deep-link de fallback não carregou ({type(e).__name__}: {e})")

            page.wait_for_timeout(human_delay_ms())
            simulate_human_activity(page)
            html = page.content()
            signals["challenge"] = detect_challenge(html)

            # Challenge: tenta resolver (só se provider+chave configurados), senão rotaciona
            if signals["challenge"] and try_solve_challenge(page, self.source_name):
                page.wait_for_timeout(human_delay_ms())
                html = page.content()
                signals["challenge"] = detect_challenge(html)

            raw_trips = parse_clickbus_html(html)
            log.info(f"ClickBus: {len(raw_trips)} trechos via HTML (via {session.exit_key})")

            if raw_trips:
                trips = self._raw_to_segments(raw_trips, origin, destination, travel_date, url)

            if not trips and bff_data:
                raw_trips_api = parse_clickbus_api(bff_data)
                log.info(f"ClickBus: {len(raw_trips_api)} trechos via API interceptada")
                trips = self._raw_to_segments(raw_trips_api, origin, destination, travel_date, url)

        if trips:
            signals["zero_results"] = False
        return trips, signals

    async def _search(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)

    @staticmethod
    def _raw_to_segments(
        raw_trips: list[dict],
        origin: City,
        destination: City,
        travel_date: date,
        url: str,
    ) -> list[TripSegment]:
        """Converte dict brutos (HTML ou API) em TripSegments."""
        trips: list[TripSegment] = []
        for item in raw_trips:
            dep_h, dep_m = map(int, item["departure"].split(":"))
            arr_h, arr_m = map(int, item["arrival"].split(":"))
            departure = datetime(travel_date.year, travel_date.month, travel_date.day, dep_h, dep_m)
            arrival = datetime(travel_date.year, travel_date.month, travel_date.day, arr_h, arr_m)
            if arrival <= departure:
                arrival += timedelta(days=1)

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
                stops=item.get("stops") or [],
            ))
        return trips


# ── Sentinel de drift BFF (T1) ────────────────────────────────────────────

def _first_trip_sample(data: dict) -> dict | None:
    """1 amostra de trip da BFF v6 (``trips[0]`` com os ``parts[]``)."""
    for trip in (data or {}).get("trips") or []:
        if isinstance(trip, dict):
            return trip
    return None


def shape_fingerprint(payload: dict) -> str:
    """Hash estável do shape da BFF v6 do ClickBus (sentinela T1).

    Mesmo payload -> mesmo hash; chave de topo nova/ausente -> hash muda.
    """
    return _fp_core(payload, _first_trip_sample(payload))


# T1: chaves de topo que a BFF v6 deve trazer. A BFF respondeu mas o parser
# zerou e alguma delas está ausente => entra em missing_keys do bff_drift
# (o shape_hash captura a mudança interna das viagens).
_EXPECTED_TOP_KEYS: tuple[str, ...] = ("trips",)


def bff_missing_keys(payload: dict) -> list[str]:
    """T1: chaves de topo esperadas ausentes no payload da BFF v6."""
    if not isinstance(payload, dict):
        return list(_EXPECTED_TOP_KEYS)
    return [k for k in _EXPECTED_TOP_KEYS if k not in payload]
