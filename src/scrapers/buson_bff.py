"""Buson BFF — a API BusBud napi (v3) que o front-end do buson.com.br chama, sem browser.

Descoberta (2027-01, offline): o Buson é um white-label da BusBud. O front
(assets em ``/pubweb-assets``) conversa com o "napi" (gateway embutido no
site, ``NAPI_URL='/napi'`` na config ``window.BB`` do HTML). O gateway atual
(``GET /napi/`` → ``versions.stable: 3``) expõe:

- **bootstrap de sessão guest**: a página legal ``GET /termos`` (fora do
  challenge Cloudflare que protege as páginas de busca) devolve
  ``Set-Cookie: S=..., N=GUEST_..., H=...``. O cookie ``N`` é o token guest
  que autentica as chamadas napi (``x-busbud-token``); sem ele o
  ``POST /napi/searches`` cai em 404/401.
- **cidades**: ``GET /napi/flex/suggestions/points-of-interest?q=<cidade>``
  (Accept ``version=2``) → ``suggestions[]`` com ``geo_entity_id`` (UUID) e
  ``geohash`` — os ids que a busca consome.
- **busca**: ``POST /napi/searches?lang=pt&locale=pt-br&currency=BRL`` com
  Accept ``application/vnd.busbud+json; version=3.0.0`` +
  ``x-busbud-token``, body ``{"legs", "passengers", "options"}`` →
  ``201 {"id", "metadata": {"links": {"poll": "/searches/<id>/poll?..."}}}``;
  depois ``GET /napi<links.poll>&format=related`` até ``trips`` preencher
  (``metadata.complete`` fecha o loop).

O payload final tem o MESMO formato que o fluxo browser captura hoje
(``trips[].prices[].segment_xids`` = ``COMPANHIA:TIPO:DEP:ARR`` e
preço em centavos) — a diferença do v3 é o ``total`` aninhado em
``prices[].prices.total``. Os trechos saem via ``parse_buson_trip``
(reuso do parser já testado do fluxo browser).

Zero dependência nova: curl_cffi (mesma lib da BFF do ClickBus).
"""
from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from datetime import date, datetime, timedelta

from curl_cffi import requests

from src.core.models import City, TripSegment
from src.scrapers.utils.fingerprint import shape_fingerprint as _fp_core

log = logging.getLogger(__name__)

_BASE = "https://www.buson.com.br"
_BOOTSTRAP_PATH = "/termos"          # 200 fora do challenge; emite S/N/H
_SUGGESTIONS_PATH = "/napi/flex/suggestions/points-of-interest"
_SEARCH_PATH = "/napi/searches"

# O front atual usa version=2 no autocomplete e version=3.0.0 no napi de
# busca (chunk `napiClient` dos bundles 2027-01).
_ACCEPT_V2 = "application/vnd.busbud+json; version=2; profile=https://schema.busbud.com/v2/anything.json"
_ACCEPT_V3 = "application/vnd.busbud+json; version=3.0.0; profile=https://schema.busbud.com/v3/anything.json"

_BROWSER_HEADERS = {
    "Accept-Language": "pt-BR,pt;q=0.9",
    "Referer": f"{_BASE}/",
    "Origin": _BASE,
}

# Nome oficial dos UFs (para casar o `state` do City com a sugestão do napi,
# que devolve região por NOME — "São Paulo", "Rio de Janeiro", ...).
_UF_NAMES = {
    "AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas",
    "BA": "Bahia", "CE": "Ceará", "DF": "Distrito Federal",
    "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão",
    "MT": "Mato Grosso", "MS": "Mato Grosso do Sul", "MG": "Minas Gerais",
    "PA": "Pará", "PB": "Paraíba", "PR": "Paraná", "PE": "Pernambuco",
    "PI": "Piauí", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte",
    "RS": "Rio Grande do Sul", "RO": "Rondônia", "RR": "Roraima",
    "SC": "Santa Catarina", "SP": "São Paulo", "SE": "Sergipe",
    "TO": "Tocantins",
}

