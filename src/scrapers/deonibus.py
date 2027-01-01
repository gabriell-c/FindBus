"""DeOnibus scraper - BFF direta 1ª (deonibus_bff) + Camoufox sync no DOM real
como fallback."""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from camoufox.sync_api import Camoufox

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.scrapers.deonibus_bff import (
    bff_missing_keys,
    fetch_deonibus_bff,
    parse_deonibus_bff,
    shape_fingerprint,
)
from src.scrapers.utils.slugify import slugify_city
from src.scrapers.utils.stealth import human_delay_ms
from src.scrapers.stealth.block_detector import detect_challenge
from src.scrapers.stealth.captcha import try_solve_challenge
from src.scrapers.stealth.identity import stealth_init_script
from src.scrapers.stealth.orchestrator import orchestrator, SearchSession
from src.scrapers.stealth.audit import record_bff_drift
from src.config import settings

log = logging.getLogger(__name__)

_TRIP_SELECTOR = 'li[itemtype="https://schema.org/BusTrip"]'

# ThreadPool global para rodar Camoufox sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=4)


def build_deonibus_url(origin: City, destination: City, travel_date: date) -> str:
    """Constrói URL de busca DeOnibus com novo domínio."""
    origin_slug = deonibus_city_slug(origin)
    dest_slug = deonibus_city_slug(destination)
    return f"https://deonibus.com/passagens-de-onibus/{origin_slug}-todos-para-{dest_slug}-todos"


def deonibus_city_slug(city: City) -> str:
    """Slug DeOnibus: 'sao-paulo-sp', 'curitiba-pr'."""
    if city.slug_deonibus:
        return city.slug_deonibus
    base = slugify_city(city.name)
    state = (city.state or "").lower()
    return f"{base}-{state}"


def parse_deonibus_html(html: str, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
    """Extrai trechos do HTML DeOnibus."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    trips: list[TripSegment] = []
    seen: set[tuple] = set()

    for li in soup.select(_TRIP_SELECTOR):
        # Extrair preço do data-gtm
        price_attr = li.get("data-gtm-travel-price")
        if not price_attr:
            continue

        price_match = re.search(r"([\d]+)[.,](\d{2})", price_attr)
        if not price_match:
            continue
        price = float(f"{price_match.group(1)}.{price_match.group(2)}")

        # Extrair horário de saída
        dep_attr = li.get("data-gtm-travel-date")
        if not dep_attr:
            continue

        try:
            dep = datetime.fromisoformat(dep_attr)
            dep = dep.replace(tzinfo=None)
            dep = dep.replace(year=travel_date.year, month=travel_date.month, day=travel_date.day)
        except (ValueError, TypeError):
            continue

        # Extrair horário de chegada
        arr_el = li.select_one('[itemprop="arrivalTime"]')
        if not arr_el:
            continue
        arrival_text = arr_el.get_text(strip=True)

        # Verificar se é +1 dia
        next_day = "+" in arrival_text
        arrival_match = re.search(r"(\d{2}:\d{2})", arrival_text)
        if not arrival_match:
            continue

        try:
            arr = datetime.strptime(arrival_match.group(1), "%H:%M")
            arr = arr.replace(year=travel_date.year, month=travel_date.month, day=travel_date.day)
            if next_day:
                arr += timedelta(days=1)
        except ValueError:
            continue

        # Extrair empresa
        company = (li.get("data-gtm-travel-brand") or "").strip()
        if not company:
            company = "DeOnibus"

        # Extrair tipo de ônibus
        bus_type = li.get("data-gtm-travel-variant")

        key = (company, dep.strftime("%H:%M"), arr.strftime("%H:%M"), price)
        if key in seen:
            continue
        seen.add(key)

        trips.append(TripSegment(
            origin_city=origin,
            destination_city=destination,
            departure=dep,
            arrival=arr,
            price_brl=round(price, 2),
            bus_company=company,
            source="deonibus",
            bus_type=bus_type,
            booking_url=build_deonibus_url(origin, destination, travel_date),
        ))

    return trips


class DeOnibusScraper(BaseScraper):
    """Scraper DeOnibus: Camoufox abre a URL de resultados e lê os cards."""

    source_name: str = "deonibus"

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        return build_deonibus_url(origin, destination, travel_date)

    def _scrape_camoufox(
        self, session: SearchSession, origin: City, destination: City,
        travel_date: date, url: str,
    ) -> tuple:
        """Passada Camoufox pela saída do par. Retorna (trechos, sinais).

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
                log.debug(f"DeOnibus: {url} não carregou ({type(e).__name__}: {e})")
            try:
                page.wait_for_selector(_TRIP_SELECTOR, timeout=40000)
            except Exception as e:
                log.warning(f"DeOnibus: cards não apareceram em {url}: {e}")
            page.wait_for_timeout(2000)
            html = page.content()
            signals["challenge"] = detect_challenge(html)

            # Challenge: tenta resolver (só se provider+chave configurados), senão rotaciona
            if signals["challenge"] and try_solve_challenge(page, self.source_name):
                page.wait_for_timeout(human_delay_ms())
                html = page.content()
                signals["challenge"] = detect_challenge(html)

            trips = parse_deonibus_html(html, origin, destination, travel_date)
            log.info(f"DeOnibus: {len(trips)} trechos extraídos via {session.exit_key}")
            if trips:
                signals["zero_results"] = False
            return trips, signals
        finally:
            page.close()
            context.close()
            fox.__exit__(None, None, None)

    def _search_sync(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Executado em thread separada — Camoufox sync + par (saída, identidade)
        via orquestrador."""
        url = self._build_search_url(origin, destination, travel_date)
        log.info(f"DeOnibus: acessando {url}")

        session = orchestrator.begin_search(self.source_name)
        try:
            # 1) Tentativa barata: BFF direta (curl_cffi, mesma saída do par)
            # T10: repasse do número de passageiros ("Adultos" do form;
            # default 1 = comportamento antigo exato).
            bff_data = fetch_deonibus_bff(
                origin, destination, travel_date,
                proxies=session.proxies, passengers=self.passengers
            )
            if bff_data:
                bff_trips = parse_deonibus_bff(
                    bff_data, origin, destination, travel_date, booking_url=url
                )
                if bff_trips:
                    log.info(f"DeOnibus: {len(bff_trips)} trechos via BFF direta")
                    session.report(path="bff")
                    return bff_trips
                # T1 (sentinela de drift): a BFF respondeu mas o parser
                # zerou — grava o shape antes do fallback p/ browser.
                log.warning("DeOnibus: BFF trouxe dados mas nenhum segmento válido — bff_drift (T1)")
                record_bff_drift(
                    source=self.source_name,
                    exit_key=session.exit_key,
                    shape_hash=shape_fingerprint(bff_data),
                    missing_keys=bff_missing_keys(bff_data),
                )
            else:
                log.info("DeOnibus: BFF indisponível, usando browser")

            # 2) Passada principal + retry por IP direto (fluxo centralizado)
            return self._scrape_with_direct_retry(
                session, self._scrape_camoufox, origin, destination, travel_date, url
            )
        except Exception as e:
            log.error(f"DeOnibus: erro Camoufox: {e}")
            session.report(timeout=True, zero_results=True)
            return []

    async def _search(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)
