"""Buson scraper - API direta com Camoufox."""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from camoufox.sync_api import Camoufox

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.config import settings
from src.scrapers.stealth.block_detector import detect_challenge
from src.scrapers.stealth.orchestrator import orchestrator, SearchSession

log = logging.getLogger(__name__)

# ThreadPool global para rodar Camoufox sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=4)


def parse_buson_trip(trip: dict, origin: City, destination: City, travel_date: date) -> TripSegment | None:
    """Extrai uma viagem da resposta da API do Buson."""
    # Extrair informações do segment_xid
    # Formato: COMPANHIA:TIPO:2026-09-29T22:40:00:2026-09-30T05:10:00
    prices = trip.get("prices", [])
    if not prices:
        return None

    price_data = prices[0]
    segment_xid = price_data.get("segment_xids", [""])[0]
    # Formato: COMPANY:TYPE:YYYY-MM-DDTHH:MM:SS:YYYY-MM-DDTHH:MM:SS
    # Usar regex para extrair corretamente os timestamps completos
    match = re.match(
        r"^(.+?):(.+?):(\d{4}-\d{2}-\d{2}T[\d:]+):(\d{4}-\d{2}-\d{2}T[\d:]+)$",
        segment_xid,
    )
    if not match:
        return None

    company = match.group(1)
    bus_type = match.group(2)
    dep_str = match.group(3)
    arr_str = match.group(4)

    try:
        dep = datetime.fromisoformat(dep_str)
        arr = datetime.fromisoformat(arr_str)
        # Verificar se a chegada é no dia seguinte antes de ajustar
        if arr.date() != dep.date():
            # Chegada no dia seguinte - ajustar para o dia da viagem + 1
            arr = arr.replace(year=travel_date.year, month=travel_date.month, day=travel_date.day) + timedelta(days=1)
        else:
            # Mesmo dia - ajustar para o dia da viagem
            arr = arr.replace(year=travel_date.year, month=travel_date.month, day=travel_date.day)
        # Ajustar partida para o dia da viagem
        dep = dep.replace(year=travel_date.year, month=travel_date.month, day=travel_date.day)
    except (ValueError, TypeError):
        return None

    # Extrair preço
    total_cents = price_data.get("total", 0)
    price_brl = total_cents / 100

    return TripSegment(
        origin_city=origin,
        destination_city=destination,
        departure=dep,
        arrival=arr,
        price_brl=round(price_brl, 2),
        bus_company=company,
        source="buson",
        bus_type=bus_type,
    )