# cache de processo (nome, UF) -> geo_entity_id; "não existe" também é memoizado
_CITY_ID_CACHE: dict[tuple[str, str], str | None] = {}

# teto do loop de poll (20 tentativas): ≈ 40–60s no caso típico (o napi
# devolve intervalo de 2s); no pior caso o intervalo vem clampado a 10s
# (~200s + tempo das requisições) — o fetch roda em thread dedicada, então
# só ocupa um worker do executor sem travar a busca como um todo.
_POLL_MAX_ATTEMPTS = 20


def _normalize(text: str) -> str:
    """'São Paulo' -> 'sao paulo' (NFD sem acentos, minúsculo)."""
    normalized = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    return ascii_text.lower().strip()


def _http(method: str, url: str, *, params: dict | None = None,
          json_body: dict | None = None, headers: dict | None = None,
          cookies: dict | None = None, proxies: dict[str, str] | None = None,
          timeout: int = 45):
    """Wrapper fino sobre o curl_cffi (fingerprint TLS do Chrome) — mesmo padrão
    da BFF do ClickBus. Ponto único de rede p/ os testes mockarem."""
    kwargs: dict = {"impersonate": "chrome", "timeout": timeout}
    hdrs = {**_BROWSER_HEADERS, **(headers or {})}
    if json_body is not None:
        hdrs.setdefault("Content-Type", "application/json")
        kwargs["data"] = json.dumps(json_body)
    if params:
        kwargs["params"] = params
    if cookies:
        kwargs["cookies"] = cookies
    if proxies:
        kwargs["proxies"] = proxies
    if hdrs:
        kwargs["headers"] = hdrs
    return requests.request(method, url, **kwargs)


def _bootstrap_guest_session(proxies: dict[str, str] | None = None) -> dict | None:
    """Abre a sessão guest do napi via a página legal (fora do challenge).

    Devolve ``{"cookies": {"S","N","H"}, "token": <GUEST>}`` ou None se a
    página não responder 200 sem challenge — o caller cai no browser.
    """
    try:
        resp = _http("GET", f"{_BASE}{_BOOTSTRAP_PATH}",
                     headers={"Accept": "text/html"}, proxies=proxies)
    except Exception as e:
        log.warning(f"Buson BFF: bootstrap falhou ({type(e).__name__}: {e})")
        return None
    if resp.status_code != 200:
        log.warning(f"Buson BFF: bootstrap HTTP {resp.status_code} — usando browser")
        return None
    cookies: dict[str, str] = dict(resp.cookies)
    token = cookies.get("N")
    if not token:
        log.warning("Buson BFF: bootstrap respondeu 200 mas sem o cookie N (token guest)")
        return None
    return {"cookies": cookies, "token": token}


