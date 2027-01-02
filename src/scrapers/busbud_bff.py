"""BusBud BFF — o gateway napi (v3) do domínio-mae busbud.com, sem browser.

Descoberta (2027-01, offline + 2 probes; amostra em ``data/debug_busbud_sample.json``):

- O buson.com.br é white-label da BusBud e usa o MESMO gateway
  (``src/scrapers/buson_bff.py``). No domínio-mae a plataforma é a mesma —
  o mesmo ``GET /napi/`` devolve ``versions.stable: 3`` e as mesmas
  ``geo_entity_id`` (UUID de São Paulo/Rio idênticos ao white-label) — mas
  com **duas diferenças** que o fork resolve:

  1. **Bootstrap**: as páginas 200 do busbud NÃO emitem o cookie guest
     (``/pt/privacy-policy`` → 200 sem cookies); quem emite ``S/N/H`` é o
     shell SPA de fallback (rota desconhecida, fora do challenge
     Cloudflare): ``GET /pt/privacy`` → 404 + ``Set-Cookie: N=GUEST_...``.
     O bootstrap é válido quando o cookie ``N`` está presente,
     independente do status (regra simples: sem ``N`` → browser).
  2. **Poll**: a busca pode ser criada tanto em ``www`` quanto no host
     dedicado, mas o ``poll`` NO proxy ``www.busbud.com/napi/...`` cai em
     403 ``{"error": "missing_validation"}`` — o poll SÓ funciona no host
     dedicado ``https://napi.busbud.com`` (onde o próprio POST devolve a
     Location). O fork usa o host dedicado para suggestions/searches/poll e
     o www só para o bootstrap.

- **Shape do poll**: idêntico ao napi v3 do Buson (``trips[].prices[]`` com
  ``total`` em centavos aninhado em ``prices.prices.total``), com duas
  particularidades do domínio-mae:
  - o elo preço→segmento é o ``segment_ids[0]`` (chave do
    ``related.segments``); o ``segment_xids[0]`` vem sintético
    (``"segment_0_0"``) — usar ele como index, como o parser do Buson faz,
    casaria com o segmento errado (113/284 segmentos do probe tinham xid
    sintético);
  - quando o ``xid`` do segmento é sintético, empresa/classe/horários vêm
    de ``related`` (``operators[operator_id].name`` + ``class`` +
    ``departure_time/arrival_time``) — o parser sintetiza o xid composto
    e delega à lógica já testada do ``parse_buson_trip`` (datas/dedupe).

Reuso: ``parse_buson_trip``/``shape_fingerprint``/``bff_missing_keys`` vêm
do módulo do Buson (mesma plataforma, shape idêntico). Zero dependência
nova: curl_cffi (mesma lib das BFFs).

Estado compartilhado c/ o Buson via ``src/scrapers/utils/napi_shared.py``:
cache de cidade ÚNICA (``NAPI_CITY_ID_CACHE`` — mesma plataforma
white-label, MESMOS UUIDs nos dois hosts), bootstrap guest com TTL
(``GuestSessionCache``) e o loop de poll c/ teto wall-clock (``poll_napi``).
"""
from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from datetime import date
from typing import Any

from curl_cffi import requests

from src.core.models import City, TripSegment
from src.scrapers.buson_bff import (
    bff_missing_keys,
    parse_buson_trip,
    shape_fingerprint,
)
from src.scrapers.utils.bff_limits import BFF_HTTP_TIMEOUT_S
from src.scrapers.utils.napi_shared import (
    GuestSessionCache,
    NAPI_CITY_ID_CACHE,
    poll_napi,
)

log = logging.getLogger(__name__)

_BASE_WWW = "https://www.busbud.com"
_BASE_NAPI = "https://napi.busbud.com"
# shell SPA de fallback (404) fora do challenge Cloudflare — emite S/N/H.
_BOOTSTRAP_PATH = "/pt/privacy"
_SUGGESTIONS_PATH = "/flex/suggestions/points-of-interest"
_SEARCH_PATH = "/searches"

