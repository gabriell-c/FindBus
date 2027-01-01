"""FlixBus scraper - BFF direta (global.api.flixbus.com) + Camoufox sync no DOM real."""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from camoufox.sync_api import Camoufox

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.scrapers.flixbus_bff import (
    bff_missing_keys,
    fetch_flixbus_bff,
    parse_flixbus_bff,
    shape_fingerprint,
)
from src.scrapers.utils.stealth import human_delay_ms, simulate_human_activity
from src.scrapers.stealth.orchestrator import orchestrator, SearchSession
from src.scrapers.stealth.block_detector import detect_challenge
from src.scrapers.stealth.captcha import try_solve_challenge
from src.scrapers.stealth.audit import record_bff_drift
from src.scrapers.stealth.identity import stealth_init_script
from src.config import settings

log = logging.getLogger(__name__)

_HOME_URL = "https://www.flixbus.com.br"
_RESULT_SELECTOR = '[data-e2e="search-result-item"]'

# ThreadPool global para rodar Camoufox sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=4)


def _slug_for_flixbus(city: City) -> str | None:
    """Retorna o slug FlixBus da cidade ou None."""
    return getattr(city, "slug_flixbus", None)


def build_flixbus_url(origin: City, destination: City, travel_date: date) -> str | None:
    """URL de busca FlixBus usando os slugs das cidades."""
    orig_slug = _slug_for_flixbus(origin)
    dest_slug = _slug_for_flixbus(destination)
    if not orig_slug or not dest_slug:
        return None
    date_str = travel_date.strftime("%d.%m.%Y")
    return f"https://shop.flixbus.com.br/search?departureCity={orig_slug}&arrivalCity={dest_slug}&rideDate={date_str}"