def resolve_buson_city_id(city: City, proxies: dict[str, str] | None = None) -> str | None:
    """Resolve o geo_entity_id (UUID) do napi para uma cidade.

    Casa a sugestão ``place_type='city'`` cujo nome bate com o da cidade e,
    quando há mais de uma, prioriza a do UF certo (``state`` do City →
    nome oficial). "Não existe" é memoizado no cache de processo.
    """
    cache_key = (_normalize(city.name), city.state.upper())
    if cache_key in _CITY_ID_CACHE:
        return _CITY_ID_CACHE[cache_key]

    params = {
        "q": city.name,
        "lang": "pt",
        "locale": "pt",
        "limit": "8",
        "use_route_metrics": "true",
        "exclude_locations": "true",
    }
    try:
        resp = _http("GET", f"{_BASE}{_SUGGESTIONS_PATH}",
                     params=params, headers={"Accept": _ACCEPT_V2}, proxies=proxies)
    except Exception as e:
        log.warning(f"Buson BFF: suggestions falhou p/ '{city.name}' ({type(e).__name__}: {e})")
        return None
    if resp.status_code != 200:
        log.warning(f"Buson BFF: suggestions HTTP {resp.status_code} p/ '{city.name}'")
        return None
    try:
        items = json.loads(resp.content).get("suggestions") or []
    except (ValueError, AttributeError):
        log.warning(f"Buson BFF: suggestions não-JSON p/ '{city.name}'")
        return None

    target = cache_key[0]
    uf_name = _normalize(_UF_NAMES.get(city.state.upper(), ""))
    candidates: list[dict] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("geo_entity_id"):
            continue
        if item.get("place_type") != "city":
            continue
        country_code = ((item.get("hierarchy_info") or {}).get("country") or {}).get("code")
        if country_code and country_code not in ("BR", "BRA"):
            continue  # white-label BR: sugestão fora do país não vale
        name_ok = _normalize(str(item.get("label") or item.get("city_name") or "")) == target
        region = _normalize(((item.get("hierarchy_info") or {}).get("region") or {}).get("name") or "")
        candidates.append({"item": item, "score": int(name_ok) * 2 + int(bool(uf_name) and region == uf_name)})

    best = max(candidates, key=lambda c: c["score"]) if candidates else None
    city_id = None
    if best is not None and best["score"] >= 2:  # nome precisa bater; UF só refina
        city_id = best["item"].get("geo_entity_id")
        log.debug(f"Buson BFF: '{city.name}, {city.state}' -> {city_id} (score {best['score']})")
    if city_id:
        _CITY_ID_CACHE[cache_key] = city_id
    else:
        log.info(f"Buson BFF: cidade '{city.name}, {city.state}' não encontrada no napi")
        _CITY_ID_CACHE[cache_key] = None
    return city_id


