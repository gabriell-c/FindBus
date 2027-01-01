"""BlaBlaCar scraper - BFF direta 1ª (blablacar_bff) + Camoufox sync no DOM real
como fallback."""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from urllib.parse import quote

from camoufox.sync_api import Camoufox

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.scrapers.blablacar_bff import (
    bff_missing_keys,
    fetch_blablacar_bff,
    parse_blablacar_bff,
    shape_fingerprint,
)
from src.scrapers.utils.stealth import human_delay_ms
from src.scrapers.stealth.block_detector import detect_challenge
from src.scrapers.stealth.captcha import try_solve_challenge
from src.scrapers.stealth.identity import stealth_init_script
from src.scrapers.stealth.orchestrator import orchestrator, SearchSession
from src.scrapers.stealth.audit import record_bff_drift
from src.config import settings

log = logging.getLogger(__name__)

_TRIP_SELECTOR = 'article[data-testid="e2e-srp-card"]'
_BASE = "https://www.blablacar.com.br"

# ThreadPool global para rodar Camoufox sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=4)


def build_blablacar_url(origin: City, destination: City, travel_date: date) -> str:
    """URL real de busca de ônibus.

    https://www.blablacar.com.br/search?fn={origem}&tn={destino}&db=YYYY-MM-DD
      &seats=1&search_origin=BUS_HOME&transport_type=BUS
    """
    origin_name = quote(origin.name, safe=':/.!~*();,@&=+$?')
    dest_name = quote(destination.name, safe=':/.!~*();,@&=+$?')
    date_str = travel_date.strftime("%Y-%m-%d")
    return (
        f"{_BASE}/search?fn={origin_name}&tn={dest_name}&db={date_str}"
        f"&seats=1&search_origin=BUS_HOME&transport_type=BUS"
    )


def parse_blablacar_html(html: str) -> list[dict]:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    trips: list[dict] = []
    seen: set[tuple] = set()

    for article in soup.select(_TRIP_SELECTOR):
        # Extrair dados dos data-testid
        dep_time_el = article.select_one('[data-testid="e2e-itinerary-departure-time"]')
        if not dep_time_el:
            continue
        dep_time = dep_time_el.get_text(strip=True)

        arr_time_el = article.select_one('[data-testid="e2e-itinerary-arrival-time"]')
        if not arr_time_el:
            continue
        arr_time = arr_time_el.get_text(strip=True)

        price_el = article.select_one('[data-testid="e2e-tripcard-price-price-value"]')
        if not price_el:
            continue
        price_text = price_el.get_text(strip=True)
        price_match = re.search(r"R\$\s*([\d]+),(\d{2})", price_text)
        if not price_match:
            continue
        price = float(f"{price_match.group(1)}.{price_match.group(2)}")

        # Extrair empresa
        carrier_img = article.find("img", class_=re.compile("carrier"))
        company = carrier_img.get("alt", "BlaBlaCar") if carrier_img else "BlaBlaCar"

        key = (company, dep_time, arr_time, price)
        if key in seen:
            continue
        seen.add(key)

        trips.append({
            "departure": dep_time,
            "arrival": arr_time,
            "price": price,
            "company": company.strip(),
            "bus_type": None,
            "booking_url": None,
        })

    return trips


def build_blablacar_segments(
    raw_trips: list[dict], origin: City, destination: City, travel_date: date,
    booking_url: str | None = None,
) -> list[TripSegment]:
    """Converte os dicts do parser (HH:MM) em TripSegments datados.

    ``booking_url``: fallback de URL de compra (a URL de busca) quando o card
    não expõe a própria URL de reserva.
    """
    trips: list[TripSegment] = []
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
            source="blablacar",
            bus_type=item.get("bus_type"),
            booking_url=item.get("booking_url") or booking_url,
        ))
    return trips


