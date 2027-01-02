"""FindBus API — pipeline de busca (split do item 20).

Toda a lógica que antes vivia em backend/main.py: cache em memória,
safe_search, o _execute_search (fases de diretas + hubs), dedupe/sort/
best price, helpers de streaming SSE, fan-out por dia (T8/T9), chave de
histórico de preço (T7), métricas por fonte (T2/ST-3) e os modelos de
request. As rotas FastAPI saíram para backend/endpoints.py; main.py
ficou fino (app + middlewares/security + city_repo + re-exports).

Referências diferidas (zero mudança de comportamento): este módulo
importa o facade ``backend.main`` e resolve, em tempo de CHAMADA, os
nomes que a suíte patcheia via ``monkeypatch.setattr(main, ...)``:
``safe_search``, ``_execute_search``, ``_pick_hubs``,
``get_enabled_scrapers``, ``_CACHE_TTL_SECONDS``/``_CACHE_MAX_ENTRIES``,
``ROUND_TRIP_COMBO_DEADLINE_S``, ``_AUDIT_EVENTS_PATH`` e os helpers de
métrica ``_last_success_per_source``/``_success_rate_per_source``/
``_audit_metrics_per_source`` (estes, quando chamados do endpoint
``sources``, via main em backend/endpoints.py). Patchear ``backend.main``
segue mudando o comportamento do caminho de produção.

O ciclo de import (main → pipeline → main) é seguro: main define
``app``/``city_repo`` ANTES de importar este módulo, e pipeline só toca
em atributos de main em tempo de execução. Importar ``backend.pipeline``
diretamente (sem antes importar ``backend.main``) NÃO é suportado — o
ponto de entrada único é ``backend.main`` (suíte, uvicorn, CLI).

O logger mantém o nome "backend.main": as linhas de log não mudam e os
testes apontam caplog no logger "backend.main".
"""
import asyncio
import contextlib
import json
import logging
import sqlite3
import statistics
from collections import deque
from contextvars import ContextVar
from datetime import date, datetime, UTC
from pathlib import Path
from time import time as _time
from typing import Any, Awaitable, Callable

from fastapi import HTTPException
from pydantic import BaseModel, Field

import src.cache.sqlite_cache as cache_module
from src.config import settings
from src.core.distance import filter_viable_hubs
from src.core.graph import build_combined_routes
from src.core.models import City, RouteOption, TripSegment
from src.scrapers import (
    BlaBlaCarScraper,
    BusBudScraper,
    BuserScraper,
    BusonScraper,
    ClickBusScraper,
    DeOnibusScraper,
    FlixBusScraper,
    QueroPassagemScraper,
)
# Item 17: builders de referência de booking URL (a FONTE UNICA — o que
# cada fonte exporta; ver src/utils/booking_urls.py).
from src.scrapers.blablacar import build_blablacar_url
from src.scrapers.clickbus import build_clickbus_url
from src.scrapers.deonibus import build_deonibus_url
from src.scrapers.flixbus import build_flixbus_url
from src.utils.booking_urls import build_buser_url, build_queropassagem_url

# Facade do item 20: backend/main.py é o módulo que a suíte importa e
# patcheia; nomes patcháveis resolvem por ele em tempo de chamada
# (ver docstring do módulo).
import backend.main as main

# MESMO project_root do main (o módulo agora vive em backend/):
project_root = Path(__file__).resolve().parent.parent

# Logger com o nome do módulo antigo (main): logs e caplog intactos.
logger = logging.getLogger("backend.main")

# Semaphore to limit concurrent browser instances (critical on Windows with multiple Playwright/Camoufox)
_BROWSER_SEMAPHORE = asyncio.Semaphore(2)  # Max 2 concurrent browser operations

# Teto da fase de HUBS (escalas) de UMA perna de busca: estourar NÃO zera o
# resultado — os hubs já finalizados seguem no resultado (parcial honrado) e
# só os pendentes são cancelados. Item 3: antes era 60s hardcoded e o estouro
# jogava fora TUDO ("using direct routes only").
HUB_SEARCH_DEADLINE_S = 60.0

# Cache em memória: chave = (origin_slug, dest_slug, date, providers) -> {"routes": [...], "total": int, "cached_at": timestamp}
# Serve para evitar re-scrapar quando o usuário apenas muda sort/page/filter.
_results_cache: dict[str, dict[str, Any]] = {}
_CACHE_TTL_SECONDS = 300  # 5 minutos (checado na leitura)
_CACHE_MAX_ENTRIES = 256  # bound: acima disso, evict FIFO (ordem de inserção)

# Catálogo único de providers (Q7/BUG-6): nomes aceitos em /api/search e
# instanciadores de cada scraper. Validação de entrada e get_enabled_scrapers
# partem do MESMO dicionário — renomear/alterar provider só aqui.
PROVIDER_CLASSES: dict[str, type] = {
    "clickbus": ClickBusScraper,
    "buser": BuserScraper,
    "flixbus": FlixBusScraper,
    "queropassagem": QueroPassagemScraper,  # BFF ativa (T15): reativada no yaml — GET /search/<JWT>
    "deonibus": DeOnibusScraper,
    "buson": BusonScraper,
    "blablacar": BlaBlaCarScraper,
    "busbud": BusBudScraper,
}
PROVIDER_NAMES: tuple[str, ...] = tuple(PROVIDER_CLASSES)

# Fontes que abrem browser (Playwright/Camoufox) — Q6/PF-1: só estas passam
# pelo _BROWSER_SEMAPHORE. As fontes puras BFF/HTTP (ex.: queropassagem) ganham
# paralelismo total no cache-miss e não empilham na fila dos browsers.
BROWSER_SOURCES: frozenset[str] = frozenset(
    {"clickbus", "buser", "flixbus", "deonibus", "buson", "blablacar", "busbud"}
)

# ======================================================================
# M1 (onda de monitor — "dashboard ao vivo"): ring buffer EM MEMÓRIA das
# buscas FINALIZADAS. POST /api/search e GET /api/search/stream passam
# ambos por _build_search_response, que registra a entrada — o status por
# FONTE sai da MESMA colheita da fase de diretas que emite os partials
# (as linhas de código que já decidem ok/zero/erro/timeout).
#
# Postura LOCAL (mesma filosofia T7): EFÊMERO por design — some no
# restart/reload da API; nada vai a disco (findbus wipe e .gitignore
# intactos; dados de origem/destino/data, nenhum pessoal). O registro é
# 100% ADITIVO: falha no monitor NUNCA quebra a busca (record_search é
# try/except + log, mesmo guarda-chuva da auditoria do stealth).
# ======================================================================
SEARCH_LOG_MAXLEN = 50  # teto do buffer; monkeypatchável via facade (main.py)
_SEARCH_LOG: deque[dict[str, Any]] = deque(maxlen=SEARCH_LOG_MAXLEN)


def record_search(entry: dict[str, Any]) -> None:
    """M1: registra UMA busca finalizada no ring buffer (a mais nova entra;
    a mais antiga some ao passar de SEARCH_LOG_MAXLEN).

    Nunca levanta: o monitor é observacional (mesma postura de
    ``RotationAudit.record`` — falha vira log, não exceção); a busca segue
    mesmo se o registro falhar.
    """
    try:
        _SEARCH_LOG.append(entry)
        logger.debug(
            "[SearchLog] registrada busca %s -> %s em %s (n_total=%d, erro=%s, cache_hit=%s)",
            entry.get("origin"), entry.get("destination"),
            entry.get("date"), entry.get("n_total", 0),
            bool(entry.get("erro")), bool(entry.get("cache_hit")),
        )
    except Exception:
        # Guarda-chuva do monitor (não é except vazio — LOGA e para por aí):
        # a falha NUNCA propaga para a busca (contrato M1).
        logger.warning("[SearchLog] falha ao registrar a busca — buffer preservado", exc_info=True)


def search_log() -> list[dict[str, Any]]:
    """M1: cópia do buffer, MAIS NOVO para o mais antigo (a ordem que
    GET /api/searches devolve). Vazio (efêmero — some no restart, ou zero
    buscas desde o reload) → [] honesto."""
    return list(reversed(_SEARCH_LOG))


# M1: sink por-TASK da busca em curso. _build_search_response cria o dict
# da perna de ida e SETA o ContextVar ANTES da chamada ao _execute_search;
# o _execute_search REAL lê na entrada e preenche por_fonte/cache_hit.
# None = sem monitor: a perna de VOLTA, o fan-out de calendário
# (_fanout_day_searches, que nunca seta sink) e a suíte que troca
# main._execute_search por um fake rodam sem custo — a entrada sai honesta
# com por_fonte [] (degradação, não erro). ContextVar (per-task): buscas
# concorrentes não se contaminam; uvicorn roda 1 event loop e o registro
# acontece só em contexto async.
_ACTIVE_SINK: ContextVar[dict[str, Any] | None] = ContextVar(
    "findbus_active_search_sink", default=None
)


def _cache_key(origin_name: str, dest_name: str, travel_date: str, providers_filter=None,
                passengers: int = 1) -> str:
    """Gera chave canônica para cache, incluindo filtro de providers.

    T10 (aditivo): com ``passengers > 1`` entra o sufixo ``_p{N}`` logo após a
    data — a chave default (1 passageiro) continua byte-idêntica à antiga,
    então linhas/entradas antigas do cache seguem válidas e buscas de 1 pax
    continuam acertando o que já estava em cache.
    """
    def slugify(name: str) -> str:
        return name.lower().strip().replace(" ", "-")
    providers_str = "|".join(sorted(providers_filter)) if providers_filter else "all"
    pax_str = f"_p{passengers}" if passengers > 1 else ""
    return f"{slugify(origin_name)}|{slugify(dest_name)}|{travel_date}{pax_str}|{providers_str}"


def _get_cached(key: str) -> dict[str, Any] | None:
    """Retorna resultado em cache se ainda válido (TTL); remove entrada expirada."""
    entry = _results_cache.get(key)
    if not entry:
        return None
    # main._CACHE_TTL_SECONDS (facade): a suíte patcheia o valor em backend.main
    if _time() - entry["cached_at"] > main._CACHE_TTL_SECONDS:
        _results_cache.pop(key, None)
        return None
    return entry


