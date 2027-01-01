"""BusBud scraper - BFF direta (napi v3 do domínio-mae, sem browser) 1ª +
Camoufox sync como fallback (padrão da casa).

O domínio-mae (busbud.com) é a plataforma-mãe do white-label Buson
(``buson_bff.py``): o caminho BFF é validado offline + probes (2027-01) e
entrega trechos SEM browser. O fallback de browser é um fork estrutural do
fluxo do Buson (formulário "Origem"/"Destino" da UI pt + captura da
resposta do napi): na home há challenge Cloudflare/Turnstile — só o Camoufox
atravessa. Nota: Camoufox NÃO sobe nesta máquina de desenvolvimento (erro
fpgen), então o caminho browser foi validado por mock, não em rede.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from camoufox.sync_api import Camoufox

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
# O parser do napi v3 mora no módulo BFF (o mesmo reusado do Buson — mesma
# plataforma); reexportado aqui no padrão do Buson.
from src.scrapers.busbud_bff import (
    bff_missing_keys,
    fetch_busbud_bff,
    parse_busbud_bff,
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

# ThreadPool global para rodar Camoufox sync sem travar o event loop
_executor = ThreadPoolExecutor(max_workers=4)

_HOME_URL = "https://www.busbud.com/pt"


def _is_napi_search_response(url: str) -> bool:
    """Resposta do napi de busca: poll direto no host dedicado (cross-origin
    da página www) ou via o proxy ``/napi/`` — as duas formas vistas."""
    return "/searches/" in url and ("napi.busbud.com" in url or "/napi/" in url)


class BusBudScraper(BaseScraper):
    """Scraper BusBud (domínio-mae): BFF direta (napi v3) 1º, Camoufox como
    fallback (padrão ClickBus/Buson)."""

    source_name: str = "busbud"

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        return _HOME_URL

    def _search_sync(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Executado em thread separada — BFF direta + par (saída, identidade)
        via orquestrador (o retry por IP direto vale só pro caminho browser)."""
        log.info(f"BusBud: buscando {origin.name} -> {destination.name} em {travel_date}")

        session = orchestrator.begin_search(self.source_name)
        try:
            # 1) Tentativa barata: BFF direta (napi v3 que o front do BusBud chama)
            # T10: repasse do número de passageiros (default 1 = comportamento antigo)
            bff_data = fetch_busbud_bff(origin, destination, travel_date,
                                        passengers=self.passengers,
                                        proxies=session.proxies)
            if bff_data:
                bff_trips = parse_busbud_bff(bff_data, origin, destination, travel_date)
                if bff_trips:
                    log.info(f"BusBud: {len(bff_trips)} trechos via BFF direta (sem browser)")
                    session.report(path="bff")
                    return bff_trips
                # T1 (sentinela de drift): o napi respondeu mas o parser
                # zerou — grava o shape antes do fallback p/ browser.
                log.warning("BusBud: BFF trouxe dados mas nenhum segmento válido — bff_drift (T1), usando browser")
                record_bff_drift(
                    source=self.source_name,
                    exit_key=session.exit_key,
                    shape_hash=shape_fingerprint(bff_data),
                    missing_keys=bff_missing_keys(bff_data),
                )
            else:
                log.info("BusBud: BFF indisponível — usando browser")

            # 2) Camoufox: passada principal + retry por IP direto (fluxo centralizado)
            return self._scrape_with_direct_retry(
                session, self._scrape_camoufox, origin, destination, travel_date
            )
        except Exception as e:
            log.error(f"BusBud: erro na busca: {e}")
            session.report(timeout=True, zero_results=True)
            return []

    def _scrape_camoufox(
        self, session: SearchSession, origin: City, destination: City, travel_date: date
    ) -> tuple:
        """Fluxo Camoufox na home pt: formulário de busca -> captura da API.
        Retorna (trechos, sinais)."""
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": True}
        api_data: dict | None = None

        def on_response(resp):
            nonlocal api_data
            if _is_napi_search_response(resp.url) and resp.status == 200:
                try:
                    data = resp.json()
                    if "trips" in data:
                        api_data = data
                except Exception as e:
                    log.debug(f"BusBud: resposta do napi ignorada ({type(e).__name__}) — não-JSON")

        launch_opts: dict = {"headless": not settings.stealth.headed}
        if session.proxy_url:
            launch_opts["proxy"] = {"server": session.proxy_url}
        fox = None
        context = None
        page = None
        try:
            fox = Camoufox(**launch_opts)
            fox.start()
            browser = fox.browser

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
            if session.identity is not None:
                context.add_init_script(stealth_init_script(session.identity))
            page = context.new_page()

            page.on("response", on_response)

            try:
                resp = page.goto(_HOME_URL, wait_until="domcontentloaded", timeout=60000)
                signals["http_error"] = resp is not None and resp.status >= 400
            except Exception as e:
                signals["timeout"] = True
                log.debug(f"BusBud: home não carregou ({type(e).__name__}: {e})")
            page.wait_for_timeout(3000)

            # Banner de cookies (mesmo widget da plataforma — consent-banner)
            page.evaluate("""() => {
                const banner = document.querySelector('.consent-banner-backdrop');
                if (banner) banner.remove();
                const btn = Array.from(document.querySelectorAll('button')).find(b =>
                    (b.innerText || '').toLowerCase().includes('continuar')
                );
                if (btn) btn.click();
            }""")
            page.wait_for_timeout(2000)

            origin_input = page.query_selector('input[placeholder*="Origem" i]')
            if origin_input:
                origin_input.fill(origin.name)
                page.wait_for_timeout(1500)
                page.keyboard.press("ArrowDown")
                page.wait_for_timeout(500)
                page.keyboard.press("Enter")
                page.wait_for_timeout(2000)

            dest_input = page.query_selector('input[placeholder*="Destino" i]')
            if dest_input:
                dest_input.fill(destination.name)
                page.wait_for_timeout(1500)
                page.keyboard.press("ArrowDown")
                page.wait_for_timeout(500)
                page.keyboard.press("Enter")
                page.wait_for_timeout(2000)

            marked = page.evaluate("""() => {
                const inputs = document.querySelectorAll(
                    'input[placeholder*="Origem" i], input[placeholder*="Destino" i]'
                );
                const form = inputs.length ? inputs[0].closest('form') : null;
                if (!form) return false;
                form.setAttribute('data-busbud-search-form', '1');
                return true;
            }""")
            form = page.query_selector('form[data-busbud-search-form="1"]') if marked else None
            if form is None:
                form = page.query_selector("form")
                if form:
                    log.debug("BusBud: form de busca não identificado pelos campos Origem/Destino — usando o primeiro form da página")
            if form:
                form.evaluate("form => form.submit()")

            for _ in range(20):
                if api_data:
                    break
                page.wait_for_timeout(1000)

            if not api_data:
                log.warning("BusBud: nenhuma resposta da API capturada")
                signals["challenge"] = detect_challenge(page.content())
                if signals["challenge"] and try_solve_challenge(page, self.source_name):
                    page.wait_for_timeout(human_delay_ms())
                    signals["challenge"] = detect_challenge(page.content())
                return [], signals

            # O navegador captura o MESMO poll napi v3 que a BFF consome
            # (XHR cross-origin p/ napi.busbud.com) — o parser é o mesmo e
            # já dedupca.
            trips = parse_busbud_bff(api_data, origin, destination, travel_date)

            log.info(f"BusBud: {len(trips)} trechos extraídos via {session.exit_key}")
            if trips:
                signals["zero_results"] = False
            return trips, signals

        except Exception as e:
            log.error(f"BusBud: erro na busca: {e}")
            signals["timeout"] = True
            return [], signals
        finally:
            try:
                if page is not None:
                    page.close()
            except Exception as e:
                log.debug(f"BusBud: page.close() falhou no cleanup ({type(e).__name__}: {e})")
            try:
                if context is not None:
                    context.close()
            except Exception as e:
                log.debug(f"BusBud: context.close() falhou no cleanup ({type(e).__name__}: {e})")
            # fox.__exit__ fecha o browser E para o driver sync do Playwright
            # (mesma regra do Buson — evita o vazamento do event loop).
            if fox is not None:
                try:
                    fox.__exit__(None, None, None)
                except Exception as e:
                    log.debug(f"BusBud: fox.__exit__ falhou no cleanup ({type(e).__name__}: {e})")

    async def _search(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)