class BusonScraper(BaseScraper):
    """Scraper Buson: API direta com Camoufox."""

    source_name: str = "buson"

    def __init__(self):
        self.semaphore = settings.scraping.max_concurrent_requests

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        return "https://www.buson.com.br"

    def _search_sync(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Executado em thread separada — Camoufox sync + par (saída, identidade)
        via orquestrador."""
        log.info(f"Buson: buscando {origin.name} -> {destination.name} em {travel_date}")

        session = orchestrator.begin_search(self.source_name)
        try:
            trips, signals = self._scrape_camoufox(session, origin, destination, travel_date)
            if trips:
                session.report(**signals)
                return trips

            # Saída do par falhou (proxy grátis é instável): retry por IP direto
            if session.exit_key != "direct":
                retry = orchestrator.retry_direct(self.source_name)
                if retry is not None:
                    retry_trips, retry_signals = self._scrape_camoufox(retry, origin, destination, travel_date)
                    if retry_trips:
                        retry.report(**retry_signals)
                        return retry_trips
                    retry.report(**retry_signals)

            session.report(**signals)
            return trips
        except Exception as e:
            log.error(f"Buson: erro na busca: {e}")
            session.report(timeout=True, zero_results=True)
            return []

    def _scrape_camoufox(
        self, session: SearchSession, origin: City, destination: City, travel_date: date
    ) -> tuple:
        """Fluxo Camoufox na home: formulário de busca -> captura da API.
        Retorna (trechos, sinais)."""
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": True}
        api_data: dict | None = None

        def on_response(resp):
            nonlocal api_data
            if "/napi/searches/" in resp.url and resp.status == 200:
                try:
                    data = resp.json()
                    if "trips" in data:
                        api_data = data
                except Exception as e:
                    log.debug(f"Buson: resposta do napi ignorada ({type(e).__name__}) — não-JSON")

        launch_opts: dict = {"headless": not settings.stealth.headed}
        if session.proxy_url:
            launch_opts["proxy"] = {"server": session.proxy_url}
        fox = None
        page = None
        try:
            fox = Camoufox(**launch_opts)
            fox.start()
            browser = fox.browser
            page = browser.new_context().new_page()

            page.on("response", on_response)

            # Abrir página inicial
            try:
                resp = page.goto("https://www.buson.com.br", wait_until="domcontentloaded", timeout=60000)
                signals["http_error"] = resp is not None and resp.status >= 400
            except Exception as e:
                signals["timeout"] = True
                log.debug(f"Buson: home não carregou ({type(e).__name__}: {e})")
            page.wait_for_timeout(3000)

            # Remover banner de cookies
            page.evaluate("""() => {
                const banner = document.querySelector('.consent-banner-backdrop');
                if (banner) banner.remove();
                const btn = Array.from(document.querySelectorAll('button')).find(b =>
                    (b.innerText || '').toLowerCase().includes('continuar')
                );
                if (btn) btn.click();
            }""")
            page.wait_for_timeout(2000)

            # Preencher origem
            origin_input = page.query_selector('input[placeholder*="Origem" i]')
            if origin_input:
                origin_input.fill(origin.name)
                page.wait_for_timeout(1500)
                page.keyboard.press("ArrowDown")
                page.wait_for_timeout(500)
                page.keyboard.press("Enter")
                page.wait_for_timeout(2000)

            # Preencher destino
            dest_input = page.query_selector('input[placeholder*="Destino" i]')
            if dest_input:
                dest_input.fill(destination.name)
                page.wait_for_timeout(1500)
                page.keyboard.press("ArrowDown")
                page.wait_for_timeout(500)
                page.keyboard.press("Enter")
                page.wait_for_timeout(2000)

            # Submeter o form de BUSCA especificamente (o primeiro <form> da
            # página pode ser um footer/cadastro). Ele é o form que contém os
            # campos de origem/destino; sem eles, cai no fallback logado.
            marked = page.evaluate("""() => {
                const inputs = document.querySelectorAll(
                    'input[placeholder*="Origem" i], input[placeholder*="Destino" i]'
                );
                const form = inputs.length ? inputs[0].closest('form') : null;
                if (!form) return false;
                form.setAttribute('data-buson-search-form', '1');
                return true;
            }""")
            form = page.query_selector('form[data-buson-search-form="1"]') if marked else None
            if form is None:
                form = page.query_selector("form")
                if form:
                    log.debug("Buson: form de busca não identificado pelos campos Origem/Destino — usando o primeiro form da página")
            if form:
                form.evaluate("form => form.submit()")

            # Aguardar resposta da API (até 20 segundos)
            for _ in range(20):
                if api_data:
                    break
                page.wait_for_timeout(1000)

            if not api_data:
                log.warning("Buson: nenhuma resposta da API capturada")
                signals["challenge"] = detect_challenge(page.content())
                return [], signals

            trips = []
            seen: set[tuple] = set()
            for trip in api_data.get("trips", []):
                segment = parse_buson_trip(trip, origin, destination, travel_date)
                if segment:
                    key = (segment.bus_company, segment.departure.strftime("%H:%M"), segment.arrival.strftime("%H:%M"), segment.price_brl)
                    if key not in seen:
                        seen.add(key)
                        trips.append(segment)

            log.info(f"Buson: {len(trips)} trechos extraídos via {session.exit_key}")
            if trips:
                signals["zero_results"] = False
            return trips, signals

        except Exception as e:
            log.error(f"Buson: erro na busca: {e}")
            signals["timeout"] = True
            return [], signals
        finally:
            try:
                if page is not None:
                    page.close()
            except Exception as e:
                log.debug(f"Buson: page.close() falhou no cleanup ({type(e).__name__}: {e})")
            # fox.__exit__ fecha o browser E para o driver sync do Playwright.
            # É obrigatório: só isso impede o vazamento do event loop que quebra
            # toda Camoufox seguinte na thread reutilizável do backend
            # ("Sync API inside the asyncio loop", camoufox#82).
            if fox is not None:
                try:
                    fox.__exit__(None, None, None)
                except Exception as e:
                    log.debug(f"Buson: fox.__exit__ falhou no cleanup ({type(e).__name__}: {e})")

    async def _search(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)