def parse_flixbus_html(html: str, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
    """Extrai trechos do HTML de resultados do FlixBus."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    trips: list[TripSegment] = []
    seen: set[tuple] = set()

    for card in soup.select(_RESULT_SELECTOR):
        dep_time_el = card.select_one('[data-e2e="search-result-departure-time"] time')
        if not dep_time_el:
            continue
        dep_dt_str = dep_time_el.get("datetime", "")
        if not dep_dt_str:
            continue

        arr_time_el = card.select_one('[data-e2e="search-result-arrival-time"] time')
        if not arr_time_el:
            continue
        arr_dt_str = arr_time_el.get("datetime", "")
        if not arr_dt_str:
            continue

        price_el = card.select_one('[data-e2e="search-result-prices"]')
        if not price_el:
            continue
        price_text = price_el.get_text(strip=True)
        price_match = re.search(r"R\$\s*([\d]+),(\d{2})", price_text)
        if not price_match:
            continue
        price_brl = float(f"{price_match.group(1)}.{price_match.group(2)}")

        company = "FlixBus"

        try:
            dep = datetime.fromisoformat(dep_dt_str)
            arr = datetime.fromisoformat(arr_dt_str)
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

        trips.append(TripSegment(
            origin_city=origin,
            destination_city=destination,
            departure=dep,
            arrival=arr,
            price_brl=price_brl,
            bus_company=company,
            source="flixbus",
        ))
    return trips


class FlixBusScraper(BaseScraper):
    """Scraper para o site FlixBus: BFF direta (global.api.flixbus.com) 1º,
    Camoufox como fallback (padrão ClickBus)."""
    source_name: str = "flixbus"

    def _search_sync(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Executado em thread separada — BFF direta + par (saída, identidade)."""
        url = build_flixbus_url(origin, destination, travel_date)
        log.info(f"FlixBus: buscando {origin.name} -> {destination.name} em {travel_date}")

        if not url:
            log.warning(f"FlixBus: cidade sem slug_flixbus — {origin.name} ou {destination.name}")
            return []

        session = orchestrator.begin_search(self.source_name)
        try:
            # 1) Tentativa barata: BFF direta (API que o front do FlixBus BR chama)
            # T10: repasse do número de passageiros (products={"adult": N};
            # default 1 = comportamento antigo exato).
            bff_data = fetch_flixbus_bff(origin, destination, travel_date,
                                         passengers=self.passengers,
                                         proxies=session.proxies)
            if bff_data:
                bff_trips = parse_flixbus_bff(bff_data, origin, destination, travel_date)
                if bff_trips:
                    for segment in bff_trips:
                        segment.booking_url = url
                    log.info(f"FlixBus: {len(bff_trips)} trechos via BFF direta (sem browser)")
                    session.report(path="bff")
                    return bff_trips
                # T1 (sentinela de drift): a BFF respondeu mas o parser
                # zerou — grava o shape antes do fallback p/ browser.
                log.warning("FlixBus: BFF trouxe dados mas nenhum segmento válido — bff_drift (T1), usando browser")
                record_bff_drift(
                    source=self.source_name,
                    exit_key=session.exit_key,
                    shape_hash=shape_fingerprint(bff_data),
                    missing_keys=bff_missing_keys(bff_data),
                )
            else:
                log.info("FlixBus: BFF indisponível — usando browser")

            # 2) Camoufox: passada principal + retry por IP direto (fluxo centralizado)
            return self._scrape_with_direct_retry(
                session, self._scrape_camoufox, origin, destination, travel_date, url
            )
        except Exception as e:
            log.error(f"FlixBus: erro Camoufox: {e}")
            session.report(timeout=True, zero_results=True)
            return []

    def _scrape_camoufox(self, session: SearchSession, origin: City, destination: City,
                        travel_date: date, url: str) -> tuple:
        """Fluxo completo Camoufox (home -> form -> resultados). Retorna (trechos, sinais)."""
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": True}
        launch_opts: dict = {"headless": not settings.stealth.headed}
        if session.proxy_url:
            launch_opts["proxy"] = {"server": session.proxy_url}
        fox = Camoufox(**launch_opts)
        fox.start()
        browser = fox.browser

        # Locale/timezone/viewport do contexto vêm da identidade (coerência com o
        # par da saída); o UA continua sendo o sintético do próprio Camoufox.
        # Sem identidade (modo legado/direto), o contexto padrão do Camoufox vale.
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
                resp = page.goto(_HOME_URL, wait_until="domcontentloaded", timeout=60000)
                signals["http_error"] = resp is not None and resp.status >= 400
            except Exception:
                signals["timeout"] = True
            page.wait_for_timeout(human_delay_ms())

            try:
                removed = page.evaluate('''
                    () => {
                        const banner = document.querySelector('#usercentrics-root');
                        if (banner) {
                            banner.remove();
                            return true;
                        }
                        return false;
                    }
                ''')
                if removed:
                    log.info("FlixBus: popup de cookies removido")
                page.wait_for_timeout(1000)
            except Exception as e:
                log.warning(f"FlixBus: erro ao remover cookies: {e}")

            from_field = page.query_selector("#searchInput-from")
            if from_field:
                page.evaluate('''() => {
                    const input = document.querySelector("#searchInput-from");
                    if (input) {
                        input.value = "";
                        input.dispatchEvent(new Event("input", { bubbles: true }));
                        input.dispatchEvent(new Event("change", { bubbles: true }));
                    }
                }''')
                from_field.fill(origin.name)
                page.wait_for_timeout(1500)
                suggestion = page.query_selector(".hcr-list-box__scrollable-content li, .hcr-autocomplete__list-box li")
                if suggestion:
                    suggestion.click()
                    page.wait_for_timeout(1500)

            to_field = page.query_selector("#searchInput-to")
            if to_field:
                page.evaluate('''() => {
                    const input = document.querySelector("#searchInput-to");
                    if (input) {
                        input.value = "";
                        input.dispatchEvent(new Event("input", { bubbles: true }));
                        input.dispatchEvent(new Event("change", { bubbles: true }));
                    }
                }''')
                to_field.fill(destination.name)
                page.wait_for_timeout(1500)
                suggestion = page.query_selector(".hcr-list-box__scrollable-content li, .hcr-autocomplete__list-box li")
                if suggestion:
                    suggestion.click()
                    page.wait_for_timeout(1500)

            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=90000)
                signals["http_error"] = signals["http_error"] or (resp is not None and resp.status >= 400)
            except Exception:
                signals["timeout"] = True
            page.wait_for_timeout(human_delay_ms())
            simulate_human_activity(page)

            html = page.content()
            signals["challenge"] = detect_challenge(html)

            # Challenge: tenta resolver (só se provider+chave configurados), senão rotaciona
            if signals["challenge"] and try_solve_challenge(page, self.source_name):
                page.wait_for_timeout(human_delay_ms())
                html = page.content()
                signals["challenge"] = detect_challenge(html)

            trips = parse_flixbus_html(html, origin, destination, travel_date)
            log.info(f"FlixBus: {len(trips)} trechos extraídos via {session.exit_key}")
            if trips:
                signals["zero_results"] = False
            return trips, signals

        finally:
            context.close()
            # fox.__exit__ fecha o browser E para o driver sync do Playwright.
            # É obrigatório: só isso impede o vazamento do event loop que quebra
            # toda Camoufox seguinte na thread reutilizável do backend
            # ("Sync API inside the asyncio loop", camoufox#82).
            fox.__exit__(None, None, None)

    async def _search(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)