_ACCEPT_V2 = "application/vnd.busbud+json; version=2; profile=https://schema.busbud.com/v2/anything.json"
_ACCEPT_V3 = "application/vnd.busbud+json; version=3.0.0; profile=https://schema.busbud.com/v3/anything.json"

_BROWSER_HEADERS = {
    "Accept-Language": "pt-BR,pt;q=0.9",
    "Referer": f"{_BASE_WWW}/",
    "Origin": _BASE_WWW,
}

# Mesma tabela de nomes oficiais de UF do módulo do Buson (o napi devolve a
# região por NOME — "São Paulo", "Rio de Janeiro", ...). Importar a privada
# seria acoplamento maior que 26 linhas; a cópia é intencional e comentada.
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

# cache de processo (nome, UF) -> geo_entity_id; COMPARTILHADA com o Buson
# (mesma plataforma white-label, MESMOS UUIDs — ver `napi_shared`). O alias
# aponta pro dict único; quem resolve enche p/ os dois módulos.
_CITY_ID_CACHE = NAPI_CITY_ID_CACHE

# Bootstrap guest (cookie N) caro: 1 cache c/ TTL por host — re-bootstrap
# só quando vencido ou 401/404 (ver `napi_shared.GuestSessionCache`).
_GUEST_SESSION = GuestSessionCache()

# xid composto da plataforma: COMPANY:CLASS:YYYY-MM-DDTHH:MM:SS:YYYY-MM-DDTHH:MM:SS
_COMPOUND_XID_RE = re.compile(
    r"^(.+?):(.+?):(\d{4}-\d{2}-\d{2}T[\d:]+):(\d{4}-\d{2}-\d{2}T[\d:]+)$"
)


def _normalize(text: str) -> str:
    normalized = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    return ascii_text.lower().strip()


def _http(method: str, url: str, *, params: dict | None = None,
          json_body: dict | None = None, headers: dict | None = None,
          cookies: dict | None = None, proxies: dict[str, str] | None = None,
          timeout: int = BFF_HTTP_TIMEOUT_S):
    """Wrapper fino sobre o curl_cffi (fingerprint TLS do Chrome) — mesmo
    padrão das BFFs do Buson/ClickBus. Ponto único de rede p/ os testes.

    O default de ``timeout`` é o teto COMUM das BFFs (``bff_limits``),
    lido do orçamento do ``safe_search`` — nunca estoura a janela da
    tentativa.
    """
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
    """Abre a sessão guest do napi via o shell SPA do domínio-mae.

    Diferente do Buson (página legal 200), aqui o cookie guest só sai do
    shell de fallback (``/pt/privacy`` → 404 + ``Set-Cookie: N=GUEST_...``)
    — por isso a validação é pela PRESENÇA do token, não pelo status.
    Devolve ``{"cookies": {"S","N","H"}, "token": <GUEST>}`` ou None.

    É o ``bootstrap`` baixo do ``_GUEST_SESSION`` (``GuestSessionCache``):
    ``fetch_busbud_bff`` o chama via a cache c/ TTL, então essa função só
    roda de novo quando a sessão vence ou é invalidada (401/404).
    """
    try:
        resp = _http("GET", f"{_BASE_WWW}{_BOOTSTRAP_PATH}",
                     headers={"Accept": "text/html"}, proxies=proxies)
    except Exception as e:
        log.warning(f"BusBud BFF: bootstrap falhou ({type(e).__name__}: {e})")
        return None
    cookies: dict[str, str] = dict(resp.cookies)
    token = cookies.get("N")
    if not token:
        log.warning(f"BusBud BFF: bootstrap HTTP {resp.status_code} sem cookie N (guest) — usando browser")
        return None
    return {"cookies": cookies, "token": token}