def _set_cache(key: str, data: dict[str, Any]) -> None:
    """Armazena resultado no cache, evictando os mais antigos se passar do bound.

    Evicção FIFO: a ordem do dict é a de inserção, então o primeiro inserido
    sai primeiro; atualizar uma chave existente não mexe na fila.
    """
    _results_cache[key] = {**data, "cached_at": _time()}
    # dict de inserção ordenada: o primeiro inserido é o mais velho (FIFO).
    # (dict.popitem() é LIFO — por isso se busca a chave mais antiga explicitamente.)
    # main._CACHE_MAX_ENTRIES (facade): a suíte lê/patcheia em backend.main
    while len(_results_cache) > main._CACHE_MAX_ENTRIES:
        oldest_key = next(iter(_results_cache))
        del _results_cache[oldest_key]


class SearchRequest(BaseModel):
    origin: str
    destination: str
    date: str
    return_date: str | None = None
    providers: list[str] | None = None  # Filtro opcional de provedores
    # T10: passageiros da busca (1..9; default 1 = comportamento antigo
    # exato — a chave de cache só muda, aditivamente, com >1). Repassado
    # às BFFs que aceitam o parâmetro (buson/busbud/deonibus/flixbus);
    # as demais fontes seguem buscando para 1 passageiro.
    passengers: int = Field(1, ge=1, le=9)


async def safe_search(scraper, origin_city, dest_city, travel_date,
                      timeout: float | None = None, retries: int | None = None) -> list[TripSegment]:
    """Runs scraper with timeout + retries.
    Retries avoid transient network hiccups and give Playwright a chance to load slow sites.
    Uses a semaphore to limit concurrent browser instances (critical on Windows).

    ``timeout``/``retries`` (quando None) vêm de ``settings.scraping``
    (``timeout_seconds``/``retry_count``) — BE-2: editar o yaml muda de
    verdade a latência de /api/search (antes eram 45/2 hardcoded e o yaml
    enganava).

    Usa o método público ``search`` (com cache) em vez do ``_search`` cru:
    trechos já raspados ficam em data/scraper_cache.db (TTL em
    ``settings.scraping.cache_ttl_hours``) e a busca NÃO toca a rede quando
    há entrada válida — é assim que o e2e offline do CI (seed do cache)
    funciona. Cache vazio/expirado segue o caminho original (scrape).
    """
    import inspect
    if timeout is None:
        timeout = float(settings.scraping.timeout_seconds)
    if retries is None:
        retries = int(settings.scraping.retry_count)
    logger.debug("safe_search: starting %s for %s -> %s", scraper.source_name, origin_city.name, dest_city.name)
    # date_obj é constante dentro do loop — definido antes para o lambda da
    # branch sync não capturar variável de loop (B023)
    date_obj = travel_date if isinstance(travel_date, datetime) else datetime.combine(travel_date, datetime.min.time())
    # Q6/PF-1: só fontes de browser (Playwright/Camoufox) disputam o
    # _BROWSER_SEMAPHORE — fontes puras BFF/HTTP rodam em paralelo total,
    # sem empilhar na fila dos browsers.
    semaphore = _BROWSER_SEMAPHORE if scraper.source_name in BROWSER_SOURCES else contextlib.nullcontext()
    for attempt in range(1, retries + 2):  # 1 initial + retries retries
        try:
            # ``search`` é sempre um coroutine (herdado de BaseScraper); a
            # branch sync abaixo é legado para um scraper síncrono hipotético.
            coro = scraper.search(origin_city, dest_city, date_obj)
            if inspect.iscoroutine(coro):
                async with semaphore:
                    logger.debug("safe_search: %s acquired semaphore, running...", scraper.source_name)
                    result = await asyncio.wait_for(coro, timeout=timeout)
                    logger.debug("safe_search: %s returned %d trips", scraper.source_name, len(result))
                    return result
            async with semaphore:
                logger.debug("safe_search: %s acquired semaphore (sync), running...", scraper.source_name)
                result = await asyncio.wait_for(
                    asyncio.to_thread(lambda: scraper.search(origin_city, dest_city, date_obj)),
                    timeout=timeout,
                )
                logger.debug("safe_search: %s returned %d trips (sync)", scraper.source_name, len(result))
                return result
        except TimeoutError:
            if attempt <= retries:
                logger.warning("safe_search: retry %d/%d — %s timed out for %s -> %s", attempt, retries, scraper.source_name, origin_city.name, dest_city.name)
                continue
            logger.error("safe_search: %s exhausted retries (timeout) for %s -> %s", scraper.source_name, origin_city.name, dest_city.name)
            return []
        except Exception as e:
            err_msg = str(e)
            if "429" in err_msg or "anti-bot" in err_msg.lower():
                logger.warning("safe_search: %s blocked (anti-bot/429) for %s -> %s", scraper.source_name, origin_city.name, dest_city.name)
                return []
            if attempt <= retries:
                logger.warning("safe_search: retry %d/%d — %s error for %s -> %s: %.200s", attempt, retries, scraper.source_name, origin_city.name, dest_city.name, err_msg)
                continue
            logger.error("safe_search: %s failed for %s -> %s: %s: %.200s", scraper.source_name, origin_city.name, dest_city.name, type(e).__name__, err_msg)
            return []
    return []


def filter_valid_trips(trips: list[TripSegment], min_price: float = 10.0) -> list[TripSegment]:
    """Filter out trips with fake/zero prices."""
    valid = [t for t in trips if t.price_brl >= min_price]
    if len(valid) < len(trips):
        logger.info("filter_valid_trips: removed %d invalid trips (price < %.2f)", len(trips) - len(valid), min_price)
    return valid


def _home_url_for(src: str) -> str:
    """Home da operadora (fallback P6: sem deep-link GET estável — o
    chamador cai na home, nunca em URL errada de outra operadora)."""
    if "buser" in src:
        return "https://www.buser.com.br/"
    if "deonibus" in src:
        return "https://deonibus.com/"
    if "flixbus" in src:
        return "https://www.flixbus.com.br/"
    if "blablacar" in src:
        return "https://www.blablacar.com.br/"
    if "queropassagem" in src:
        return "https://www.queropassagem.com.br/"
    if "buson" in src:
        return "https://www.buson.com.br/"
    if "busbud" in src:
        return "https://www.busbud.com/pt/"
    return "https://www.clickbus.com.br/onibus"


def build_real_booking_url(origin: City, destination: City, date_str: str, source: str = "clickbus") -> str:
    """URL de reserva do trecho, NO MESMO padrão que o scraper navega de fato.

    Item 17 (FONTE UNICA): cada operadora tem slugs e query string próprios —
    em vez de manter aqui uma cópia que divergia (ex.: o FlixBus navega em
    ``shop.flixbus.com.br/search``; as cópias antigas haviam divergido p/
    caminhos que redirecionavam p/ home ou davam 404), delegamos pros
    builders que a fonte já exporta:

    - clickbus/flixbus/deonibus: o builder do próprio módulo do scraper
      (``src/scrapers/clickbus.py`` etc. — a referência);
    - blablacar: ``build_blablacar_url`` (a URL real de busca que o BFF SSR
      consulta);
    - buser/queropassagem: builders de ``src/utils/booking_urls.py`` (os
      usados em produção pelas fontes);
    - fonte sem builder (buson/busbud — P6: sem deep-link GET estável) ou
      builder que devolve None (cidade sem o slug do provedor / data
      inparseável): a HOME da operadora (``_home_url_for``) — nunca uma URL
      inventada. O catálogo de cidades traz slug_clickbus/slug_buser/
      slug_flixbus das 5.555 cidades, então o fallback raramente sai.
    """
    src = (source or "").lower()

    # P6: fontes conhecidas SEM deep-link GET → home da operadora.
    if "buson" in src or "busbud" in src:
        return _home_url_for(src)

    try:
        d = date.fromisoformat(date_str)
    except (TypeError, ValueError):
        logger.warning("build_real_booking_url: data inválida '%s' — fallback p/ home da operadora", date_str)
        return _home_url_for(src)

    if "buser" in src:
        return build_buser_url(origin, destination, d)
    if "deonibus" in src:
        return build_deonibus_url(origin, destination, d)
    if "flixbus" in src:
        return build_flixbus_url(origin, destination, d) or _home_url_for(src)
    if "blablacar" in src:
        return build_blablacar_url(origin, destination, d)
    if "queropassagem" in src:
        return build_queropassagem_url(origin, destination, d)

    # ClickBus (default): a URL que o scraper navega de fato (slug_clickbus +
    # ?departureDate) — sem o slug, home.
    return build_clickbus_url(origin, destination, d) or _home_url_for(src)


def get_enabled_scrapers(providers_filter=None) -> list[tuple[str, object]]:
    """Scrapers habilitados na config (src/config.yaml), opcionalmente filtrados por nome.

    Q7/BUG-6: o filtro é normalizado (lower/strip) aqui e no endpoint, então
    "ClickBus" e "clickbus" produzem exatamente o mesmo conjunto.
    """
    if providers_filter:
        providers_filter = {p.strip().lower() for p in providers_filter}
    else:
        providers_filter = None
    enabled = []
    for name, scraper_cls in PROVIDER_CLASSES.items():
        src_cfg = getattr(getattr(settings, "sources", None), name, None)
        if src_cfg and src_cfg.enabled:
            # Se providers_filter estiver definido, só inclui os solicitados
            if providers_filter is None or name in providers_filter:
                enabled.append((name, scraper_cls()))
    return enabled


def _sort_routes(routes: list[dict[str, Any]], sort: str) -> None:
    """Ordena rotas in place pelo critério.

    Critério desconhecido (inclusive o vazio) cai para o default: preço ascendente.
    Usado nos DOIS caminhos de cache (HIT e MISS) — P07.
    """
    if sort == "price_desc":
        routes.sort(key=lambda r: r["price_brl"], reverse=True)
    elif sort == "duration":
        routes.sort(key=lambda r: r["duration_minutes"])
    elif sort == "departure":
        routes.sort(key=lambda r: r["departure"])
    elif sort == "departure_desc":
        routes.sort(key=lambda r: r["departure"], reverse=True)
    elif sort == "savings":
        routes.sort(key=lambda r: (r.get("savings_brl") or 0), reverse=True)
    else:
        routes.sort(key=lambda r: r["price_brl"])  # "price" (default) e critérios desconhecidos


def _route_providers(route: dict[str, Any]) -> list[str]:
    """Providers envolvidos em uma rota: ``source`` direto ou "a / b" (escalas)."""
    source = (route.get("source") or "").lower()
    return [p for p in (part.strip() for part in source.split("/")) if p]


