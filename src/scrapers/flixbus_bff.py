"""Caller BFF do FlixBus (mercado BR) — a API que o próprio front chama, sem browser.

Descoberta (2027-01): o HTML da página de resultados de ``shop.flixbus.com.br``
embute a config da app (``window.configure``), e o bundle ``SearchResults``
do CDN ``d3k6pebee3cv6.cloudfront.net/search-ui/robotnik/current`` monta a
chamada real:

- ``GET https://global.api.flixbus.com/search/service/v4/search``
  com ``from_city_id``/``to_city_id`` (UUID das cidades — slug NÃO é aceito,
  o endpoint rejeita com ``"Signature ... is invalid"``), ``search_by=cities``,
  ``departure_date`` no formato ``d.m.Y`` (ex.: ``08.01.2027``),
  ``currency=BRL``, ``locale=pt-BR`` e ``products`` = JSON de produto→quantidade
  (``{"adult": 1}`` — sem pelo menos 1 passageiro o servidor responde 400
  ``"No requested passengers"``).
- UUIDs das cidades vêm de ``GET /search/autocomplete/cities?q=<nome>``
  (campo ``id``; ``legacy_id`` numérico também é rejeitado no endpoint de busca).

O preço exibido na UI é ``price.total`` já com a taxa da plataforma quando o
payload traz ``platform_fee_in_price_required=true``; senão, usa
``price.total_with_platform_fee`` (presente quando há ``global_platform_fees``).

Zero dependência nova: usa o mesmo ``curl_cffi`` (fingerprint TLS do Chrome)
da BFF do ClickBus — as probes de descoberta passaram até com curl puro,
sem cookie/header especial.
"""
from __future__ import annotations

import json
import logging
import unicodedata
from datetime import date, datetime, timedelta, timezone

from src.core.models import City, TripSegment
from src.scrapers.utils.bff_limits import BFF_HTTP_TIMEOUT_S
from src.scrapers.utils.fingerprint import make_bff_missing_keys, make_shape_fingerprint

log = logging.getLogger(__name__)

_API_BASE = "https://global.api.flixbus.com"
_SEARCH_ENDPOINT = f"{_API_BASE}/search/service/v4/search"
_AUTOCOMPLETE_ENDPOINT = f"{_API_BASE}/search/autocomplete/cities"

# America/Sao_Paulo (UTC-3, sem DST desde 2019): o pipeline é naive em hora
# local; o BFF devolve datetimes ISO com sufixo "-03:00", já BRT.
_BRT_TZ = timezone(timedelta(hours=-3))

_HEADERS = {
    "accept": "application/json, text/plain, *",
    "origin": "https://shop.flixbus.com.br",
    "referer": "https://shop.flixbus.com.br/",
}

# cache de processo (nome, UF) -> uuid da cidade FlixBus
_CITY_ID_CACHE: dict[tuple[str, str], str | None] = {}


def _http_get(url: str, params: dict | None = None,
              proxies: dict[str, str] | None = None, timeout: int = BFF_HTTP_TIMEOUT_S):
    """GET com fingerprint TLS do Chrome (curl_cffi) — mesma lib da BFF ClickBus.

    O default de ``timeout`` é o teto COMUM das BFFs (``bff_limits``),
    lido do orçamento do ``safe_search`` — nunca estoura a janela da
    tentativa.
    """
    from curl_cffi import requests

    kwargs: dict = {"impersonate": "chrome", "headers": _HEADERS, "timeout": timeout}
    if params:
        kwargs["params"] = params
    if proxies:
        kwargs["proxies"] = proxies
    return requests.get(url, **kwargs)


def _normalize(text: str) -> str:
    """Sem acentos, lowercase — comparável ao formato 'sao paulo' do autocomplete."""
    normalized = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    return ascii_text.lower().strip()