def fetch_buson_bff(
    origin: City,
    destination: City,
    travel_date: date,
    passengers: int = 1,
    proxies: dict[str, str] | None = None,
) -> dict | None:
    """Busca direta na napi do Buson (sem browser).

    Bootstrap da sessão guest → resolve as cidades → ``POST /napi/searches``
    → poll de ``metadata.links.poll`` até os ``trips`` chegarem. Retorna o
    JSON do poll final (``{"trips": [...], "related": {...}}``) ou None em
    qualquer falha/vazio — o caller cai no caminho browser do ``buson.py``.
    """
    session = _bootstrap_guest_session(proxies)
    if session is None:
        return None
    cookies, token = session["cookies"], session["token"]
    napi_headers = {"x-busbud-token": token, "x-request-id": str(int(time.time() * 1000))}

    from_uuid = resolve_buson_city_id(origin, proxies=proxies)
    to_uuid = resolve_buson_city_id(destination, proxies=proxies)
    if not from_uuid or not to_uuid:
        log.info(f"Buson BFF: cidade sem geo_entity_id ({origin.name}/{destination.name}) — usando browser")
        return None

    body = {
        "legs": [
            {
                "origin": {"type": "city", "id": from_uuid},
                "destination": {"type": "city", "id": to_uuid},
                "date": travel_date.isoformat(),
            }
        ],
        # O napi v3 espera um array de passageiros (o front monta assim);
        # vazio/{...} no lugar dá 400 "Invalid Request body".
        "passengers": [{"category": "adult", "wheelchair": False, "discounts": []}] * max(1, passengers),
        "options": {
            "lang": "pt",
            "locale": "pt-br",
            "currency": "BRL",
            "include_sold_out": True,
            "curate": True,
        },
    }
    try:
        resp = _http(
            "POST",
            f"{_BASE}{_SEARCH_PATH}",
            params={"lang": "pt", "locale": "pt-br", "currency": "BRL"},
            json_body=body,
            headers={"Accept": _ACCEPT_V3, **napi_headers},
            cookies=cookies,
            proxies=proxies,
        )
    except Exception as e:
        log.warning(f"Buson BFF: /searches falhou ({type(e).__name__}: {e}) — usando browser")
        return None
    if resp.status_code not in (200, 201):
        log.warning(f"Buson BFF: /searches HTTP {resp.status_code} — usando browser")
        return None
    try:
        created = json.loads(resp.content)
    except ValueError:
        log.warning("Buson BFF: /searches não-JSON — usando browser")
        return None
    poll_path = ((created.get("metadata") or {}).get("links") or {}).get("poll")
    if not poll_path:
        log.info("Buson BFF: /searches não devolveu links.poll — usando browser")
        return None

    poll_headers = {"Accept": _ACCEPT_V3, **napi_headers}
    for _ in range(_POLL_MAX_ATTEMPTS):
        try:
            pr = _http("GET", f"{_BASE}/napi{poll_path}&format=related",
                       headers=poll_headers, cookies=cookies, proxies=proxies, timeout=30)
        except Exception as e:
            log.warning(f"Buson BFF: poll falhou ({type(e).__name__}: {e}) — usando browser")
            return None
        if pr.status_code == 409 or pr.status_code >= 400:
            log.info(f"Buson BFF: poll HTTP {pr.status_code} (sessão de busca expirada) — usando browser")
            return None
        try:
            data = json.loads(pr.content)
        except ValueError:
            log.warning("Buson BFF: poll não-JSON — usando browser")
            return None
        trips = data.get("trips") or []
        metadata = data.get("metadata") or {}
        if trips:
            return data
        if metadata.get("complete") or not (metadata.get("links") or {}).get("poll"):
            log.info("Buson BFF: busca completa sem trechos — usando browser")
            return None
        interval_s = max(1, min(10, int(metadata.get("interval") or 2000) // 1000))
        time.sleep(interval_s)
    log.info("Buson BFF: poll esgotou o teto de tentativas — usando browser")
    return None


def parse_buson_trip(
    trip: dict,
    origin: City,
    destination: City,
    travel_date: date,
    amenities: list[str] | None = None,
    stops: list[str] | None = None,
) -> TripSegment | None:
    """Extrai uma viagem do shape clássico do napi (``prices[].total`` em
    centavos + ``segment_xids``).

    Formato do xid: ``COMPANHIA:TIPO:YYYY-MM-DDTHH:MM:SS:YYYY-MM-DDTHH:MM:SS``
    (partida/chegada). As datas do xid vêm sem dia útil pra comparação, então
    se a chegada é no dia seguinte o ajuste cai em ``travel_date + 1``.

    T3 (aditivo): ``amenities``/``stops`` vêm de ``related.segments`` (ver
    ``parse_buson_bff``) e entram no segmento quando presentes; o fluxo
    browser legado (sem ``related``) segue com defaults vazios.
    """
    # Formato: COMPANY:TYPE:DEP:ARR
    prices = trip.get("prices", [])
    if not prices:
        return None

    price_data = prices[0]
    segment_xid = price_data.get("segment_xids", [""])[0]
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
        amenities=amenities or [],
        stops=stops or [],
    )


def _related_segment_index(related: dict) -> dict:
    """``related.segments`` (dict id->segmento OU lista) -> índice ``xid -> segmento``.

    O poll do napi v3 traz os segmentos em ``related`` e cada entrada de
    ``prices[]`` referencia o seu pelo xid completo (``segment_xids[0]``).
    """
    segments = (related or {}).get("segments") or {}
    if isinstance(segments, dict):
        items = segments.values()
    elif isinstance(segments, list):
        items = segments
    else:
        items = []
    index: dict = {}
    for seg in items:
        if isinstance(seg, dict) and seg.get("xid"):
            index[seg["xid"]] = seg
    return index


def _stop_name(stop: object) -> str | None:
    """Nome de uma parada intermediária (``stops[]`` do segmento) — None se vazio."""
    if isinstance(stop, str):
        return stop.strip() or None
    if isinstance(stop, dict):
        for key in ("name", "label", "city", "location"):
            value = stop.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
            if isinstance(value, dict):
                nested = str(value.get("name") or value.get("label") or "").strip()
                if nested:
                    return nested
    return None


def _segment_enrichment(segment: dict | None) -> tuple[list[str], list[str]]:
    """(amenities, stops) de um segmento do ``related``.

    ``vehicle.amenities`` traz CÓDIGOS da BusBud (``"ac"``, ``"wifi"``, ...)
    — ficam como código (a tradução p/ UI é camada da renderização, não do
    parser); ``stops`` só quando a BFF entrega (vazio na amostra real).
    """
    if not segment:
        return [], []
    vehicle = segment.get("vehicle") or {}
    amenities = [str(a) for a in (vehicle.get("amenities") or []) if a]
    stops = [name for name in (_stop_name(s) for s in (segment.get("stops") or [])) if name]
    return amenities, stops


def parse_buson_bff(
    data: dict,
    origin: City,
    destination: City,
    travel_date: date,
) -> list[TripSegment]:
    """Extrai trechos do JSON final do poll do napi (mesma forma que o browser captura).

    Percorre TODOS os ``prices[]`` de cada trip (uma entrada por classe de
    serviço) e devolve a cada uma o formato plano que o ``parse_buson_trip``
    já conhece (``total`` em centavos + ``segment_xids``) — o parser reusa a
    lógica de datas/hora e a regex do xid. Dedupe por (empresa, saída,
    chegada, preço), mesmo padrão do fluxo browser.

    T3 (aditivo): quando o poll traz ``related.segments``, cada entrada de
    preço é enriquecida com ``amenities`` (``vehicle.amenities``) e
    ``stops`` (paradas intermediárias) do segmento casado pelo xid.
    """
    xid_index = _related_segment_index(data.get("related") or {})
    trips: list[TripSegment] = []
    seen: set[tuple] = set()
    for raw in data.get("trips") or []:
        for price_entry in raw.get("prices") or []:
            nested = price_entry.get("prices") or {}
            total = nested.get("total")
            if total is None:
                total = price_entry.get("total")  # formato legado (v2)
            if not total:
                continue
            xid = (price_entry.get("segment_xids") or [None])[0]
            amenities, stops = _segment_enrichment(xid_index.get(xid))
            flat = {"prices": [{"total": total, "segment_xids": price_entry.get("segment_xids") or []}]}
            segment = parse_buson_trip(
                flat, origin, destination, travel_date,
                amenities=amenities, stops=stops,
            )
            if not segment:
                continue
            key = (segment.bus_company, segment.departure.strftime("%H:%M"),
                   segment.arrival.strftime("%H:%M"), segment.price_brl)
            if key in seen:
                continue
            seen.add(key)
            trips.append(segment)
    return trips


def _first_buson_trip_sample(data: dict) -> dict | None:
    """1 amostra de trip do shape (``trips[0]`` com as entradas de preço)."""
    for trip in (data or {}).get("trips") or []:
        if isinstance(trip, dict):
            return trip
    return None


def shape_fingerprint(payload: dict) -> str:
    """Hash estável do shape do poll napi (sentinela de drift T1).

    Mesmo payload -> mesmo hash; chave de topo nova/ausente -> hash muda.
    """
    return _fp_core(payload, _first_buson_trip_sample(payload))


# T1: chave de topo que o poll final do napi deve trazer. O BFF respondeu
# mas o parser zerou e ela está ausente => entra em missing_keys do
# bff_drift (o shape_hash captura a mudança interna das viagens).
_EXPECTED_TOP_KEYS: tuple[str, ...] = ("trips",)


def bff_missing_keys(payload: dict) -> list[str]:
    """T1: chaves de topo esperadas ausentes no payload do napi v3."""
    if not isinstance(payload, dict):
        return list(_EXPECTED_TOP_KEYS)
    return [k for k in _EXPECTED_TOP_KEYS if k not in payload]


__all__ = [
    "fetch_buson_bff", "parse_buson_bff", "parse_buson_trip",
    "resolve_buson_city_id", "shape_fingerprint", "bff_missing_keys",
]