# T12: divergência de preço entre fornecedores da MESMA (empresa, partida,
# chegada) acima de 5% do menor preço deixa a fusão de deixar de ser
# silenciosa: a rota vencedora carrega o bloco aditivo ``price_conflict``.
PRICE_CONFLICT_THRESHOLD = 0.05

# BE-4: chaves contratuais de uma rota na resposta de /api/search (shape
# idêntica nos caminhos HIT e MISS). O raw do cache carrega extras internos
# (origin_city/destination_city); no HIT eles são projetados para FORA
# (e a rota é copiada, pois _dedupe/_mark_best_price mutam in place —
# poluir o 'raw' do cache é o que se evita).
# T3/contrato (aditivo): campos do trecho que o modelo TripSegment carrega
# com default (bus_type/stops/amenities/terminal/original_price_brl) agora
# SAEM na rota — onde a fonte não tem o dado, None/[] (nunca chave ausente).
_ROUTE_CONTRACT_KEYS: frozenset[str] = frozenset({
    "type", "is_direct", "is_hub", "origin", "destination",
    "departure", "arrival", "duration_minutes", "price_brl",
    "bus_company", "source", "booking_url",
    "legs", "connection", "savings_brl", "savings_pct",
    "direct_reference_price",
    "bus_type", "stops", "amenities", "terminal", "original_price_brl",
    "price_conflict",
})


def _route_contract_shape(route: dict[str, Any]) -> dict[str, Any]:
    """Projeta o shape contratual (BE-4): só chaves de _ROUTE_CONTRACT_KEYS,
    em cópia — nunca devolve o dict do raw do cache."""
    return {k: v for k, v in route.items() if k in _ROUTE_CONTRACT_KEYS}


