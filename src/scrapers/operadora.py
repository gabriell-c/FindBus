"""Onda R1 — wrapper generico das operadoras com BFF viavel.

Um ``OperadoraScraper`` por slug de ``settings.operadoras`` (config em
``config/default_settings.yaml``; a BFF mora em ``src/scrapers/operadora_bff.py``
— os reprints por plataforma ficam la). Idem da casa (O19):
``_search_sync`` roda ``_bff_first_search`` — BFF direta 1º (sem browser),
sentinela de drift T1 ANTES do fallback, e o fallback e o Camoufox intacto:

- ``jcatlm``: abre o deep-link da pagina de resultado da skin
  (``{site_base}{results_path}?origem_id=..&destino_id=..&data_ida=DDMMYYYY``
  — nomes de param confirmados no bundle, ``getPromotionParam``) e captura a
  XHR ``POST /route/v1/getRoutes`` (o SPA faz a busca no load — o parser e o
  MESMO do caminho BFF, zero shape novo);
- ``clickbus_whitelabel``: abre a pagina SSR do portal
  (``{white_label_base}/onibus/{slug1}/{slug2}?departureDate=…``) e lê o JSON
  embutido em ``__NEXT_DATA__`` (``props.pageProps.pageData.trips``) — mais
  robusto que interceptar XHR, pois a carga dos trechos e server-side (recon
  guaira: nenhuma XHR de trips aparece nas capturas; o resultado veio no
  HTML). O payload sai na forma ``{"trips": {...}}`` que o ``parse_wl_bff``
  ja entende;
- ``strapi_catalog`` (``segments: false``): NAO entra em busca de trechos
  (catalogo sem horarios — CR-1; o caminho HTML do motor de tarifas e R2).
  O scraper devolve [] honesto sem orquestrador/browser.

Anti-detecção segue a casa: par (saída, identidade) via orquestrador,
headers de contexto/iniciacao da identidade no Camoufox (padrão
``buson._scrape_camoufox``), challenge detectado e resolvido só com
provider+chave configurados (``captcha.try_solve_challenge``) — nunca burst.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from camoufox.sync_api import Camoufox

from src.core.models import City, TripSegment
from src.scrapers.base import BaseScraper
from src.scrapers.operadora_bff import (
    bff_missing_keys,
    fetch_operadora_bff,
    operadora_config,
    parse_operadora_bff,
    resolve_jcatlm_place,
    resolve_wl_slug,
    shape_fingerprint,
)
from src.scrapers.stealth.block_detector import detect_challenge
from src.scrapers.stealth.captcha import try_solve_challenge
from src.scrapers.stealth.identity import stealth_init_script
from src.scrapers.stealth.orchestrator import orchestrator, SearchSession
from src.config import settings

log = logging.getLogger(__name__)

# ThreadPool global para rodar Camoufox sync sem travar o event loop
# (MESMO padrão das demais fontes).
_executor = ThreadPoolExecutor(max_workers=4)

# JSON embutido da pagina SSR do white-label (Next.js) — recon guaira:
# ``props.pageProps.pageData.trips`` e o objeto {departures} que o BFF v6
# devolve (mesma forma; o parse_wl_bff trata os dois).
_NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


class OperadoraScraper(BaseScraper):
    """Scraper generico de operadora (onda R1): BFF direta 1º + Camoufox.

    ``source_name`` = o slug da operadora em ``settings.operadoras``;
    instanciar ``OperadoraScraper(slug)`` por fonte (o backend faz p/ cada
    operadora habilitada — ver ``get_operadora_scrapers``).
    """

    source_name: str = "operadora"

    def __init__(self, slug: str, passengers: int = 1) -> None:
        self.source_name = slug
        if passengers != 1:
            self.passengers = passengers

    # ── busca ────────────────────────────────────────────────────────

    def _search_sync(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Executado em thread separada — orquestracao BFF-em-1o/fallback-
        browser central do ``_bff_first_search`` (O19): BFF ok -> sem
        browser; BFF respondeu mas parser zerou -> sentinela T1; BFF
        indisponivel -> Camoufox (retry por IP direto incluso)."""
        name = self.source_name
        cfg = operadora_config(name)
        if cfg is None or not cfg.enabled:
            log.warning(f"{name}: operadora ausente/desabilitada na config — busca vazia")
            return []
        if not cfg.segments:
            # cobertura so (catalogo sem horarios — CR-1): sem trecho p/ o
            # grafo. [] honesto SEM orquestrador/browser (nada a buscar).
            log.info(f"{name}: operadora de cobertura ({cfg.platform}) — sem busca de trechos")
            return []

        log.info(f"{name}: buscando {origin.name} -> {destination.name} em {travel_date}")
        session = orchestrator.begin_search(name)
        return self._bff_first_search(
            session,
            lambda o, d, dt, **kw: fetch_operadora_bff(name, o, d, dt, **kw),
            lambda data, o, d, dt, **kw: parse_operadora_bff(name, data, o, d, dt, **kw),
            self._scrape_browser,
            origin, destination, travel_date,
            shape_fp=lambda payload: shape_fingerprint(name, payload),
            missing_keys_fn=lambda payload: bff_missing_keys(name, payload),
            bff_kwargs={
                "passengers": self.passengers,
                "identity_seed": session.identity.seed if session.identity else None,
            },
            label=name,
            fallback_label="browser (Camoufox)",
        )

    def _build_search_url(self, origin: City, destination: City, travel_date: date) -> str:
        """URL de navegação do caminho browser (sem os ids de lugar — quem
        preenche o query string é o próprio fallback, com a resolução)."""
        cfg = operadora_config(self.source_name)
        if cfg is None:
            return ""
        if cfg.platform == "jcatlm" and cfg.site_base:
            return f"{cfg.site_base}{cfg.results_path}"
        if cfg.platform == "clickbus_whitelabel" and cfg.white_label_base:
            return f"{cfg.white_label_base}/onibus"
        return ""

    # ── fallback Camoufox ────────────────────────────────────────────

    def _scrape_browser(
        self, session: SearchSession, origin: City, destination: City, travel_date: date
    ) -> tuple:
        """Fallback Camoufox por plataforma. Retorna (trechos, sinais)."""
        cfg = operadora_config(self.source_name)
        if cfg is None:
            return [], {"http_error": False, "challenge": False, "timeout": False, "zero_results": True}
        if cfg.platform == "jcatlm":
            return self._scrape_jcatlm(session, origin, destination, travel_date, proxies=session.proxies)
        if cfg.platform == "clickbus_whitelabel":
            return self._scrape_wl(session, origin, destination, travel_date, proxies=session.proxies)
        return [], {"http_error": False, "challenge": False, "timeout": False, "zero_results": True}

    def _scrape_jcatlm(
        self, session: SearchSession, origin: City, destination: City,
        travel_date: date, proxies: dict | None,
    ) -> tuple:
        """Camoufox na pagina de resultado da skin: o SPA dispara a XHR
        ``POST /route/v1/getRoutes`` no load (deep-link c/ os ids de lugar
        resolvidos pelo MESMO caminho BFF) — captura-se a resposta, parse
        identico ao da BFF."""
        cfg = operadora_config(self.source_name)
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": True}
        api_data: dict | None = None

        def on_response(resp):
            nonlocal api_data
            if "route/v1/getRoutes" in getattr(resp, "url", "") and getattr(resp, "status", 0) == 200:
                try:
                    data = resp.json()
                    if isinstance(data, dict) and isinstance(
                            ((data.get("result") or {}).get("servicesList")) if isinstance(data.get("result"), dict) else None, list):
                        api_data = data
                except Exception as e:
                    log.debug(f"{self.source_name}: resposta jcatlm ignorada ({type(e).__name__}) — não-JSON/shape")

        origin_id = resolve_jcatlm_place(self.source_name, origin, "origin", proxies=proxies)
        dest_id = (resolve_jcatlm_place(self.source_name, destination, "destination",
                                        origin_id=origin_id, proxies=proxies)
                   if origin_id is not None else None)
        if cfg is not None and cfg.site_base:
            url = f"{cfg.site_base}{cfg.results_path}"
            query: list[str] = []
            if origin_id is not None and dest_id is not None:
                query += [f"origem_id={origin_id}", f"destino_id={dest_id}",
                          f"data_ida={travel_date.strftime('%d%m%Y')}", f"num_psgr={self.passengers}"]
            elif origin_id is not None:
                query += [f"origem_id={origin_id}", f"data_ida={travel_date.strftime('%d%m%Y')}"]
            if query:
                url += "?" + "&".join(query)
        else:
            url = ""
        return self._run_camoufox(session, url, on_response, api_reader=lambda: api_data,
                                  source=self.source_name, signals=signals,
                                  origin=origin, destination=destination, travel_date=travel_date,
                                  data_key="jcatlm")

    def _scrape_wl(
        self, session: SearchSession, origin: City, destination: City,
        travel_date: date, proxies: dict | None,
    ) -> tuple:
        """Camoufox na pagina SSR do white-label: o JSON dos trechos esta
        EMBUTIDO no HTML (``__NEXT_DATA__``) — parse sem interceptar XHR
        (recon guaira: a carga e server-side; capturar XHR seria frágil)."""
        cfg = operadora_config(self.source_name)
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": True}
        from_slug = resolve_wl_slug(self.source_name, origin, proxies=proxies)
        to_slug = resolve_wl_slug(self.source_name, destination, proxies=proxies)
        if not (cfg is not None and cfg.white_label_base and from_slug and to_slug):
            log.warning(f"{self.source_name}: white-label sem base/slugs p/ a pagina SSR — zero")
            signals["zero_results"] = True
            return [], signals
        url = (f"{cfg.white_label_base}/onibus/{from_slug}/{to_slug}"
               f"?departureDate={travel_date.isoformat()}")

        def content_reader(page) -> dict | None:
            """JSON embutido da pagina SSR (``__NEXT_DATA__``) → o MESMO
            ``{"trips": {...}}`` que a BFF v6 devolve (parse_wl_bff)."""
            try:
                m = _NEXT_DATA_RE.search(page.content())
                if not m:
                    return None
                data = json.loads(m.group(1))
                page_data = (((data.get("props") or {}).get("pageProps") or {}).get("pageData") or {})
                trips = page_data.get("trips")
                if isinstance(trips, dict) and isinstance(trips.get("departures"), list):
                    return {"trips": trips}
            except (ValueError, AttributeError) as e:
                log.debug(f"{self.source_name}: __NEXT_DATA__ ilegível ({type(e).__name__})")
            return None

        return self._run_camoufox(
            session, url, None, lambda: None, source=self.source_name, signals=signals,
            origin=origin, destination=destination, travel_date=travel_date,
            data_key="wl", content_reader=content_reader,
        )

    def _run_camoufox(
        self, session: SearchSession, url: str, on_response, api_reader, *, source: str,
        signals: dict, origin: City, destination: City, travel_date: date, data_key: str,
        content_reader=None,
    ) -> tuple:
        """Passada Camoufox comum aos dois fallbacks (esqueleto do
        ``buson._scrape_camoufox``): contexto da identidade + proxy do par,
        init-script de WebGL/device, captura da API (XHR jcatlm / HTML
        embutido wl), challenge só com solver configurado, cleanup obrigatório
        (``fox.__exit__`` — o vazamento de event loop quebra a Camoufox
        seguinte na thread do backend)."""
        if not url:
            signals["zero_results"] = True
            return [], signals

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

            # Locale/timezone/viewport da identidade (coerência com o par da
            # saída) — MESMO padrão do fallback do Buson.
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
            if on_response is not None:
                page.on("response", on_response)

            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
                signals["http_error"] = resp is not None and resp.status >= 400
            except Exception as e:
                signals["timeout"] = True
                log.debug(f"{source}: pagina não carregou ({type(e).__name__}: {e})")

            api_data: dict | None = None
            if data_key == "jcatlm":
                # XHR do SPA: espera a resposta (teto ~20s, padrão Buson)
                for _ in range(20):
                    api_data = api_reader()
                    if api_data:
                        break
                    page.wait_for_timeout(1000)
            else:
                # SSR: o JSON ja esta no HTML — só espera a hidratação
                page.wait_for_timeout(3000)
                api_data = content_reader(page) if content_reader else None

            if api_data is None:
                html = page.content()
                signals["challenge"] = detect_challenge(html)
                # Challenge: tenta resolver (só se provider+chave configurados), senão rotaciona
                if signals["challenge"] and try_solve_challenge(page, source):
                    page.wait_for_timeout(2000)
                    signals["challenge"] = detect_challenge(page.content())
                    if content_reader is not None:
                        api_data = content_reader(page)
                    else:
                        api_data = api_reader()
                if api_data is None:
                    log.warning(f"{source}: nenhuma resposta da API/carga embutida capturada")
                    return [], signals

            trips = parse_operadora_bff(source, api_data, origin, destination, travel_date,
                                        passengers=self.passengers)
            log.info(f"{source}: {len(trips)} trechos via browser ({session.exit_key})")
            if trips:
                signals["zero_results"] = False
            return trips, signals

        except Exception as e:
            log.error(f"{source}: erro na busca: {e}")
            signals["timeout"] = True
            return [], signals
        finally:
            try:
                if page is not None:
                    page.close()
            except Exception as e:
                log.debug(f"{source}: page.close() falhou no cleanup ({type(e).__name__}: {e})")
            try:
                if context is not None:
                    context.close()
            except Exception as e:
                log.debug(f"{source}: context.close() falhou no cleanup ({type(e).__name__}: {e})")
            # fox.__exit__ fecha o browser E para o driver sync — obrigatório
            # (mesma regra do Buson: sem ele, a Camoufox seguinte trava).
            if fox is not None:
                try:
                    fox.__exit__(None, None, None)
                except Exception as e:
                    log.debug(f"{source}: fox.__exit__ falhou no cleanup ({type(e).__name__}: {e})")

    async def _search(self, origin: City, destination: City, travel_date: date) -> list[TripSegment]:
        """Async wrapper que roda a busca síncrona em thread separada."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self._search_sync, origin, destination, travel_date)


def get_operadora_scrapers() -> list[tuple[str, "OperadoraScraper"]]:
    """Catálogo das operadoras da onda R1 (uma por entrada habilitada de
    ``settings.operadoras`` COM trechos — as de cobertura, ``segments:
    false``, ficam fora da busca de trechos p/ o grafo, por design CR-1).

    A integração com o pipeline (PROVIDER_CLASSES/backend) e R2 — este
    helper ja e a ponte pronta p/ o wiring.
    """
    out: list[tuple[str, OperadoraScraper]] = []
    for slug, cfg in settings.operadoras.items():
        if cfg.enabled and cfg.segments:
            out.append((slug, OperadoraScraper(slug)))
    return out


__all__ = ["OperadoraScraper", "get_operadora_scrapers"]