def resolve_flixbus_city_id(name: str, state: str,
                            proxies: dict[str, str] | None = None) -> str | None:
    """Resolve o UUID Flixbus de uma cidade pelo autocomplete público.

    Busca ``q=<nome>`` em ``/search/autocomplete/cities`` e casa o item
    ``<Nome>, <UF>`` (``subdivision_code`` ``BR-<UF>``). Com ``is_flixbus_city``
    tem prioridade. Cache de processo por (nome, UF); "não existe" é memoizado.
    """
    cache_key = (_normalize(name), state.upper())
    if cache_key in _CITY_ID_CACHE:
        return _CITY_ID_CACHE[cache_key]

    try:
        resp = _http_get(_AUTOCOMPLETE_ENDPOINT, {"q": name}, proxies=proxies)
    except Exception as e:
        log.warning(f"FlixBus BFF: autocomplete falhou p/ '{name}': {type(e).__name__}: {e}")
        return None
    if resp.status_code != 200:
        log.warning(f"FlixBus BFF: autocomplete HTTP {resp.status_code} p/ '{name}'")
        return None
    try:
        items = json.loads(resp.content)
    except json.JSONDecodeError:
        log.warning(f"Flixbus BFF: autocomplete não-JSON p/ '{name}'")
        return None
    if not isinstance(items, list):
        return None

    target = cache_key[0]
    uf = state.lower()
    best_id: str | None = None
    best_score = -1
    for item in items:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        # o nome do autocomplete já pode vir com sufixo de UF ("São Paulo, SP")
        item_name = _normalize(str(item.get("name") or ""))
        if item_name not in (target, f"{target}, {uf}"):
            continue
        suffix = str(item.get("subdivision_code") or "").rsplit("-", 1)[-1].lower()
        score = 0
        if suffix == uf:
            score += 2
        if item.get("is_flixbus_city"):
            score += 1
        if score > best_score:
            best_score = score
            best_id = item.get("id")

    city_id = best_id
    if city_id:
        _CITY_ID_CACHE[cache_key] = city_id
        log.debug(f"FlixBus BFF: '{name}, {state}' -> {city_id}")
    else:
        log.info(f"FlixBus BFF: cidade '{name}, {state}' não encontrada no autocomplete")
        _CITY_ID_CACHE[cache_key] = None
    return city_id


def fetch_flixbus_bff(
    origin: City,
    destination: City,
    travel_date: date,
    passengers: int = 1,
    currency: str = "BRL",
    locale: str = "pt-BR",
    proxies: dict[str, str] | None = None,
) -> dict | None:
    """Busca direta na BFF do FlixBus BR (sem browser).

    Resolve os UUIDs das cidades (autocomplete + cache de processo) e chama o
    endpoint v4 de busca. Retorna o payload JSON bruto (``{"trips": [...], ...}``)
    ou None em falha de rede/HTTP/JSON — o caller cai no caminho browser.
    """
    from_uuid = resolve_flixbus_city_id(origin.name, origin.state, proxies=proxies)
    to_uuid = resolve_flixbus_city_id(destination.name, destination.state, proxies=proxies)
    if not from_uuid or not to_uuid:
        log.info(f"FlixBus BFF: cidade sem UUID ({origin.name}/{destination.name}) — usando browser")
        return None

    params = {
        "from_city_id": from_uuid,
        "to_city_id": to_uuid,
        "search_by": "cities",
        "departure_date": travel_date.strftime("%d.%m.%Y"),
        "currency": currency,
        "locale": locale,
        "products": json.dumps({"adult": max(1, passengers)}),
        "disable_trips": "[]",
    }
    try:
        resp = _http_get(_SEARCH_ENDPOINT, params, proxies=proxies)
    except Exception as e:
        log.warning(f"FlixBus BFF: falha de rede no v4/search: {type(e).__name__}: {e}")
        return None
    if resp.status_code != 200:
        log.warning(f"FlixBus BFF: v4/search HTTP {resp.status_code} — usando browser")
        return None
    try:
        data = json.loads(resp.content)
    except json.JSONDecodeError:
        log.warning("FlixBus BFF: resposta não-JSON — usando browser")
        return None
    if not isinstance(data, dict) or not data.get("trips"):
        log.info("FlixBus BFF: v4/search respondeu vazio — usando browser")
        return None
    return data


def _parse_bff_datetime(value: str | None) -> tuple[datetime, date] | None:
    """ISO com offset ('2027-01-08T19:40:00-03:00') -> (naive BRT, data local).

    O primeiro elemento é a hora convertida p/ BRT-naive (convenção do
    pipeline); o segundo é a data NO FUSO ORIGINAL da API — o "dia do
    operador", que é o critério certo p/ o guard T4 (P2): uma partida
    noturna de 23:40 numa cidade UTC-4 (Rio Branco, Acre) vira 00:40 BRT
    do dia seguinte na conversão, mas continua sendo uma saída do dia
    pedido na agenda da operadora. Sem essa separação, o guard
    ``dep_brt.date() != travel_date`` descartaria o trecho válido.
    """
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    local_date = dt.date()  # no fuso da API (data de calendário do operador)
    if dt.tzinfo is not None:
        dt = dt.astimezone(_BRT_TZ).replace(tzinfo=None)
    return dt, local_date