def _dedupe_routes(routes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Funde rotas com a mesma (empresa+partida+chegada) de providers diferentes — P35 + T12.

    Mantém a mais barata por chave (preço igual → a primeira) e adiciona
    ``also_providers``: lista dos providers que ofereceram a rota no grupo
    (lista vazia quando a rota é única).

    T12: a chave NÃO carrega mais o preço — (empresa, partida, chegada) com
    preços DIVERGENTES acima de PRICE_CONFLICT_THRESHOLD (5% do menor) já
    não funde em silêncio: a vencedora ganha o bloco aditivo
    ``price_conflict`` (ver _mark_price_conflict). Divergência dentro do
    threshold continua com a fusão simples de sempre.
    """
    winners: dict[tuple, dict[str, Any]] = {}
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for route in routes:
        key = (
            (route.get("bus_company") or "").lower(),
            route["departure"],
            route["arrival"],
        )
        existing = winners.get(key)
        if existing is None:
            winners[key] = route
            groups[key] = [route]
        else:
            if route["price_brl"] < existing["price_brl"]:
                winners[key] = route
            groups[key].append(route)

    deduped: list[dict[str, Any]] = []
    for key, winner in winners.items():
        group = groups[key]
        providers: list[str] = []
        seen: set[str] = set()
        for route in group:
            for provider in _route_providers(route):
                if provider not in seen:
                    seen.add(provider)
                    providers.append(provider)
        winner["also_providers"] = providers if len(providers) > 1 else []
        _mark_price_conflict(winner, group)
        deduped.append(winner)
    return deduped


def _mark_price_conflict(winner: dict[str, Any], group: list[dict[str, Any]]) -> None:
    """T12: marca o bloco aditivo ``price_conflict`` quando os fornecedores
    divergem ACIMA do threshold — a fusão P35 deixa de ser silenciosa.

    Grupo com 1 rota ou preços dentro de PRICE_CONFLICT_THRESHOLD: nada é
    marcado (contrato antigo intacto). Com divergência:

    ``winner["price_conflict"] = {
        "price_conflict": True,
        "preco_min": menor preço do grupo,
        "preco_max": maior preço do grupo,
        "por_fornecedor": {fornecedor: menor preço dele no grupo},
    }``

    O bloco é puramente aditivo — quem ignora a chave vê a rota antiga
    (vencedora = a mais barata, como no P35).
    """
    if len(group) < 2:
        return
    min_price = min(r["price_brl"] for r in group)
    max_price = max(r["price_brl"] for r in group)
    if min_price > 0 and (max_price - min_price) / min_price <= PRICE_CONFLICT_THRESHOLD:
        return
    per_provider: dict[str, float] = {}
    for route in group:
        name = (route.get("source") or "").strip() or "desconhecida"
        price = float(route["price_brl"])
        if name not in per_provider or price < per_provider[name]:
            per_provider[name] = price
    winner["price_conflict"] = {
        "price_conflict": True,
        "preco_min": min_price,
        "preco_max": max_price,
        "por_fornecedor": per_provider,
    }


def _mark_best_price(routes: list[dict[str, Any]]) -> None:
    """Marca as rotas mais baratas (mínimo global, independente do sort)."""
    if not routes:
        return
    cheapest = min(r["price_brl"] for r in routes)
    for r in routes:
        r["is_best_price"] = r["price_brl"] == cheapest


def _finalize_routes(
    routes: list[dict[str, Any]],
    filter_company: str | None,
    sort: str,
) -> list[dict[str, Any]]:
    """Pipeline final de uma perna (usado nos caminhos HIT e MISS do cache):
    filtro de empresa → dedupe P35 → sort (P07) → best price."""
    if filter_company:
        fc_lower = filter_company.strip().lower()
        routes = [
            r for r in routes
            if fc_lower in (r.get("bus_company") or "").lower() or fc_lower in (r.get("source") or "").lower()
        ]
    deduped = _dedupe_routes(routes)
    _sort_routes(deduped, sort)
    _mark_best_price(deduped)
    return deduped


def _hub_legs_in_cache(hub: City, origin: City, dest: City, travel_date: date, keyer,
                       sources: list[str] | None = None) -> bool:
    """PF-2/Q5: as pernas O->H e H->D do hub têm entradas válidas no cache
    SQLite (qualquer fonte)? Perna quente = safe_search vira cache hit —
    sem rede e sem slot de pacer.

    BE-5: quando o filtro de providers está ativo, ``sources`` restringe a
    checagem às fontes efetivamente habilitadas — perna fresca em fonte FORA
    do filtro não conta como quente (o re-run sairia de novo para a rede).
    """
    leg1 = keyer._cache_key(origin, hub, travel_date)
    leg2 = keyer._cache_key(hub, dest, travel_date)
    return (
        cache_module.cache.has_fresh_entries(*leg1, sources=sources)
        and cache_module.cache.has_fresh_entries(*leg2, sources=sources)
    )


def _pick_hubs(hubs: list[City], origin: City, dest: City, travel_date: date, keyer,
               sources: list[str] | None = None) -> list[City]:
    """PF-2/Q5: limita o fan-out de hubs quando as pernas estão frias no cache.

    Com cache frio, cada hub custa 2 x N safe_searchs; com 4 hubs a 8ª busca
    da mesma fonte dispara a pausa de café do pacer (2-5 min) dentro do teto
    de 60s da fase de hubs e TODAS as rotas combinadas são descartadas
    ("using direct routes only"). Regra: se NENHUM hub tiver as duas pernas
    quentes, usa só os 2 hubs mais próximos (ordenados por score em
    ``filter_viable_hubs``); senão, mantém até 4.
    """
    if len(hubs) <= 2 or keyer is None:
        logger.info("[Search] hub fan-out: %d hub(s) — sem limitação", len(hubs))
        return hubs
    warm = [h for h in hubs if _hub_legs_in_cache(h, origin, dest, travel_date, keyer, sources)]
    limit = len(hubs) if warm else 2
    if warm:
        logger.info("[Search] hub fan-out: %d hub(s) com pernas no cache -> mantendo %d hub(s)", len(warm), len(hubs))
    else:
        logger.info("[Search] hub fan-out: nenhum hub com pernas no cache -> limitando a %d hub(s)", limit)
    return hubs[:limit]


def _direct_booking_url(trip: TripSegment, date_str: str) -> str:
    """URL de reserva de um trecho direto (reconstrói quando o scraper devolve
    URL local/intermediária) — mesma regra nos eventos partial do streaming
    e na resposta final."""
    b_url = trip.booking_url
    if (
        not b_url
        or b_url.startswith("http://127.0.0.1")
        or b_url.startswith("http://localhost")
        or "/busca?" in b_url
        or "/autocarro/" in b_url
    ):
        b_url = build_real_booking_url(
            trip.origin_city, trip.destination_city,
            date_str, trip.source or trip.bus_company
        )
    return b_url


def _format_direct_trips(trips: list[TripSegment], date_str: str) -> list[dict[str, Any]]:
    """Formato contratual das rotas diretas (idêntico ao shape do /api/search).

    ST-1: extraído do passo 4 do _execute_search para que os eventos
    ``partial`` do streaming reaproveitem o MESMO formatter — sem duplicar
    a lógica de formatação.
    """
    formatted: list[dict[str, Any]] = []
    for trip in trips:
        formatted.append({
            "type": "direct",
            "is_direct": True,
            "is_hub": False,
            "origin": trip.origin_city.name,
            "destination": trip.destination_city.name,
            "departure": trip.departure.isoformat(),
            "arrival": trip.arrival.isoformat(),
            "duration_minutes": trip.duration_minutes,
            "price_brl": trip.price_brl,
            "bus_company": trip.bus_company,
            "source": trip.source,
            "booking_url": _direct_booking_url(trip, date_str),
            # T3/contrato: dados do trecho já pagos pelas BFFs (aditivo —
            # defaults vazios/None quando a fonte não traz o dado):
            "bus_type": trip.bus_type,
            "stops": trip.stops,
            "amenities": trip.amenities,
            "terminal": trip.terminal,
            "original_price_brl": trip.original_price_brl,
        })
    return formatted


async def _execute_search(
    origin_city: City,
    dest_city: City,
    date_str: str,
    travel_date: date,
    sort: str,
    providers_filter: list[str] | None,
    filter_company: str | None,
    on_direct_source_done: Callable[[str, list[dict[str, Any]]], Awaitable[None]] | None = None,
    passengers: int = 1,
    hub_deadline_s: float = HUB_SEARCH_DEADLINE_S,
    deadline_s: float | None = None,
) -> list[dict[str, Any]]:
    """Busca de UMA perna (ida ou volta): cache válido ou scrape + formatação.

    Devolve a lista COMPLETA de rotas (dedupe + filtro + sort + best price),
    sem paginação — o endpoint é quem pagina.

    ST-1: ``on_direct_source_done`` (opcional) é chamado à medida que cada
    fonte da fase de diretas completa, com (nome, rotas diretas formatadas
    daquela fonte) — o streaming /api/search/stream usa isso para os eventos
    ``partial``. Com None (POST /api/search) o comportamento é inalterado.

    T10: ``passengers`` (>1) separa a chave de cache (sufixo aditivo _p{N})
    e define ``scraper.passengers`` nas instâncias — as BFFs que aceitam o
    parâmetro (buson/busbud/deonibus/flixbus) buscam para esse total.

    ``hub_deadline_s``: teto da fase de hubs de ESTA perna. No estouro os
    hubs finalizados seguem no resultado (parcial honrado — item 3); o valor
    vem do caller (o combo ida&volta repassa o restante do orçamento global
    único, item 4).

    ``deadline_s`` (item 4): orçamento TOTAL de ESTA perna (diretas + hubs)
    repassado pelo caller — sempre clamped pelo prazo GLOBAL (nunca acima),
    mesma filosofia do CALENDAR_FANOUT_DEADLINE_S do T8/P3. A fase de
    diretas usa esse total e a fase de hubs só consome o RESTANTE (a
    economia de uma fase não é "devolvida" à outra — o teto é uma garantia
    de pior caso, não um alvo). ``None`` mantém o prazo global
    (busca de perna única / combo sem caller, comportamento inalterado).
    """
    cache_key = _cache_key(origin_city.name, dest_city.name, date_str, providers_filter, passengers)
    # M1: sink do monitor (ler ANTES do branch de HIT — o HIT marca
    # cache_hit=true e devolve com por_fonte [] — nenhuma operadora chamada).
    sink = _ACTIVE_SINK.get()
    cached = _get_cached(cache_key)
    if cached and (cached.get("raw_routes") or cached.get("combined_routes_raw")):
        # BE-4: CÓPIA projetada no shape contratual — o raw carrega chaves
        # extras (origin_city/destination_city/bus_type) e o _finalize_routes
        # muta in place; devolvê-las por referência deixava o HIT com JSON
        # diferente do MISS (e poluía o raw).
        all_cached_routes: list[dict[str, Any]] = [
            _route_contract_shape(r)
            for r in (cached.get("raw_routes", []) + cached.get("combined_routes_raw", []))
        ]
        # Re-aplicar filtro de providers (defensivo — a chave já o inclui).
        # Q1/BUG-1: checar por perna, não por token — rota combinada tem
        # source "a / b" e a comparação direta descartaria a rota inteira
        # mesmo quando todas as pernas pertencem a providers solicitados.
        if providers_filter:
            allowed = {p.strip().lower() for p in providers_filter}
            all_cached_routes = [
                r for r in all_cached_routes
                if any(p in allowed for p in _route_providers(r))
            ]
        routes = _finalize_routes(all_cached_routes, filter_company, sort)
        logger.info("[Cache HIT] %d routes re-sorted from cache (no scraping)", len(routes))
        if sink is not None:
            # M1: o HIT não chama NENHUMA operadora — a entrada do monitor
            # sai honesta (cache_hit=true, por_fonte []).
            sink["cache_hit"] = True
        return routes

    logger.info("[Cache MISS] No cached routes for %s, starting scrape...", cache_key)
    logger.info("[Search] %s (%s) -> %s (%s) on %s", origin_city.name, origin_city.state, dest_city.name, dest_city.state, date_str)

    # main.get_enabled_scrapers (facade): a suíte patcheia o nome em backend.main
    enabled_scrapers = main.get_enabled_scrapers(providers_filter)
    logger.info("[Search] Using %d enabled scrapers (providers: %s)", len(enabled_scrapers), providers_filter or "all")
    # T10: passageiros por request — definido na INSTÂNCIA (nova por chamada
    # de get_enabled_scrapers, sem estado global). As BFFs que aceitam o
    # parâmetro repassam no fetch; a chave de cache SQLite já o separa
    # (BaseScraper._cache_key, sufixo _p{N} só com >1).
    for _name, scraper in enabled_scrapers:
        scraper.passengers = passengers

    # M1: estado por FONTE p/ a entrada do monitor (o sink vem do
    # _build_search_response via o ContextVar; sem sink → source_status vazio
    # e os _note_* viram no-ops — a busca nunca paga pelo monitor ausente).
    # Default "timeout" é só placeholder: TODO caminho da colheita marca
    # explicitamente (ok/zero/erro/timeout/pulada) antes de fechar a entrada.
    source_status: dict[str, dict[str, Any]] = {}
    if sink is not None:
        for _n, _s in enabled_scrapers:
            source_status[_n] = {"nome": _n, "status": "timeout", "n_rotas": 0, "duracao_s": None}

    def _note_source(name: str, status: str, n_rotas: int = 0,
                     duracao_s: float | None = None) -> None:
        """M1: atualiza o status de UMA fonte na entrada do monitor (no-op
        sem sink)."""
        _e = source_status.get(name)
        if _e is not None:
            _e["status"] = status
            _e["n_rotas"] = n_rotas
            if duracao_s is not None:
                _e["duracao_s"] = duracao_s

    def _note_sources_pulada(from_index: int) -> None:
        """M1 (modo sequencial): fontes que NUNCA rodaram saem "pulada"
        (estouro do deadline deixa o resto da fila de fora)."""
        for _n, _s in enabled_scrapers[from_index:]:
            _note_source(_n, "pulada")

    # 1. Search direct routes
    all_direct_trips: list[TripSegment] = []

    async def run_direct(name: str, scraper) -> list[TripSegment]:
        logger.debug("[Search] running %s...", name)
        # main.safe_search (facade): a suíte patcheia o nome em backend.main
        result = await main.safe_search(scraper, origin_city, dest_city, travel_date)
        logger.debug("[Search] %s: %d trips", name, len(result))
        return result if isinstance(result, list) else []

    # BE-1: prazo global da fase de diretas (config.scraping.search_deadline_seconds).
    # No estouro, devolve as fontes que já completaram + aviso — a busca nunca
    # passa desse teto (antes, o pior caso patológico era ~405s+ de 6 fontes de
    # browser disputando o semaphore).
    # Item 4 (combo ida&volta): quando o caller repassa ``deadline_s`` (o
    # RESTANTE do orçamento único do combo), ele é o teto TOTAL da perna —
    # clamped pelo prazo GLOBAL (nunca acima), mesma filosofia do
    # CALENDAR_FANOUT_DEADLINE_S do T8/P3. A fase de diretas usa esse total
    # e a fase de hubs só consome o RESTANTE (``leg_budget`` - direto); a
    # economia de uma fase não vira extra para a outra (o teto é garantia de
    # pior caso, não alvo).
    leg_budget: float | None = None
    if deadline_s is not None:
        deadline_s = min(float(deadline_s), settings.scraping.search_deadline_seconds)
        leg_budget = float(deadline_s)
    else:
        deadline_s = settings.scraping.search_deadline_seconds
    leg_start = _time()

    if settings.scraping.parallel_sources:
        # Q6/PF-1: cache-miss roda as fontes em paralelo. asyncio.wait (e não
        # gather) para que o prazo global devolva o que JÁ voltou.
        direct_tasks = [asyncio.create_task(run_direct(n, s)) for n, s in enabled_scrapers]
        task_names = {id(t): n for t, (n, _scr) in zip(direct_tasks, enabled_scrapers, strict=True)}
        if on_direct_source_done is not None:
            # ST-1 (streaming): a cada fonte que completa (FIRST_COMPLETED sob
            # o prazo global), emite o lote dela; no estouro, o que já voltou
            # segue no resultado — mesmas semânticas do caminho do POST.
            collected: dict[asyncio.Task, list[TripSegment]] = {}
            pending = set(direct_tasks)
            deadline_ts = _time() + deadline_s
            while pending:
                remaining = deadline_ts - _time()
                if remaining <= 0:
                    break
                finished, pending = await asyncio.wait(
                    pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
                )
                for t in finished:
                    _dur_s = round(_time() - leg_start, 2)
                    try:
                        res = t.result()
                    except Exception:
                        logger.exception("[Search] source task failed (streaming mode); skipping it")
                        # M1: a fonte LANÇOU na colheita — pulada do resultado
                        # (como antes) e marcada "erro" no monitor.
                        _note_source(task_names[id(t)], "erro", duracao_s=_dur_s)
                        continue
                    collected[t] = res if isinstance(res, list) else []
                    # lote parcial: só os trechos válidos, no shape contratual
                    _lot = _format_direct_trips(filter_valid_trips(collected[t]), date_str)
                    # M1: o MESMO n que o partial emite — "ok" só com >=1
                    # trecho válido (o MESMO zero do partial "routes": []).
                    _note_source(task_names[id(t)], "ok" if _lot else "zero", len(_lot), _dur_s)
                    await on_direct_source_done(task_names[id(t)], _lot)
            if pending:
                for t in pending:
                    t.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                # M1: estourou o deadline global — cada fonte CANCELADA sai
                # "timeout" (rodou, mas não completou no orçamento).
                _timeout_s = round(_time() - leg_start, 2)
                for t in pending:
                    _note_source(task_names[id(t)], "timeout", duracao_s=_timeout_s)
                logger.warning(
                    "[Search] direct phase hit the %ss global deadline; using %d/%d source(s) that completed",
                    deadline_s, len(direct_tasks) - len(pending), len(direct_tasks),
                )
            for t in direct_tasks:
                if t.cancelled() or t not in collected:
                    continue
                all_direct_trips.extend(collected[t])
        else:
            if direct_tasks:
                _, pending = await asyncio.wait(direct_tasks, timeout=deadline_s)
                if pending:
                    for t in pending:
                        t.cancel()
                    # Propaga o cancelamento antes de ler os resultados: t.cancel()
                    # só AGENDA o passo de cancel no event loop — sem este await,
                    # t.cancelled() segue False nas fontes pendentes e o
                    # t.result() logo abaixo levanta InvalidStateError, virando o
                    # log falso de "source task failed" (a fonte só estourou o
                    # prazo; não falhou).
                    await asyncio.gather(*pending, return_exceptions=True)
                    _timeout_s = round(_time() - leg_start, 2)
                    for t in pending:
                        _note_source(task_names[id(t)], "timeout", duracao_s=_timeout_s)
                    logger.warning(
                        "[Search] direct phase hit the %ss global deadline; using %d/%d source(s) that completed",
                        deadline_s, len(direct_tasks) - len(pending), len(direct_tasks),
                    )
            for t in direct_tasks:
                if t.cancelled():
                    continue
                _dur_s = round(_time() - leg_start, 2)
                try:
                    res = t.result()
                except Exception:
                    logger.exception("[Search] source task failed (deadline mode); skipping it")
                    _note_source(task_names[id(t)], "erro", duracao_s=_dur_s)
                    continue
                if source_status:
                    # M1 (só com monitor — a fase paralela SEM streaming não
                    # emite partial, então o lote sai daqui): mesmo n do
                    # formatter da fase de diretas.
                    _lot = _format_direct_trips(filter_valid_trips(res if isinstance(res, list) else []), date_str)
                    _note_source(task_names[id(t)], "ok" if _lot else "zero", len(_lot), _dur_s)
                all_direct_trips.extend(res if isinstance(res, list) else [])
    else:
        # Q6/PF-1: rollback flag — sequencial, como era antes (evita
        # concorrência de Playwright no Windows). O prazo global vale aqui.
        deadline_ts = _time() + deadline_s
        for _idx, (name, scraper) in enumerate(enabled_scrapers):
            remaining = deadline_ts - _time()
            if remaining <= 0:
                logger.warning("[Search] direct phase exhausted the %ss global deadline; remaining source(s) skipped", deadline_s)
                _note_sources_pulada(_idx)
                break
            try:
                t_src = _time()
                res = await asyncio.wait_for(run_direct(name, scraper), timeout=remaining)
            except TimeoutError:
                logger.warning("[Search] direct phase exhausted the %ss global deadline mid-source; remaining source(s) skipped", deadline_s)
                # M1: a fonte ATUAL estourou o deadline ("timeout"); as
                # seguintes NUNCA rodaram ("pulada").
                # duracao_s é POR FONTE (desde o start dela, não do leg_start —
                # no modo sequencial o tempo é cumulativo, e o monitor precisa
                # diagnosticar "qual provedor é lento").
                _note_source(name, "timeout", duracao_s=round(_time() - t_src, 2))
                _note_sources_pulada(_idx + 1)
                break
            _res_list = res if isinstance(res, list) else []
            all_direct_trips.extend(_res_list)
            if on_direct_source_done is not None or source_status:
                # ST-1: no modo sequencial a fonte completa uma a uma — o
                # partial sai no mesmo instante em que a resposta final usa o
                # lote (mesmo filtro/formatter da fase paralela).
                _lot = _format_direct_trips(filter_valid_trips(_res_list), date_str)
                # M1: status da fonte no monitor (no-op sem sink/partial).
                # duracao_s por FONTE (desde t_src), não cumulativa p/ leg_start.
                _note_source(name, "ok" if _lot else "zero", len(_lot), round(_time() - t_src, 2))
                if on_direct_source_done is not None:
                    await on_direct_source_done(name, _lot)
    # M1: fim da fase de diretas — fecha a entrada do monitor na ordem
    # determinística de get_enabled_scrapers. Hubs contam no n_total (pós-
    # dedupe, no _build_search_response), NÂO no por_fonte — a entrada só
    # cobre a fase de diretas (contrato do painel "achei 1, os outros
    # falharam?").
    if sink is not None:
        sink["por_fonte"] = [source_status[name] for name, _s in enabled_scrapers]

    # Filter invalid trips
    all_direct_trips = filter_valid_trips(all_direct_trips)
    logger.debug("[Search] %d valid direct trips after filter", len(all_direct_trips))

    # Sort by price (ordem estável p/ escolha do hub e do direct_cheapest)
    all_direct_trips.sort(key=lambda t: t.price_brl)

    # 2. Find viable hubs
    hub_candidates = main.city_repo.get_hub_cities()
    hubs = filter_viable_hubs(origin_city, dest_city, hub_candidates)

    # Limit hub search if we already have enough direct routes
    if len(all_direct_trips) >= 15:
        hubs = hubs[:1]  # Only check top hub if we have enough direct options
    logger.info("[Search] Found %d viable hubs: %s", len(hubs), [h.name for h in hubs])

    # PF-2/Q5: fan-out limitado a 2 hubs quando as pernas estão frias no cache
    # BE-5: com filtro de providers ativo, a checagem 'quente' restringe às
    # fontes efetivamente habilitadas (perna fresca em fonte fora do filtro
    # não conta — o re-run sairia para a rede).
    keyer = enabled_scrapers[0][1] if enabled_scrapers else None
    active_sources = [n for n, _ in enabled_scrapers] if providers_filter else None
    # main._pick_hubs (facade): a suíte patcheia o nome em backend.main
    hubs = main._pick_hubs(hubs, origin_city, dest_city, travel_date, keyer, active_sources)

    # Item 4 (combo): quando o caller repassou um orçamento total p/ a perna
    # (leg_budget != None — o combo ida&volta), a fase de hubs consome o
    # RESTANTE desse orçamento: min(teto próprio de hub, leg_budget - direto).
    # Busca de perna única (2027-01, fix do 500 do dev): o teto GLOBAL
    # (search_deadline_seconds) também vale p/ a fase de hubs — o pior caso
    # era 240s (diretas) + 60s (hubs) = 300s, estourando o guard de 5min do
    # webapp na raça; agora a busca INTEIRA respeita o teto global (mesma
    # filosofia P3/T8: teto próprio nunca acima do global).
    # ``leg_budget`` (e não deadline_s) é a flag: deadline_s já foi
    # reatribuído aos dois caminhos acima.
    if leg_budget is not None:
        hub_deadline_s = min(
            hub_deadline_s, max(leg_budget - (_time() - leg_start), 0.0),
        )
    else:
        hub_deadline_s = min(
            hub_deadline_s, max(deadline_s - (_time() - leg_start), 0.0),
        )

    # 3. Search hub routes with global timeout
    all_combined_routes: list[RouteOption] = []
    # task de cada hub -> hub (o nome entra no log de estouro: "qual hub
    # sobrou"). Item 3: no estouro do timeout a fase NÃO zera o resultado
    # (os hubs já finalizados seguem em all_combined_routes, parcial
    # honrado) e só os pendentes são cancelados.
    hub_tasks: dict[asyncio.Task, City] = {}

    async def search_single_hub(hub):
        logger.info("[Hub] Searching via %s", hub.name)
        # Search origin -> hub
        hub_tasks_1 = [asyncio.create_task(main.safe_search(scraper, origin_city, hub, travel_date)) for _, scraper in enabled_scrapers]
        # Search hub -> destination
        hub_tasks_2 = [asyncio.create_task(main.safe_search(scraper, hub, dest_city, travel_date)) for _, scraper in enabled_scrapers]

        results_1, results_2 = await asyncio.gather(
            asyncio.gather(*hub_tasks_1, return_exceptions=True),
            asyncio.gather(*hub_tasks_2, return_exceptions=True)
        )

        hub_trips_1 = []
        for res in results_1:
            if isinstance(res, list):
                hub_trips_1.extend(res)
        hub_trips_1 = filter_valid_trips(hub_trips_1)

        hub_trips_2 = []
        for res in results_2:
            if isinstance(res, list):
                hub_trips_2.extend(res)
        hub_trips_2 = filter_valid_trips(hub_trips_2)

        direct_cheapest = min((t.price_brl for t in all_direct_trips), default=0)
        return build_combined_routes(hub_trips_1, hub_trips_2, hub, direct_cheapest)

    for hub in hubs:
        hub_tasks[asyncio.create_task(search_single_hub(hub))] = hub

    if hub_tasks:
        # asyncio.wait (e não wait_for+gather): no estouro devolve os hubs
        # que JÁ finalizaram em ``finished`` e os pendentes em ``pending``
        # — a fase segue colhendo os finalizados em vez de zerar tudo
        # (item 3: parcial honrado; antes o estouro descartava as escalas).
        _finished, pending = await asyncio.wait(hub_tasks.keys(), timeout=hub_deadline_s)
        if pending:
            for t in pending:
                t.cancel()
            # Propaga o cancelamento ANTES de ler resultados: t.cancel() só
            # AGENDA o passo de cancel no event loop — sem este gather, o hub
            # segue vivo em background (pernas de safe_search ainda rodando).
            await asyncio.gather(*pending, return_exceptions=True)
            # Log de quais hubs sobrou (item 3: "log de quais hubs sobrou").
            left = [hub_tasks[t].name for t in pending]
            logger.warning(
                "[Search] hub phase hit the %ss timeout; %d hub(s) finished, "
                "left pending (cancelled): %s — keeping the finished hub routes",
                hub_deadline_s, len(_finished), left,
            )

    # Colhe os hubs FINALIZADOS (no estouro, os pendentes saíram cancelados
    # e ficam de fora; sem estouro, todos entraram).
    for t in hub_tasks:
        if t.cancelled():
            continue
        try:
            res = t.result()
        except Exception:
            logger.exception("[Search] hub task failed; skipping it")
            continue
        if isinstance(res, list):
            all_combined_routes.extend(res)

    logger.info("[Search] Found %d combined routes via hubs", len(all_combined_routes))

    # 4. Format direct routes (ST-1: formatter compartilhado com o streaming)
    formatted_routes = _format_direct_trips(all_direct_trips, date_str)

    # 5. Format combined routes
    for route in all_combined_routes:
        legs_data = []
        for leg in route.legs:
            leg_url = leg.booking_url
            if (
                not leg_url
                or leg_url.startswith("http://127.0.0.1")
                or leg_url.startswith("http://localhost")
                or "/busca?" in (leg_url or "")
                or "/autocarro/" in (leg_url or "")
            ):
                leg_url = build_real_booking_url(
                    leg.origin_city, leg.destination_city,
                    date_str, leg.source or leg.bus_company
                )

            legs_data.append({
                "origin": leg.origin_city.name,
                "destination": leg.destination_city.name,
                "departure": leg.departure.isoformat(),
                "arrival": leg.arrival.isoformat(),
                "duration_minutes": leg.duration_minutes,
                "price_brl": leg.price_brl,
                "bus_company": leg.bus_company,
                "source": leg.source,
                "booking_url": leg_url,
                # T3/contrato: dados do trecho nas pernas da escala (aditivo)
                "bus_type": leg.bus_type,
                "stops": leg.stops,
                "amenities": leg.amenities,
                "terminal": leg.terminal,
                "original_price_brl": leg.original_price_brl,
            })

        # Fix: Build a direct booking URL from full Origin -> Destination for the main route
        main_url = build_real_booking_url(
            route.legs[0].origin_city, route.legs[-1].destination_city,
            date_str, route.legs[0].source or route.legs[0].bus_company
        )

        connection_data = None
        if route.connection:
            connection_data = {
                "hub_city": route.connection.hub_city.name,
                "arrival_first_leg": route.connection.arrival_first_leg.isoformat(),
                "departure_second_leg": route.connection.departure_second_leg.isoformat(),
                "waiting_minutes": route.connection.waiting_minutes,
            }

        formatted_routes.append({
            "type": "combined",
            "is_direct": False,
            "is_hub": True,
            "origin": route.legs[0].origin_city.name,
            "destination": route.legs[-1].destination_city.name,
            "departure": route.legs[0].departure.isoformat(),
            "arrival": route.legs[-1].arrival.isoformat(),
            "duration_minutes": route.total_duration_minutes,
            "price_brl": route.total_price,
            "bus_company": " / ".join(leg.bus_company for leg in route.legs),
            "source": " / ".join(leg.source for leg in route.legs),
            "booking_url": main_url,
            "legs": legs_data,
            "connection": connection_data,
            "savings_brl": route.savings_brl,
            "savings_pct": route.savings_pct,
            "direct_reference_price": route.direct_reference_price,
        })

    # 6-8. Filtro de empresa + dedupe (P35) + sort (P07) + best price
    routes = _finalize_routes(formatted_routes, filter_company, sort)
    logger.info("[Result] Total routes: %d", len(routes))

    # 9. Cache raw routes for future requests (before sort/pagination)
    raw_routes_for_cache: list[dict[str, Any]] = []
    for trip in all_direct_trips:
        b_url = trip.booking_url
        if (
            not b_url
            or b_url.startswith("http://127.0.0.1")
            or b_url.startswith("http://localhost")
            or "/busca?" in b_url
            or "/autocarro/" in b_url
        ):
            b_url = build_real_booking_url(
                trip.origin_city, trip.destination_city,
                date_str, trip.source
            )
        raw_routes_for_cache.append({
            "type": "direct",
            "is_direct": True,
            "is_hub": False,
            "origin_city": trip.origin_city.name,
            "destination_city": trip.destination_city.name,
            "origin": trip.origin_city.name,
            "destination": trip.destination_city.name,
            "departure": trip.departure.isoformat(),
            "arrival": trip.arrival.isoformat(),
            "duration_minutes": trip.duration_minutes,
            "price_brl": trip.price_brl,
            "bus_company": trip.bus_company,
            "source": trip.source,
            "booking_url": b_url,
            "bus_type": getattr(trip, "bus_type", None),
            # T3/contrato: mesmos campos que a resposta — o HIT projeta o raw
            # para o shape contratual; sem espelhar aqui, HIT e MISS divergiam.
            "stops": getattr(trip, "stops", []),
            "amenities": getattr(trip, "amenities", []),
            "terminal": getattr(trip, "terminal", None),
            "original_price_brl": getattr(trip, "original_price_brl", None),
        })

    for route in all_combined_routes:
        legs_data = []
        for leg in route.legs:
            leg_url = leg.booking_url
            if (
                not leg_url
                or leg_url.startswith("http://127.0.0.1")
                or leg_url.startswith("http://localhost")
                or "/busca?" in (leg_url or "")
                or "/autocarro/" in (leg_url or "")
            ):
                leg_url = build_real_booking_url(
                    leg.origin_city, leg.destination_city,
                    date_str, leg.source or leg.bus_company
                )
            legs_data.append({
                "origin": leg.origin_city.name,
                "destination": leg.destination_city.name,
                "departure": leg.departure.isoformat(),
                "arrival": leg.arrival.isoformat(),
                "duration_minutes": leg.duration_minutes,
                "price_brl": leg.price_brl,
                "bus_company": leg.bus_company,
                "source": leg.source,
                "booking_url": leg_url,
                # T3/contrato: dados do trecho nas pernas da escala (aditivo)
                "bus_type": leg.bus_type,
                "stops": leg.stops,
                "amenities": leg.amenities,
                "terminal": leg.terminal,
                "original_price_brl": leg.original_price_brl,
            })

        main_url = build_real_booking_url(
            route.legs[0].origin_city, route.legs[-1].destination_city,
            date_str, route.legs[0].source or route.legs[0].bus_company
        )

        connection_data = None
        if route.connection:
            connection_data = {
                "hub_city": route.connection.hub_city.name,
                "arrival_first_leg": route.connection.arrival_first_leg.isoformat(),
                "departure_second_leg": route.connection.departure_second_leg.isoformat(),
                "waiting_minutes": route.connection.waiting_minutes,
            }

        raw_routes_for_cache.append({
            "type": "combined",
            "is_direct": False,
            "is_hub": True,
            "origin": route.legs[0].origin_city.name,
            "destination": route.legs[-1].destination_city.name,
            "departure": route.legs[0].departure.isoformat(),
            "arrival": route.legs[-1].arrival.isoformat(),
            "duration_minutes": route.total_duration_minutes,
            "price_brl": route.total_price,
            "bus_company": " / ".join(leg.bus_company for leg in route.legs),
            "source": " / ".join(leg.source for leg in route.legs),
            "booking_url": main_url,
            "legs": legs_data,
            "connection": connection_data,
            "savings_brl": route.savings_brl,
            "savings_pct": route.savings_pct,
            "direct_reference_price": route.direct_reference_price,
        })

    _set_cache(cache_key, {
        "raw_routes": raw_routes_for_cache,
        "combined_routes_raw": [],
    })
    logger.info("[Cache] Stored %d routes for %s", len(raw_routes_for_cache), cache_key)

    return routes


async def _search_return_leg(
    origin_city: City,
    dest_city: City,
    return_date: str | None,
    sort: str,
    providers_filter: list[str] | None,
    filter_company: str | None,
    passengers: int = 1,
    deadline_s: float | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Perna de VOLTA (origem/destino invertidos, data=return_date) — P06.

    Usa o MESMO mecanismo safe_search/scrapers e o MESMO cache por chave da
    busca principal. Qualquer falha — data inválida, scrapers caídos, etc. —
    devolve ( [], 0 ) em vez de propagar erro: o contrato não aceita 500 na
    perna de volta.

    T10: ``passengers`` segue igual à perna da ida (mesmo total na viagem).

    Item 4: ``deadline_s`` (opcional) é o RESTANTE do orçamento único do
    combo ida&volta repassado pelo caller (o _build_search_response); a perna
    de volta NÃO reusa o orçamento que a ida consumiu. ``None`` = prazo
    global próprio (perna de volta fora de combo / chamadas legadas).
    """
    if not return_date:
        return [], 0
    try:
        return_travel_date = datetime.strptime(return_date, "%Y-%m-%d").date()
    except ValueError:
        logger.warning("return_date inválido (%r); ignorando perna de volta", return_date)
        return [], 0
    try:
        # Q3/CR-2: chave canônica da perna — "2026-9-27" e "2026-09-27"
        # caem na MESMA entrada de cache em vez de gerar linha dupla.
        return_date_str = return_travel_date.isoformat()
        # main._execute_search (facade): a suíte patcheia o nome em backend.main
        routes = await main._execute_search(
            dest_city, origin_city, return_date_str, return_travel_date,
            sort, providers_filter, filter_company,
            passengers=passengers,
            deadline_s=deadline_s,
        )
        return routes, len(routes)
    except Exception as exc:
        # Guarda-chuva de contrato (com log): a perna de volta nunca derruba a busca principal
        logger.warning(
            "Perna de volta %s -> %s em %s falhou: %s",
            dest_city.name, origin_city.name, return_date, exc,
        )
        return [], 0


async def _build_search_response(
    origin_name: str,
    destination_name: str,
    date_param: str,
    return_date: str | None,
    providers: list[str] | None,
    page: int,
    page_size: int,
    sort: str,
    filter_company: str | None,
    on_direct_source_done: Callable[[str, list[dict[str, Any]]], Awaitable[None]] | None = None,
    passengers: int = 1,
) -> dict[str, Any]:
    """ST-1: pipeline de busca compartilhado entre POST /api/search e o
    streaming GET /api/search/stream — validações, perna de ida, paginação,
    perna de volta e o dict de resposta EXATAMENTE como o POST devolve.

    - Validação (cidade/data/provider) → dict {"error": ...} (o POST devolve
      como 200; o stream o converte no evento ``error`` — mesmas mensagens).
    - Falhas internas propagam (o POST converte para a mensagem genérica; o
      stream, para o evento ``error``).
    - T10: ``passengers`` (default 1) separa as chaves de cache (sufixo
      aditivo _p{N} só com >1) e é repassado às BFFs que aceitam.
    """
    origin_city = main.city_repo.resolve(origin_name)
    dest_city = main.city_repo.resolve(destination_name)

    if not origin_city:
        erro_msg = f"Cidade de origem não encontrada: {origin_name}. Tente: São Paulo, Rio de Janeiro, Curitiba"
        record_search(_search_log_entry(origin_name, destination_name, date_param, erro=erro_msg))
        return {"error": erro_msg}
    if not dest_city:
        erro_msg = f"Cidade de destino não encontrada: {destination_name}. Tente: São Paulo, Rio de Janeiro, Curitiba"
        record_search(_search_log_entry(origin_name, destination_name, date_param, erro=erro_msg))
        return {"error": erro_msg}

    try:
        travel_date = datetime.strptime(date_param, "%Y-%m-%d").date()
    except ValueError:
        erro_msg = f"Formato de data inválido. Use YYYY-MM-DD: {date_param}"
        record_search(_search_log_entry(origin_name, destination_name, date_param, erro=erro_msg))
        return {"error": erro_msg}
    # Q3/CR-2: chave canônica da busca — "2026-9-20" e "2026-09-20"
    # caem na MESMA entrada de cache em vez de linha dupla + re-scrape.
    date_str = travel_date.isoformat()

    providers_filter: list[str] | None = None
    if providers:
        # Q7/BUG-6: normalização de caixa ("ClickBus" == "clickbus") —
        # sem isso o filtro zera o conjunto de scrapers e o vazio é
        # cachado por 5 min.
        providers_filter = [p.strip().lower() for p in providers]
        unknown = sorted({p for p in providers_filter if p not in PROVIDER_NAMES})
        if unknown:
            erro_msg = (f"Provedor(es) não suportado(s): {', '.join(unknown)}. "
                        f"Suportados: {', '.join(PROVIDER_NAMES)}.")
            record_search(_search_log_entry(origin_name, destination_name, date_str, erro=erro_msg))
            return {"error": erro_msg}
        if not main.get_enabled_scrapers(providers_filter):
            requested = ", ".join(sorted(set(providers_filter)))
            erro_msg = (f"Nenhum dos provedores solicitados está habilitado ({requested}). "
                        "Verifique sources.<nome>.enabled em config/default_settings.yaml.")
            record_search(_search_log_entry(origin_name, destination_name, date_str, erro=erro_msg))
            return {"error": erro_msg}

    # Item 4: orçamento GLOBAL ÚNICO do combo ida&volta (não orçamentos
    # separados por perna) — o mesmo teto próprio clamped pelo global cobre
    # ida + volta como um todo. Sem return_date NÃO é combo: a perna da ida
    # segue com o prazo global próprio (comportamento inalterado).
    if return_date:
        combo_budget = _round_trip_combo_deadline_s()
    else:
        combo_budget = None
    combo_start = _time()

    # M1: sink da perna de ida — o _execute_search REAL lê o ContextVar e
    # preenche por_fonte/cache_hit na colheita da fase de diretas. O token
    # é resetado logo APÓS a ida: a perna de VOLTA (abaixo) roda SEM sink —
    # a entrada do buffer carrega SOMENTE a ida (ver _search_log_entry).
    sink: dict[str, Any] = {"por_fonte": [], "cache_hit": False}
    sink_token = _ACTIVE_SINK.set(sink)
    # Perna da IDA: lista completa (dedupe + sort) — paginação aqui no endpoint
    try:
        routes = await main._execute_search(
            origin_city, dest_city, date_str, travel_date, sort, providers_filter, filter_company,
            on_direct_source_done=on_direct_source_done,
            passengers=passengers,
            # no combo a ida toma o orçamento COMPLETO do combo; perna única, None
            deadline_s=combo_budget,
        )
    except Exception:
        # M1: busca FINALIZADA em falha interna — registra com a MESMA
        # mensagem genérica que o catch-all do endpoint devolve e RE-RAISE
        # (o catch-all do POST/stream segue idêntico — Q2/BE-1). O registro
        # nunca quebra a busca (try/except interno do record_search).
        record_search(_search_log_entry(
            origin_name, destination_name, date_str,
            erro="Falha interna na busca. Tente novamente.",
        ))
        raise
    finally:
        _ACTIVE_SINK.reset(sink_token)

    total = len(routes)
    start_idx = (page - 1) * page_size
    page_items = routes[start_idx : start_idx + page_size]

    # Perna de VOLTA (P06): sempre presente na resposta; falha → vazio, nunca 500.
    # Item 4: a volta herda o RESTANTE do orçamento do combo (ida+volta como
    # um todo) — o que a ida consumiu, a volta não reusa. Se sobrou zero,
    # a volta completa na hora (cache/mínimo) e devolve [] honesto.
    return_deadline_s = (
        max(combo_budget - (_time() - combo_start), 0.0) if combo_budget is not None else None
    )
    return_routes, return_total = await _search_return_leg(
        origin_city, dest_city, return_date, sort, providers_filter, filter_company,
        passengers,
        deadline_s=return_deadline_s,
    )

    response: dict[str, Any] = {
        "routes": page_items,
        "total": total,
        "page": page,
        "pageSize": page_size,
        "return_routes": return_routes,
        "return_total": return_total,
    }

    # Return honest message if no results
    if total == 0:
        response["message"] = "Nenhuma viagem encontrada. Tente uma data diferente ou uma rota mais popular."

    # M1: busca FINALIZADA com sucesso — registra a entrada (a perna de ida;
    # a volta só contribui com return_date/return_total) e devolve.
    record_search(_search_log_entry(
        origin_name, destination_name, date_str,
        n_total=total,
        por_fonte=sink["por_fonte"],
        cache_hit=sink["cache_hit"],
        return_date=return_date,
        return_total=return_total,
    ))
    return response


def _sse_frame(event: str, payload: dict[str, Any]) -> str:
    """ST-1: um quadro SSE = ``event: <tipo>`` + ``data: <json>`` + linha em
    branco (separador de eventos do spec). O P5 (webapp) faz o parse por
    blocos vazios; cada bloco tem exatamente uma linha ``event:`` e uma
    linha ``data:``."""
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _sse_start_payload() -> dict[str, int]:
    """Item 2: payload do evento de abertura ``start`` do stream — o
    orçamento global da busca em segundos
    (``config.scraping.search_deadline_seconds``, o MESMO teto que a fase de
    diretas usa). Aditivo: partial/done/error seguem inalterados e
    consumidores antigos (webapp P5) ignoram o tipo de evento desconhecido.
    """
    return {"deadline_s": int(settings.scraping.search_deadline_seconds)}


def _search_log_entry(
    origin_name: str,
    destination_name: str,
    date_value: str,
    *,
    n_total: int = 0,
    por_fonte: list[dict[str, Any]] | None = None,
    cache_hit: bool = False,
    erro: str | None = None,
    return_date: str | None = None,
    return_total: int = 0,
) -> dict[str, Any]:
    """M1: entrada canônica do buffer de buscas (shape de GET /api/searches).

    - ``ts``: UTC-epoch (relógio central da casa; o front converte p/
      tempo relativo);
    - ``origin``/``destination``: como o usuário DIGITOU (crú do request);
    - ``date``: canônica YYYY-MM-DD (Q3/CR-2); nos erros de validação de
      cidade/data só existe o crú do request;
    - ``por_fonte``: status por fonte da fase de DIRETAS — ok (>=1 trecho
      válido; n_rotas = MESMO n que o partial emite) / zero (completou sem
      trechos válidos) / erro (tarefa lançou na colheita) / timeout
      (estourou o deadline global e foi cancelada) / pulada (nunca rodou);
      [] em cache HIT (nenhuma operadora foi chamada) ou erro de
      validação. Hubs contam no n_total, NÂO no por_fonte;
    - ``n_total``: total da perna de ida pós-dedupe (= ``total`` do
      /api/search, pré-paginação);
    - ``erro``: null em sucesso; a msg de validação (a MESMA do POST) ou a
      genérica de falha interna;
    - ``cache_hit`` (aditivo): true ⇒ por_fonte [] e nada foi chamado —
      evita o falso sinal "todas as fontes falharam" num HIT;
    - ``return_date``/``return_total`` (aditivos): perna de VOLTA —
      crú do request, null em perna única; return_total 0 em falha da
      volta (contrato P06). A entrada carrega SOMENTE a ida (a perna de
      volta roda sem sink — ver _ACTIVE_SINK).
    """
    return {
        "ts": round(_time(), 3),
        "origin": origin_name,
        "destination": destination_name,
        "date": date_value,
        "por_fonte": list(por_fonte or []),
        "n_total": n_total,
        "erro": erro,
        "cache_hit": cache_hit,
        "return_date": return_date,
        "return_total": return_total,
    }


# ST-3: resumo estático das fontes para /api/sources — zero I/O (só a
# config em memória).
def _api_sources_summary() -> dict[str, int]:
    total = len(PROVIDER_NAMES)
    enabled = sum(1 for name in PROVIDER_NAMES if getattr(settings.sources, name).enabled)
    return {"total": total, "enabled": enabled}


# ST-3: auditoria do stealth com eventos success/failure por fonte.
_AUDIT_EVENTS_PATH = project_root / "data" / "stealth_state" / "rotation_events.jsonl"
# Janela da taxa 'recente': os últimos N eventos success/failure por fonte.
_AUDIT_RATE_WINDOW = 20


def _last_success_per_source() -> dict[str, str]:
    """ST-3: 'última vez com sucesso' por fonte = MAX(timestamp) da linha do
    cache SQLite (data/scraper_cache.db, escrito só com trechos válidos).

    Leitura em modo read-only num connection próprio — a API pública do cache
    (set/get/has_fresh_entries/purge_expired/close) não expõe isso e o arquivo
    pode estar aberto por outro processo. Sem arquivo/sem linhas → {}
    (o endpoint devolve ``null`` honesto).
    """
    db_path = cache_module.cache.db_path
    if not db_path.exists():
        return {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False)
    except sqlite3.Error as exc:
        logger.warning("sources: cache ilegível em %s (%s); last_success indisponível", db_path, exc)
        return {}
    try:
        out: dict[str, str] = {}
        for source, ts in conn.execute("SELECT source, MAX(timestamp) FROM cache GROUP BY source"):
            out[source] = datetime.fromtimestamp(ts, UTC).isoformat()
        return out
    finally:
        conn.close()


def _success_rate_per_source() -> dict[str, float]:
    """ST-3: taxa de sucesso RECENTE por fonte, do audit JSONL do stealth
    (rotation_events.jsonl): os ÚLTIMOS _AUDIT_RATE_WINDOW eventos
    'success'/'failure' de cada fonte → success / total, arredondado a 3
    casas. O arquivo é append-only (a última linha é o evento mais novo) —
    a janela desliza na CAUDA: o processamento anda do fim para o começo e
    trava em 20 eventos relevantes por fonte (o teto de 5000 linhas do
    auditor limita o custo da leitura). Sem arquivo ou sem eventos → {}
    (o endpoint devolve ``null`` honesto, sem inventar métrica)."""
    # main._AUDIT_EVENTS_PATH (facade): a suíte patcheia o nome em backend.main
    if not main._AUDIT_EVENTS_PATH.exists():
        return {}
    counts: dict[str, dict[str, int]] = {}
    try:
        with open(main._AUDIT_EVENTS_PATH, encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh]
    except OSError as exc:
        logger.warning("sources: auditoria ilegível em %s (%s); success_rate indisponível", main._AUDIT_EVENTS_PATH, exc)
        return {}
    for line in reversed(lines):
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("event")
        if kind not in ("success", "failure"):
            continue
        source = event.get("source")
        if not isinstance(source, str):
            continue
        slot = counts.setdefault(source, {"success": 0, "failure": 0, "seen": 0})
        if slot["seen"] >= _AUDIT_RATE_WINDOW:
            continue  # 20 mais novos por fonte já contados (janela 'recente')
        slot["seen"] += 1
        slot[kind] += 1
    rates: dict[str, float] = {}
    for source, slot in counts.items():
        relevant = slot["success"] + slot["failure"]
        if relevant:
            rates[source] = round(slot["success"] / relevant, 3)
    return rates


def _audit_metrics_per_source() -> dict[str, dict[str, float | None]]:
    """T2: métricas por fonte da janela RECENTE da auditoria — os mesmos
    últimos _AUDIT_RATE_WINDOW eventos success/failure por fonte que o
    ``_success_rate_per_source`` consome (mesma cauda do JSONL, mesma
    janela). Os campos vêm dos eventos de busca (T2 do stealth):

    - ``path_bff_ratio``: fração dos eventos da janela que carregam o campo
      ``path`` ("bff" = resolveu na BFF direta, sem browser; "browser" =
      caminho browser) cujo path é "bff" — arredondada a 3 casas;
    - ``p50_latency_s``: mediana dos ``duration_s`` carregados — arredondada
      a 2 casas.

    Eventos sem o campo (registros mais antigos) não entram na métrica
    respectiva: fonte com janela sem ``path`` → ``path_bff_ratio`` null; sem
    ``duration_s`` → ``p50_latency_s`` null (honesto, como a success_rate).
    Sem arquivo / arquivo ilegível → {} (o endpoint devolve null).
    """
    # main._AUDIT_EVENTS_PATH (facade): a suíte patcheia o nome em backend.main
    if not main._AUDIT_EVENTS_PATH.exists():
        return {}
    window: dict[str, list[dict[str, Any]]] = {}
    try:
        with open(main._AUDIT_EVENTS_PATH, encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh]
    except OSError as exc:
        logger.warning("sources: auditoria ilegível em %s (%s); métricas de path/latência indisponíveis",
                       main._AUDIT_EVENTS_PATH, exc)
        return {}
    for line in reversed(lines):
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("event") not in ("success", "failure"):
            continue
        source = event.get("source")
        if not isinstance(source, str):
            continue
        slot = window.setdefault(source, [])
        if len(slot) >= _AUDIT_RATE_WINDOW:
            continue  # 20 mais novos por fonte já contados (mesma janela da taxa)
        slot.append(event)

    metrics: dict[str, dict[str, float | None]] = {}
    for source, events in window.items():
        paths = [e.get("path") for e in events if isinstance(e.get("path"), str)]
        bff_hits = sum(1 for p in paths if p == "bff")
        durations = [
            float(e["duration_s"]) for e in events
            if isinstance(e.get("duration_s"), (int, float)) and not isinstance(e.get("duration_s"), bool)
        ]
        metrics[source] = {
            "path_bff_ratio": round(bff_hits / len(paths), 3) if paths else None,
            "p50_latency_s": round(statistics.median(durations), 2) if durations else None,
        }
    return metrics


def _price_history_city_key(city: City | None, fallback_name: str) -> str:
    """T7: chave de cidade para a tabela price_history — a MESMA regra da
    chave do cache SQLite (BaseScraper._cache_key): ``slug_clickbus`` da
    cidade quando existe, senão o nome. Cidade não resolvida no catálogo →
    o nome crú (scrapes antigos podem ter estocado por nome)."""
    if city is not None:
        return getattr(city, "slug_clickbus", None) or city.name
    return fallback_name


# ======================================================================
# T8 + T9 — grade de calendário e combo ida&volta (cache-first, aditivos)
# ======================================================================

# T9: janela fixa documentada p/ o combo ida&volta: dia de ida e dia de volta
# em ±3 dias da data de referência (o retorno é estritamente depois da ida).
ROUND_TRIP_WINDOW_DAYS = 3

# T11: teto de watches de preço ativos (1 alerta por rota+data; novo acima
# do teto → 409 claro).
WATCHES_MAX = 10

# P3: teto de fan-out PRÓPRIO da grade de calendário — a UI (DateGrid) não
# pode ficar segurando o fetch do /api/prices/calendar até o deadline GLOBAL
# de 240s (dias frios × pacer): 45s cobre o ritmo do pacer para poucos dias
# frios e devolve os prontos (parciais ficam em cache; "rode de novo"). O
# combo ida&volta (T9) agora tem o seu PRÓPRIO teto único (ver
# ROUND_TRIP_COMBO_DEADLINE_S abaixo, item 4) — também nunca acima do global.
CALENDAR_FANOUT_DEADLINE_S = 45.0

# Item 4: orçamento GLOBAL ÚNICO do combo ida&volta de /api/search (a perna
# de VOLTA do P06, não o endpoint /api/prices/round-trip que tem fan-out
# próprio) — cobre ida + volta COMO UM TODO (mesma filosofia do
# CALENDAR_FANOUT_DEADLINE_S do T8/P3: teto PRÓPRIO do caller, sempre
# clamped pelo deadline global do search, nunca acima). Antes cada perna
# tinha o prazo global INDEPENDENTE (pior caso 2x240s+); agora a volta
# herda o RESTANTE do que a ida não consumiu. O valor próprio (120s) cobre
# o ritmo do pacer p/ duas pernas frias sem estourar o teto global de 240s.
ROUND_TRIP_COMBO_DEADLINE_S = 120.0


def _fanout_deadline_s() -> float:
    """T8/T9: orçamento global do fan-out de dias — o PRAZO GLOBAL EXISTENTE
    da fase de diretas (config.scraping.search_deadline_seconds). É ele que
    governa o conjunto de dias: dia que não terminar a tempo volta como
    ``incomplete`` + aviso (política de estouro documentada: devolve os dias
    prontos — que ficam em cache — e lista os que ficaram de fora)."""
    return float(settings.scraping.search_deadline_seconds)


def _round_trip_combo_deadline_s() -> float:
    """Item 4: orçamento ÚNICO do combo ida&volta de /api/search — o teto
    PRÓPRIO (ROUND_TRIP_COMBO_DEADLINE_S) sempre clamped pelo deadline
    GLOBAL (``min`` — nunca acima), exata filosofia do
    CALENDAR_FANOUT_DEADLINE_S do T8/P3. É ele que cobre ida + volta como
    um todo: a ida consome o total e a volta recebe o restante."""
    # main.ROUND_TRIP_COMBO_DEADLINE_S (facade): a suíte patcheia o valor em backend.main
    return min(main.ROUND_TRIP_COMBO_DEADLINE_S, _fanout_deadline_s())


async def _fanout_day_searches(
    origin_city: City,
    dest_city: City,
    day_dates: list[date],
    deadline_s: float | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], list[str], str | None]:
    """T8/T9: busca cache-first de cada dia em paralelo, reusando o caminho
    existente (_execute_search — cache em memória 5min + cache SQLite por
    fonte; dias frios passam pelo pacer e pelo deadline global como no
    /api/search).

    ``deadline_s`` (P3): teto PRÓPRIO do caller — o orçamento efetivo é
    ``min(deadline_s, deadline global)``; ``None`` mantém o global (combo
    ida&volta). A grade de calendário passa CALENDAR_FANOUT_DEADLINE_S.

    Devolve ``({date_str: rotas}, [dias incompletos ordenados], aviso|None)``.
    Dia incompleto (cancelado no estouro do fan-out) vira ``[]`` de rotas —
    o caller decide (combo ignora; grade marca ``incomplete`` + aviso).
    """
    tasks: dict[str, asyncio.Task] = {
        d.isoformat(): asyncio.create_task(
            main._execute_search(origin_city, dest_city, d.isoformat(), d, "price", None, None),
        )
        for d in day_dates
    }
    if not tasks:
        return {}, [], None
    budget = min(deadline_s, _fanout_deadline_s()) if deadline_s is not None else _fanout_deadline_s()
    completed, pending = await asyncio.wait(tasks.values(), timeout=budget)
    for t in pending:
        t.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)

    routes_by_day: dict[str, list[dict[str, Any]]] = {}
    incomplete: list[str] = []
    for date_str, task in tasks.items():
        if task in completed:
            try:
                routes_by_day[date_str] = task.result()
            except Exception:
                logger.exception("[calendar] busca do dia %s falhou; usando vazio", date_str)
                routes_by_day[date_str] = []
        else:
            routes_by_day[date_str] = []
            incomplete.append(date_str)

    warning: str | None = None
    if incomplete:
        warning = (
            f"{len(incomplete)} dia(s) não terminaram no orçamento do fan-out de "
            f"{int(budget)}s: {', '.join(incomplete)} — "
            "os dias prontos já estão em cache; rode de novo p/ completar."
        )
    return routes_by_day, incomplete, warning