def resolve_busbud_city_id(city: City, proxies: dict[str, str] | None = None) -> str | None:
    """Resolve o geo_entity_id (UUID) do napi do domínio-mae para uma cidade.

    Mesmo algoritmo do ``resolve_buson_city_id`` (mesma plataforma, mesmos
    UUIDs — só o host do endpoint muda); cache de processo COMPARTILHADA
    com o Buson (``NAPI_CITY_ID_CACHE``).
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
        resp = _http("GET", f"{_BASE_NAPI}{_SUGGESTIONS_PATH}",
                     params=params, headers={"Accept": _ACCEPT_V2}, proxies=proxies)
    except Exception as e:
        log.warning(f"BusBud BFF: suggestions falhou p/ '{city.name}' ({type(e).__name__}: {e})")
        return None
    if resp.status_code != 200:
        log.warning(f"BusBud BFF: suggestions HTTP {resp.status_code} p/ '{city.name}'")
        return None
    try:
        items = json.loads(resp.content).get("suggestions") or []
    except (ValueError, AttributeError):
        log.warning(f"BusBud BFF: suggestions não-JSON p/ '{city.name}'")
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
            continue
        name_ok = _normalize(str(item.get("label") or item.get("city_name") or "")) == target
        region = _normalize(((item.get("hierarchy_info") or {}).get("region") or {}).get("name") or "")
        candidates.append({"item": item, "score": int(name_ok) * 2 + int(bool(uf_name) and region == uf_name)})

    best = max(candidates, key=lambda c: c["score"]) if candidates else None
    city_id = None
    if best is not None and best["score"] >= 2:
        city_id = best["item"].get("geo_entity_id")
        log.debug(f"BusBud BFF: '{city.name}, {city.state}' -> {city_id} (score {best['score']})")
    if city_id:
        _CITY_ID_CACHE[cache_key] = city_id
    else:
        log.info(f"BusBud BFF: cidade '{city.name}, {city.state}' não encontrada no napi")
        _CITY_ID_CACHE[cache_key] = None
    return city_id


def fetch_busbud_bff(
    origin: City,
    destination: City,
    travel_date: date,
    passengers: int = 1,
    proxies: dict[str, str] | None = None,
) -> dict | None:
    """Busca direta no napi v3 do domínio-mae (sem browser).

    Bootstrap no www (shell guest; cache c/ TTL — re-bootstrap só quando
    vencido ou 401/404) → resolve as cidades no host dedicado (cache
    COMPARTILHADA c/ o Buson) → ``POST /searches`` → poll em
    ``https://napi.busbud.com`` (o poll no proxy www cai em 403
    ``missing_validation`` — ver docstring do módulo), c/ teto
    wall-clock (``napi_shared.poll_napi``). Retorna o JSON do poll final
    (``{"trips": [...], "related": {...}}``) ou None em qualquer falha —
    o caller cai no browser (``busbud.py``).
    """
    session = _GUEST_SESSION.get(_bootstrap_guest_session, proxies)
    if session is None:
        return None
    cookies, token = session["cookies"], session["token"]
    napi_headers = {"x-busbud-token": token, "x-request-id": str(int(time.time() * 1000))}

    from_uuid = resolve_busbud_city_id(origin, proxies=proxies)
    to_uuid = resolve_busbud_city_id(destination, proxies=proxies)
    if not from_uuid or not to_uuid:
        log.info(f"BusBud BFF: cidade sem geo_entity_id ({origin.name}/{destination.name}) — usando browser")
        return None

    body = {
        "legs": [
            {
                "origin": {"type": "city", "id": from_uuid},
                "destination": {"type": "city", "id": to_uuid},
                "date": travel_date.isoformat(),
            }
        ],
        # O napi v3 espera um array de passageiros (idem Buson); vazio dá 400
        # "Invalid Request body" no POST.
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
        resp = _post_searches(body, napi_headers, cookies, proxies)
    except Exception as e:
        log.warning(f"BusBud BFF: /searches falhou ({type(e).__name__}: {e}) — usando browser")
        return None
    # 401/404 = token guest inválido/vencido: re-bootstrap (forçado) e
    # re-tenta UMA vez — o restante do fluxo segue com a sessão nova.
    if resp.status_code in (401, 404):
        log.info(f"BusBud BFF: /searches HTTP {resp.status_code} (token guest inválido) — re-bootstrap")
        _GUEST_SESSION.invalidate()
        session = _GUEST_SESSION.get(_bootstrap_guest_session, proxies, force=True)
        if session is None:
            return None
        cookies, token = session["cookies"], session["token"]
        napi_headers = {"x-busbud-token": token, "x-request-id": str(int(time.time() * 1000))}
        try:
            resp = _post_searches(body, napi_headers, cookies, proxies)
        except Exception as e:
            log.warning(f"BusBud BFF: /searches (retry pós re-bootstrap) falhou ({type(e).__name__}: {e}) — usando browser")
            return None
    if resp.status_code not in (200, 201):
        log.warning(f"BusBud BFF: /searches HTTP {resp.status_code} — usando browser")
        return None
    try:
        created = json.loads(resp.content)
    except ValueError:
        log.warning("BusBud BFF: /searches não-JSON — usando browser")
        return None
    poll_path = ((created.get("metadata") or {}).get("links") or {}).get("poll")
    if not poll_path:
        log.info("BusBud BFF: /searches não devolveu links.poll — usando browser")
        return None

    # poll c/ teto wall-clock no host dedicado (mesmo resultado de timeout
    # de sempre: None -> browser); o loop inteiro vive em napi_shared.
    poll_url = f"{_BASE_NAPI}{poll_path}&format=related"
    poll_headers = {"Accept": _ACCEPT_V3, **napi_headers}
    return poll_napi(
        _http, "GET", poll_url, poll_headers, cookies, proxies,
        timeout_s=BFF_HTTP_TIMEOUT_S, label="BusBud BFF",
    )


def _post_searches(body: dict, napi_headers: dict, cookies: dict,
                   proxies: dict[str, str] | None):
    """``POST /searches`` no host dedicado (o 401/404 do re-bootstrap chama 2x)."""
    return _http(
        "POST",
        f"{_BASE_NAPI}{_SEARCH_PATH}",
        params={"lang": "pt", "locale": "pt-br", "currency": "BRL"},
        json_body=body,
        headers={"Accept": _ACCEPT_V3, **napi_headers},
        cookies=cookies,
        proxies=proxies,
    )


def _related_index(data: dict) -> tuple[dict, dict]:
    """(related.segments por chave, related.operators por id)."""
    related = data.get("related") or {}
    segments = related.get("segments")
    seg_index: dict = {}
    if isinstance(segments, dict):
        seg_index = {str(k): v for k, v in segments.items() if isinstance(v, dict)}
    elif isinstance(segments, list):
        seg_index = {str(s.get("id")): s for s in segments if isinstance(s, dict) and s.get("id")}
    operators = related.get("operators")
    op_index: dict = {}
    if isinstance(operators, dict):
        op_index = {str(k): v for k, v in operators.items() if isinstance(v, dict)}
    elif isinstance(operators, list):
        op_index = {str(o.get("id")): o for o in operators if isinstance(o, dict) and o.get("id")}
    return seg_index, op_index


def _segment_times(segment: dict) -> tuple[str | None, str | None]:
    """(departure, arrival) do segmento (timestamps ``-03:00`` do napi v3)."""
    dep = segment.get("departure_time") or {}
    arr = segment.get("arrival_time") or {}
    dep_ts = dep.get("timestamp") if isinstance(dep, dict) else None
    arr_ts = arr.get("timestamp") if isinstance(arr, dict) else None
    return dep_ts, arr_ts


def _wall_time(ts: str | None) -> str | None:
    """Timestamp do napi (``...T01:15:00-03:00``) -> hora local naive
    (``2027-01-08T01:15:00``): sem o offset, o xid sintético casa na regex
    composta (mesma forma do Buson — datas naive, regra de negócio BRT)."""
    if not ts:
        return None
    ts = re.sub(r"(?:Z|[+-]\d{2}:?\d{2})$", "", ts)
    return ts[:19] or None


def _synthetic_xid(company: str, segment: dict) -> str | None:
    """Monta o xid composto quando o do segmento é sintético (``segment_0_0``).

    Usa ``class.xid`` como tipo de veículo, ``departure_time/arrival_time``
    (horas locais, tz removida) e o nome do operador como companhia — o que
    permite reusar a regex/``parse_buson_trip`` do Buson.
    """
    dep_raw, arr_raw = _segment_times(segment)
    dep_ts, arr_ts = _wall_time(dep_raw), _wall_time(arr_raw)
    if not dep_ts or not arr_ts:
        return None
    vehicle = segment.get("class") or {}
    bus_type = vehicle.get("xid") or vehicle.get("name") or "CONVENCIONAL"
    return f"{company}:{bus_type}:{dep_ts}:{arr_ts}"


def _stop_name(stop: Any) -> str | None:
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


def parse_busbud_bff(
    data: dict,
    origin: City,
    destination: City,
    travel_date: date,
) -> list[TripSegment]:
    """Extrai trechos do poll do napi v3 do domínio-mae.

    Mesma forma do Buson com o ajuste documentado no topo: o elo preço→
    segmento é ``segment_ids[0]`` (chave do ``related.segments``) e, com xid
    sintético, os campos vêm do próprio segmento + ``related.operators``.
    O parsing de datas/horários e a regex do xid reusam
    ``parse_buson_trip`` (mesma plataforma); dedupe por
    (empresa, saída, chegada, preço) — padrão da casa.
    """
    seg_index, op_index = _related_index(data)
    trips: list[TripSegment] = []
    seen: set[tuple] = set()
    for raw in data.get("trips") or []:
        for price_entry in raw.get("prices") or []:
            nested = price_entry.get("prices") or {}
            total = nested.get("total")
            if total is None:
                total = price_entry.get("total")  # formato legado plano (v2)
            if not total:
                continue
            seg_key = (price_entry.get("segment_ids") or [None])[0]
            segment = seg_index.get(str(seg_key)) if seg_key is not None else None

            # xid efetivo: o do segmento (composto ou sintético) — o
            # ``segment_xids[0]`` da entrada de preço vem sintético no
            # domínio-mae e NÃO é index p/ o related.
            xid = (segment or {}).get("xid") or ""
            match = _COMPOUND_XID_RE.match(xid)
            if not match:
                operator = op_index.get(str((segment or {}).get("operator_id")))
                company = (operator or {}).get("name") or (operator or {}).get("xid") or ""
                if not company or not segment:
                    continue
                xid = _synthetic_xid(company, segment)
                if not xid:
                    continue

            vehicle = (segment or {}).get("vehicle") or {}
            amenities = [str(a) for a in (vehicle.get("amenities") or []) if a]
            stops = [name for name in (_stop_name(s) for s in ((segment or {}).get("stops") or [])) if name]

            flat = {"prices": [{"total": total, "segment_xids": [xid]}]}
            segment_out = parse_buson_trip(
                flat, origin, destination, travel_date,
                amenities=amenities, stops=stops,
            )
            if not segment_out:
                continue
            segment_out.source = "busbud"
            key = (segment_out.bus_company, segment_out.departure.strftime("%H:%M"),
                   segment_out.arrival.strftime("%H:%M"), segment_out.price_brl)
            if key in seen:
                continue
            seen.add(key)
            trips.append(segment_out)
    return trips


# T1 (consumo): o shape do poll é o da plataforma — a sentinela de drift
# (shape_hash + missing_keys) reusa as funções do módulo do Buson.

__all__ = [
    "fetch_busbud_bff", "parse_busbud_bff", "resolve_busbud_city_id",
    "shape_fingerprint", "bff_missing_keys",
]