def parse_flixbus_bff(
    data: dict,
    origin: City,
    destination: City,
    travel_date: date,
) -> list[TripSegment]:
    """Extrai trechos do payload bruto do v4/search.

    Estrutura real: ``trips[]`` (uma entrada por dia) -> ``results`` (dict
    uid -> resultado) com ``departure``/``arrival`` ISO c/ fuso, ``price``
    (com e sem taxa da plataforma) e ``legs[]`` (operator_id -> ``operators``).
    Dedupe por (empresa, saída, chegada, preço).

    T4 (guard de travel_date): a BFF já bucketiza por dia em ``trips[]``;
    um resultado cuja PARTIDA cai em dia diferente do ``travel_date``
    pedido é "dia vazado" (além do range pedido) e é pulado. O critério é
    o dia LOCAL da operadora (o fuso que a API devolve — P2), não o dia
    BRT-convertido: uma saída noturna de 23:40 numa cidade UTC-4 (Rio
    Branco, Acre) vira 00:40 BRT do dia seguinte na conversão, mas continua
    sendo saída do dia pedido na agenda da operadora — e NÃO é pulada. A
    exceção de rota noturna segue valendo p/ a CHEGADA (+1 dia), documenta-
    do pelo shape real (amostra ``data/debug_flixbus_v4_sample.json``).

    T3 (aditivo): ``terminal`` sai de ``stations[departure.station_id].name``;
    ``original_price_brl`` de ``price.original`` SÓ quando ele é > do preço
    usado (desconto real — ``original == total`` não é "preço antes").
    """
    operators: dict = data.get("operators") or {}
    brands: dict = data.get("brands") or {}
    stations: dict = data.get("stations") or {}
    fee_in_price = bool(data.get("platform_fee_in_price_required"))

    trips: list[TripSegment] = []
    seen: set[tuple] = set()
    for day in data.get("trips") or []:
        for result in (day.get("results") or {}).values():
            if not isinstance(result, dict) or result.get("status") not in (None, "available"):
                continue
            dep = _parse_bff_datetime((result.get("departure") or {}).get("date"))
            arr = _parse_bff_datetime((result.get("arrival") or {}).get("date"))
            if not dep or not arr:
                continue
            dep_brt, dep_local_date = dep
            arr_brt, _arr_local_date = arr
            # T4/P2: guarda do dia pedido pelo DIA LOCAL da operadora (o
            # bucket de departure_date), não pelo dia BRT-convertido: uma
            # saída noturna de cidade UTC-4 (ex.: Rio Branco 23:40-04:00)
            # vira 00:40 BRT do dia seguinte e seria descartada à toa.
            if dep_local_date != travel_date:
                continue

            price_obj = result.get("price") or {}
            if fee_in_price:
                price_brl = price_obj.get("total")
            else:
                # UI exibe o total COM a taxa da plataforma quando ela não
                # está embutida (platform_fee_in_price_required=false)
                price_brl = price_obj.get("total_with_platform_fee")
                if price_brl is None:
                    price_brl = price_obj.get("total")
            if not price_brl or price_brl <= 0:
                continue

            leg = (result.get("legs") or [{}])[0]
            operator = operators.get(leg.get("operator_id")) or {}
            company = (operator.get("label") or "").strip()
            if not company:
                brand = brands.get(leg.get("brand_id")) or brands.get(leg.get("sub_brand_id")) or {}
                company = (brand.get("label") or "FlixBus").strip()

            # T3: terminal de partida (station_id -> stations.name) e preço
            # original (apenas com desconto real)
            dep_station = (result.get("departure") or {}).get("station_id")
            station = stations.get(dep_station) or {}
            terminal = str(station.get("name") or "").strip() or None
            original_raw = price_obj.get("original")
            original_price_brl = (
                round(float(original_raw), 2)
                if isinstance(original_raw, (int, float)) and original_raw > float(price_brl)
                else None
            )

            key = (company, dep_brt.strftime("%Y-%m-%d %H:%M"), arr_brt.strftime("%Y-%m-%d %H:%M"), round(float(price_brl), 2))
            if key in seen:
                continue
            seen.add(key)

            trips.append(TripSegment(
                origin_city=origin,
                destination_city=destination,
                departure=dep_brt,
                arrival=arr_brt,
                price_brl=round(float(price_brl), 2),
                bus_company=company,
                source="flixbus",
                terminal=terminal,
                original_price_brl=original_price_brl,
            ))
    return trips


def _first_result_sample(data: dict) -> dict | None:
    """1 amostra de resultado do shape (1º dia, 1º uid de ``results``).

    Amostra específica do shape do FlixBus (2 níveis de aninhamento) — o
    extrator fica local; o hash/missing_keys saem da fábrica (item 18).
    """
    for day in (data or {}).get("trips") or []:
        results = (day or {}).get("results") or {}
        for value in results.values():
            if isinstance(value, dict):
                return value
    return None


# Item 18 (fábrica): o boilerplate de hash + missing_keys é compartilhado em
# ``src/scrapers/utils/fingerprint.py`` — o hash emitido p/ o MESMO payload
# NÃO muda (mesmo extrator de amostra -> mesmo hash).

# T1: chaves de topo que o v4/search deve trazer. A BFF respondeu mas o
# parser zerou e a chave está ausente => entra em missing_keys do
# bff_drift (o shape_hash captura a mudança interna dos resultados).
_EXPECTED_TOP_KEYS: tuple[str, ...] = ("trips",)

shape_fingerprint = make_shape_fingerprint(_first_result_sample)
bff_missing_keys = make_bff_missing_keys(_EXPECTED_TOP_KEYS)