def _min_route_price(routes: list[dict[str, Any]]) -> float | None:
    """Preço mínimo do dia (diretas + escalas, pós-dedupe) — None se vazio."""
    if not routes:
        return None
    return min(float(r["price_brl"]) for r in routes)


def _resolve_cities_or_404(origin: str, destination: str) -> tuple[City, City]:
    """T8/T9: resolução comum dos nomes (catálogo local) — cidade fora do
    catálogo é 404 (a busca por dia precisa das cidades reais, diferente da
    postura 'entries vazios' do /api/prices/history)."""
    origin_city = main.city_repo.resolve(origin)
    if origin_city is None:
        raise HTTPException(status_code=404, detail=f"Cidade de origem não encontrada: {origin}")
    dest_city = main.city_repo.resolve(destination)
    if dest_city is None:
        raise HTTPException(status_code=404, detail=f"Cidade de destino não encontrada: {destination}")
    return origin_city, dest_city


# ======================================================================
# T11 — watches de preço (CRUD em SQLite, mesmo db do cache)
# ======================================================================


class WatchRequest(BaseModel):
    """T11: criação/atualização de um watch de preço.

    ``id`` ausente → INSERT (ou UPDATE quando a mesma rota+data já é
    vigiada — 1 alerta por (origem, destino, data)); ``id`` presente →
    UPDATE desse watch (404 se não existir). ``below_brl`` é o gatilho:
    preço conhecido menor que ele dispara o alerta."""
    id: int | None = None
    origin: str
    destination: str
    travel_date: str
    below_brl: float = Field(..., gt=0)
