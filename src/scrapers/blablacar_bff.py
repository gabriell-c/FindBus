"""BlaBlaCar BFF — a resposta do front de ``blablacar.com.br`` sem browser.

Descoberta (2027-01, offline): o ``GET`` na URL de busca (mesma que o caminho
browser usa, ``/search?fn=...&tn=...&db=...&supply=BUS``) é **server-side
rendered** — o HTML 200 embute a resposta crua do endpoint interno
``/trip/search/v9`` (a BFF global de caronas/ônibus, plataforma "comuto")
em ``window["__INFRASTRUCTURE__cache"]``. A chamada direta do
``/trip/search/v9`` fora do site cai em 403 do anti-bot DataDome
(``geo.captcha-delivery.com``), mas a página SSR às vezes passa direto
(sessões "quentes" após o warm-up na home).

O payload embutido (``resultsContent.searchItems``) traz os trechos com
horários (``HH:MM`` + ``dayDelta``), empresa (``provider.profiles[].name``),
preço tokenizado (``R$`` + inteiro + fração) e os parâmetros p/ montar a
URL de reserva real (``multimodalId`` + ``action.parameters``).

Zero dependência nova: curl_cffi (fingerprint TLS do Chrome, mesma lib da
BFF do ClickBus). Quando a BFF falha ou vem vazia, o caller cai no caminho
browser do ``blablacar.py`` (mesmo padrão ClickBus).
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from urllib.parse import quote

from curl_cffi import requests

from src.core.models import City, TripSegment
from src.scrapers.utils.bff_limits import BFF_HTTP_TIMEOUT_S
from src.scrapers.utils.fingerprint import make_bff_missing_keys, make_shape_fingerprint

log = logging.getLogger(__name__)

_BASE = "https://www.blablacar.com.br"

# O marker da cache embutida no HTML SSR; o dict começa logo após o "=".
_INFRA_CACHE_MARK = re.compile(
    r'window\["__INFRASTRUCTURE__cache"\]\s*=\s*', re.S
)

# Preço tokenizado: tokens CURRENCY ("R$ ") + INTEGER ("179" ou "1.234") + FRACTION (",91")
# — o INTEGER pode trazer separador de milhar BRL (ex.: "R$ 1.234,56").
_PRICE_NORM = re.compile(
    r"R\$\s*([0-9]{1,3}(?:\.[0-9]{3})*|[0-9]{1,4}),([0-9]{2})"
)

_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}


def _build_bff_search_url(origin: City, destination: City, travel_date: date) -> str:
    """URL de busca com a qual o SSR devolve os cards (mesma do caminho browser)."""
    from src.scrapers.blablacar import build_blablacar_url

    return build_blablacar_url(origin, destination, travel_date)


def _scan_object_blob(html: str, start: int) -> str | None:
    """Retorna o objeto ``{...}`` que abre em ``start`` (ignorando espaços).

    A contagem de chaves é consciente de strings JSON: ``{``/``}`` dentro de
    ``"..."`` (com escapes ``\\x``) não desequilibram. Devolve ``None`` se o
    texto não abre em ``{`` ou o objeto não fecha no documento.
    """
    i = start
    while i < len(html) and html[i] in " \t\r\n":
        i += 1
    if i >= len(html) or html[i] != "{":
        return None
    depth = 0
    in_str = False
    escape = False
    for j in range(i, len(html)):
        ch = html[j]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return html[i:j + 1]
    return None


def _extract_infrastructure_cache(html: str) -> dict | None:
    """Extrai o dict embutido em ``window["__INFRASTRUCTURE__cache"]``.

    O blob é JS (permite ``undefined``), então normaliza SOMENTE o blob
    (delimitado por ``_scan_object_blob`` — nunca o resto do HTML) antes do
    parse JSON.
    """
    m = _INFRA_CACHE_MARK.search(html)
    if not m:
        return None
    blob = _scan_object_blob(html, m.end())
    if blob is None:
        return None
    normalized = re.sub(r"(?<=[:\[,])\s*undefined\b", " null", blob)
    try:
        cache = json.loads(normalized)
    except json.JSONDecodeError:
        log.warning("BlaBlaCar BFF: cache embutida não é JSON válido")
        return None
    return cache if isinstance(cache, dict) and cache else None


def fetch_blablacar_bff(
    origin: City,
    destination: City,
    travel_date: date,
    proxies: dict[str, str] | None = None,
    timeout: int = BFF_HTTP_TIMEOUT_S,
) -> dict | None:
    """Busca direta na BFF SSR do BlaBlaCar BR (sem browser).

    1. Warm-up na home (estabelece a sessão p/ o anti-bot DataDome) —
       **1 único warm-up por busca**: a sessão (cookies DataDome) persiste
       e é REUTILIZADA na 2ª tentativa, em vez de re-abrir a home;
    2. ``GET`` na URL de busca; 200 → extrai a resposta do
       ``/trip/search/v9`` embutida no HTML e devolve o payload;
    3. 403/falha → tenta UMA vez só (o anti-bot é probabilístico) e, se
       ainda assim não passou, devolve ``None`` — o caller usa o browser
       como fonte confiável.

    ``timeout`` é o teto COMUM das BFFs (``bff_limits``): lido do
    orçamento do ``safe_search``, nunca estoura a janela da tentativa.

    O URL é o mesmo do caminho browser (``/search?fn=...&supply=BUS``);
    o server roda a busca no BFF global e embute a resposta na página —
    é isso que o ``_extract_blablacar_bff`` recupera.
    """
    day = travel_date.date() if isinstance(travel_date, datetime) else travel_date
    url = _build_bff_search_url(origin, destination, day)
    session = requests.Session(impersonate="chrome")
    kwargs: dict = {"headers": _HEADERS, "timeout": timeout, "allow_redirects": True}
    if proxies:
        kwargs["proxies"] = proxies
    try:
        warmup = session.get(_BASE + "/", **kwargs)
    except Exception as e:
        log.warning(f"BlaBlaCar BFF: falha de rede no warm-up: {type(e).__name__}: {e}")
        return None
    for attempt in (1, 2):
        try:
            resp = session.get(url, **kwargs)
        except Exception as e:
            log.warning(
                f"BlaBlaCar BFF: falha de rede (tentativa {attempt}): "
                f"{type(e).__name__}: {e}"
            )
            return None
        if resp.status_code == 200:
            data = _extract_blablacar_bff(resp.text)
            if data:
                return data
            log.info(f"BlaBlaCar BFF: 200 mas sem cache embutida (warmup={warmup.status_code})")
            return None
        log.info(
            f"BlaBlaCar BFF: HTTP {resp.status_code} na tentativa {attempt} "
            f"(warmup={warmup.status_code}) — DataDome"
        )
    return None


def _extract_blablacar_bff(html: str) -> dict | None:
    """HTML 200 → payload do /trip/search/v9 embutido (ou None)."""
    cache = _extract_infrastructure_cache(html)
    if not cache:
        return None
    for value in cache.values():
        if isinstance(value, dict) and isinstance(value.get("value"), dict):
            payload = value["value"]
            if payload.get("resultsContent"):
                return payload
    return None


def _day_delta(itinerary: dict, departure: datetime, arrival: datetime) -> int:
    """Dias a somar à chegada: ``dayDelta`` é ``null`` (sem noite) ou
    ``{"label": "+1"}`` (chegada no dia seguinte); na ausência, ``isOvernight``
    + chegada <= saída decide."""
    raw = itinerary.get("dayDelta")
    if raw is None:
        return 1 if itinerary.get("isOvernight") and arrival <= departure else 0
    if isinstance(raw, dict):
        label = str(raw.get("label") or "").lstrip("+")
        try:
            return int(label)
        except ValueError:
            return 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _parse_tokenized_price(price: dict | None) -> float | None:
    """``[CURRENCY, INTEGER, FRACTION]`` → ``179.91`` (None se incompleto).

    O INTEGER pode ter separador de milhar BRL ("1.234"); o ponto é
    descartado antes de montar o float.
    """
    if not price:
        return None
    tokens = "".join(
        str(t.get("value", "")) for t in price.get("tokenizedPrice") or []
    ).replace("\xa0", " ")
    m = _PRICE_NORM.search(tokens)
    if not m:
        return None
    integer_part = m.group(1).replace(".", "")
    return float(f"{integer_part}.{m.group(2)}")


def _resolve_company(trip: dict) -> str:
    """Nome da transportadora: provider.profiles > profile do item > fallback."""
    details = trip.get("detailedTrip", trip)
    provider = details.get("travelDetails", {}).get("provider") or {}
    for profile in provider.get("profiles") or []:
        name = (profile.get("name") or "").strip()
        if name:
            return name
    profile = trip.get("profile") or {}
    name = (profile.get("name") or "").strip()
    return name or "BlaBlaCar"


def _build_booking_url(trip: dict, search_uuid: str, search_flow_uuid: str,
                       requested_seats: int, fallback: str | None) -> str | None:
    """URL de reserva real do card: /trip?source=...&id=<multimodalId>&...

    Mesmo href que o HTML SSR expõe (ver ``data/debug_blablacar_home.html``):
    a reserva do trecho PRO_PARTNER (ônibus de parceiros tipo Aguias/Cometa)
    é aberta por ``multimodalId`` + uuids da busca + tarifa do passageiro.
    """
    details = trip.get("detailedTrip", trip)
    mid = trip.get("multimodalId") or details.get("multimodalId")
    if not mid or not mid.get("id"):
        return fallback
    action = (details.get("action") or {})
    params = action.get("parameters") or {}
    passengers = (params.get("passengers") or {}).get("value") or []
    p0 = passengers[0] if passengers else {}
    query = (
        f"?source={mid.get('source', 'PRO_PARTNER')}"
        f"&id={quote(mid['id'], safe='')}"
        f"&pro_partner_id={mid.get('pro_partner_id', 'BUSFOR')}"
        f"&requested_seats={requested_seats}"
        f"&search_origin={params.get('searchOrigin', 'BUS_HOME')}"
        f"&search_uuid={params.get('searchUuid') or search_uuid}"
        f"&search_flow_uuid={params.get('searchFlowUuid') or search_flow_uuid}"
    )
    if p0.get("ageCategoryCode"):
        query += f"&p0[ac]={p0['ageCategoryCode']}"
    if p0.get("tariffCode"):
        query += f"&p0[tc]={p0['tariffCode']}"
    return f"{_BASE}/trip{query}"


def parse_blablacar_bff(
    data: dict,
    origin: City,
    destination: City,
    travel_date: date,
    booking_url: str | None = None,
) -> list[TripSegment]:
    """Extrai trechos do payload do /trip/search/v9 (cache embutida do SSR).

    Itens de ``resultsContent.searchItems``:

    - ``HIGHLIGHTED_TRIPS``: destaque do dia (``trips[].detailedTrip``);
    - ``TRIP``: a lista paginada (``~10`` por página, ver ``pagination``);

    Cada trecho: ``HH:MM`` de ``itinerary.departure/arrival`` + ``dayDelta``
    (ou ``isOvernight``), empresa de ``provider.profiles``, preço dos tokens
    e booking URL de ``multimodalId``/``action``. Dedupe por
    (empresa, saída, chegada, preço, tipo).
    """
    content = data.get("resultsContent") or {}
    items = content.get("searchItems") or []
    search_uuid = data.get("searchUUID") or ""
    search_flow_uuid = data.get("searchFlowUUID") or ""

    trips: list[TripSegment] = []
    seen: set[tuple] = set()

    def _process(trip: dict) -> None:
        details = trip.get("detailedTrip", trip)
        itinerary = details.get("travelDetails", {}).get("itinerary") or {}
        dep_info = itinerary.get("departure") or {}
        arr_info = itinerary.get("arrival") or {}
        dep_match = re.match(r"^(\d{2}):(\d{2})", str(dep_info.get("time") or ""))
        arr_match = re.match(r"^(\d{2}):(\d{2})", str(arr_info.get("time") or ""))
        if not dep_match or not arr_match:
            return
        price = _parse_tokenized_price(trip.get("price"))
        if price is None:
            return
        try:
            departure = datetime(
                travel_date.year, travel_date.month, travel_date.day,
                int(dep_match.group(1)), int(dep_match.group(2)),
            )
            arrival = departure.replace(
                hour=int(arr_match.group(1)), minute=int(arr_match.group(2))
            )
        except (TypeError, ValueError):
            return
        day_delta = _day_delta(itinerary, departure, arrival)
        if day_delta:
            arrival += timedelta(days=day_delta)

        company = _resolve_company(trip)
        # "A partir de" é rótulo de preço (trechos HIGHLIGHTED), não classe
        prefix = (trip.get("price") or {}).get("prefix") or None
        bus_type = None if prefix == "A partir de" else prefix
        trip_booking_url = _build_booking_url(
            trip, search_uuid, search_flow_uuid, 1, booking_url
        )
        # T3 (aditivo): dados já pagos pela BFF — amenities/terminal em
        # travelDetails, preço original (antes do desconto) em
        # price.discount.tokenizedOriginalPrice; ausente -> None/[] (não inventa).
        travel_details = details.get("travelDetails", {})
        amenities = [
            str(a.get("label") or a.get("id"))
            for a in (travel_details.get("amenities") or [])
            if isinstance(a, dict) and (a.get("label") or a.get("id"))
        ]
        terminal = (
            str((itinerary.get("departure") or {}).get("secondaryLocation") or "").strip()
            or None
        )
        original_price = _parse_tokenized_price(
            {"tokenizedPrice": ((trip.get("price") or {}).get("discount") or {}).get("tokenizedOriginalPrice")}
        )

        key = (company, departure, arrival, round(price, 2), bus_type)
        if key in seen:
            return
        seen.add(key)
        trips.append(TripSegment(
            origin_city=origin,
            destination_city=destination,
            departure=departure,
            arrival=arrival,
            price_brl=round(price, 2),
            bus_company=company,
            source="blablacar",
            bus_type=bus_type,
            booking_url=trip_booking_url,
            amenities=amenities,
            terminal=terminal,
            original_price_brl=round(original_price, 2) if original_price is not None else None,
        ))

    for item in items:
        item_type = item.get("type")
        if item_type == "HIGHLIGHTED_TRIPS":
            for trip in item.get("trips") or []:
                _process(trip)
        elif item_type == "TRIP":
            _process(item)

    return trips


def _first_trip_sample(payload: dict) -> dict | None:
    """1 amostra de viagem do shape (1ª HIGHLIGHTED com trip ou 1º TRIP).

    Amostra específica do shape do /trip/search/v9 (searchItems) — o
    extrator fica local; o hash/missing_keys saem da fábrica (item 18).
    """
    items = ((payload or {}).get("resultsContent") or {}).get("searchItems") or []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "HIGHLIGHTED_TRIPS" and (item.get("trips") or []):
            return item["trips"][0]
        if item.get("type") == "TRIP":
            return item
    return None


# Item 18 (fábrica): o boilerplate de hash + missing_keys é compartilhado em
# ``src/scrapers/utils/fingerprint.py`` — o hash emitido p/ o MESMO payload
# NÃO muda (mesmo extrator de amostra -> mesmo hash).

# T1: chave de topo que o payload /trip/search/v9 deve trazer. A BFF
# respondeu mas o parser zerou e ela está ausente => entra em missing_keys
# do bff_drift (o shape_hash captura a mudança interna dos items).
_EXPECTED_TOP_KEYS: tuple[str, ...] = ("resultsContent",)

shape_fingerprint = make_shape_fingerprint(_first_trip_sample)
bff_missing_keys = make_bff_missing_keys(_EXPECTED_TOP_KEYS)