class BlaBlaCarScraper(BaseScraper):
    """Scraper BlaBlaCar: Camoufox abre a busca de ônibus e lê os cards."""

    source_name: str = "blablacar"

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        return build_blablacar_url(origin, destination, travel_date)

    def _scrape_camoufox(
        self, session: SearchSession, origin: City, destination: City,
        travel_date: date, url: str,
    ) -> tuple:
        """Passada Camoufox na URL de busca pela saída do par.
        Retorna (trechos, sinais).

        O idiom ``fox.start()`` + ``fox.__exit__()`` é obrigatório: só o
        ``__exit__`` para o driver sync do Playwright. O padrão antigo
        (``with Camoufox(...) as browser:``) vazava o event loop na thread
        reutilizável do backend e quebrava toda Camoufox seguinte no processo
        com "Sync API inside the asyncio loop" (camoufox#82).
        """
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": True}
        launch_opts: dict = {"headless": not settings.stealth.headed}
        if session.proxy_url:
            launch_opts["proxy"] = {"server": session.proxy_url}
        fox = Camoufox(**launch_opts)
        fox.start()
        browser = fox.browser

        # Locale/timezone/viewport do contexto vêm da identidade (coerência com o
        # par da saída); sem identidade, o contexto padrão do Camoufox vale.
        context_kwargs: dict = {}
        if session.identity is not None:
            ident = session.identity
            context_kwargs = {
                "locale": ident.locale,
                "timezone_id": ident.timezone,
                "viewport": {"width": ident.viewport_width, "height": ident.viewport_height},
                "extra_http_headers": {"Accept-Language": ", ".join(ident.languages)},
            }
        context = browser.new_context(**context_kwargs)
        # Init-script de WebGL/device (mesmo do caminho patchright do
        # orquestrador): faz o browser reportar o hardware coerente com a
        # identidade, em vez do renderer real da máquina.
        if session.identity is not None:
            context.add_init_script(stealth_init_script(session.identity))
        page = context.new_page()

        try:
            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
                signals["http_error"] = resp is not None and resp.status >= 400
            except Exception as e:
                signals["timeout"] = True
                log.debug(f"BlaBlaCar: {url} não carregou ({type(e).__name__}: {e})")
            try:
                page.wait_for_selector(_TRIP_SELECTOR, timeout=40000)
            except Exception as e:
                log.warning(f"BlaBlaCar: cards não apareceram em {url}: {e}")
            page.wait_for_timeout(2000)
            html = page.content()
            signals["challenge"] = detect_challenge(html)

            # Challenge: tenta resolver (só se provider+chave configurados), senão rotaciona
            if signals["challenge"] and try_solve_challenge(page, self.source_name):
                page.wait_for_timeout(human_delay_ms())
                html = page.content()
                signals["challenge"] = detect_challenge(html)

            raw_trips = parse_blablacar_html(html)
            trips = build_blablacar_segments(raw_trips, origin, destination, travel_date, url)
            log.info(f"BlaBlaCar: {len(trips)} trechos extraídos via {session.exit_key}")
            if trips:
                signals["zero_results"] = False
            return trips, signals
        finally:
            page.close()
            context.close()
            fox.__exit__(None, None, None)

    def _search_sync(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Executado em thread separada — BFF direta 1ª, Camoufox sync + par
        (saída, identidade) via orquestrador como fallback."""
        url = self._build_search_url(origin, destination, travel_date)
        log.info(f"BlaBlaCar: acessando {url}")

        session = orchestrator.begin_search(self.source_name)
        try:
            # 1) Tentativa barata: BFF direta (SSR com cache embutida do
            #    /trip/search/v9, mesma saída do par)
            bff_data = fetch_blablacar_bff(origin, destination, travel_date,
                                           proxies=session.proxies)
            if bff_data:
                bff_trips = parse_blablacar_bff(
                    bff_data, origin, destination, travel_date, booking_url=url
                )
                if bff_trips:
                    log.info(f"BlaBlaCar: {len(bff_trips)} trechos via BFF direta")
                    session.report(path="bff")
                    return bff_trips
                # T1 (sentinela de drift): a BFF SSR respondeu mas o parser
                # zerou — grava o shape antes do fallback p/ browser.
                log.warning("BlaBlaCar: BFF trouxe dados mas nenhum segmento válido — bff_drift (T1)")
                record_bff_drift(
                    source=self.source_name,
                    exit_key=session.exit_key,
                    shape_hash=shape_fingerprint(bff_data),
                    missing_keys=bff_missing_keys(bff_data),
                )
            else:
                log.info("BlaBlaCar: BFF indisponível, usando browser")

            # 2) Passada principal + retry por IP direto (fluxo centralizado)
            return self._scrape_with_direct_retry(
                session, self._scrape_camoufox, origin, destination, travel_date, url
            )
        except Exception as e:
            log.error(f"BlaBlaCar: erro Camoufox: {e}")
            session.report(timeout=True, zero_results=True)
            return []

    async def _search(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)
