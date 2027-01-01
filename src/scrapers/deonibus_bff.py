"""DeOnibus BFF — a API interna (Plataforma10) que o front-end do site chama.

O front Next.js do DeOnibus busca serviços numa BFF pública, sem autenticação:

- stops: ``GET p10-stops-api-net.../stops/stops/search?term=<cidade>&idCountry=4``
  → ``items`` com ``id`` (stop) e ``isAgrupador`` (1 = "TODAS" da cidade,
  o equivalente ao sufixo ``-todos`` das URLs DeOnibus).
- busca: ``POST p10-backend-for-frontend.../api/buses/SearchBusTickets``
  → JSON com ``servicios`` (``precio``, ``nombreProveedor``, ``calidad`` e
  datas .NET ``/Date(<epoch-ms>)/`` — UTC; o pipeline é naive BRT).

Zero dependência nova: curl_cffi (mesma lib da BFF do ClickBus, TLS de
navegador). Quando a BFF falha ou vem vazia, o caller cai no caminho
browser do ``deonibus.py`` (mesmo padrão ClickBus).
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone, UTC
from urllib.parse import quote_plus

from curl_cffi import requests

from src.core.models import City, TripSegment
from src.scrapers.utils.fingerprint import shape_fingerprint as _fp_core

log = logging.getLogger(__name__)

_BFF_BASE = "https://p10-backend-for-frontend.prd.plataforma10.com/api"
_STOPS_BASE = "https://p10-stops-api-net.prd.plataforma10.com"
_IDPAIS_BRASIL = 4  # código de país da p10 (lista de países do front: Brasil = 4)
_IDPV_DEONIBUS = 16805  # initialWhiteLabelIdPv do deonibus.com (payload RSC)

# America/Sao_Paulo (UTC-3, sem horário de verão desde 2019): o pipeline é
# naive em hora local — mesmo padrão da conversão da BFF do buser.py.
_BRT_TZ = timezone(timedelta(hours=-3))

_DOTNET_DATE = re.compile(r"Date\((-?\d+)\)")


def _norm(text: str) -> str:
    """'São Paulo' -> 'sao-paulo' (NFD sem acentos, minúsculo, hífens)."""
    ascii_name = "".join(
        c for c in unicodedata.normalize("NFD", text.lower())
        if unicodedata.category(c) != "Mn"
    )
    return ascii_name.replace(" ", "-")


def _http_kwargs(proxies: dict[str, str] | None) -> dict:
    kwargs: dict = {"impersonate": "chrome", "timeout": 45}
    if proxies:
        kwargs["proxies"] = proxies
    return kwargs


def resolve_deonibus_stop_id(
    city: City, proxies: dict[str, str] | None = None
) -> tuple[int, int] | None:
    """Resolve o id numérico p10 do "stop" de uma cidade.

    Prefere a entrada agregadora da cidade (``isAgrupador == 1``, texto
    "(TODAS - BRASIL)") — o equivalente ao sufixo ``-todos`` das URLs
    DeOnibus; sem agregador, usa a primeira parada que casa com o nome da
    cidade na ordem (ranking) da API. Retorna ``(id, isAgrupador)`` ou
    ``None`` quando nada casa.
    """
    url = (
        f"{_STOPS_BASE}/stops/stops/search"
        f"?term={quote_plus(city.name)}&idCountry={_IDPAIS_BRASIL}"
    )
    try:
        resp = requests.get(url, headers={"Accept": "application/json"},
                            **_http_kwargs(proxies))
    except Exception as e:
        log.warning(f"DeOnibus BFF: stops falhou pra '{city.name}' ({type(e).__name__}: {e})")
        return None
    if resp.status_code != 200:
        log.warning(f"DeOnibus BFF: stops HTTP {resp.status_code} pra '{city.name}'")
        return None
    try:
        items = resp.json().get("items") or []
    except (ValueError, AttributeError):
        log.warning(f"DeOnibus BFF: stops resposta não-JSON pra '{city.name}'")
        return None

    wanted = _norm(city.name)
    matches = [it for it in items if isinstance(it, dict) and wanted in _norm(str(it.get("text", "")))]
    if not matches:
        log.warning(f"DeOnibus BFF: nenhum stop p10 pra cidade '{city.name}'")
        return None
    aggregator = next((it for it in matches if it.get("isAgrupador") == 1), None)
    chosen = aggregator if aggregator is not None else matches[0]
    try:
        return int(chosen["id"]), 1 if aggregator is not None else 0
    except (KeyError, TypeError, ValueError):
        return None


def fetch_deonibus_bff(
    origin: City, destination: City, travel_date: date,
    proxies: dict[str, str] | None = None, passengers: int = 1,
) -> dict | None:
    """Busca direta na BFF do DeOnibus sem abrir browser (tentativa barata).

    Resolve os stops origem/destino e faz o POST em
    ``/buses/SearchBusTickets``. Retorna o JSON completo (com
    ``servicios``) em sucesso; ``None`` em qualquer falha (o caller usa o
    browser como fonte confiável). ``travel_date`` pode vir como
    ``datetime`` (pipeline do backend) — normaliza para a data.
    """
    origin_stop = resolve_deonibus_stop_id(origin, proxies)
    dest_stop = resolve_deonibus_stop_id(destination, proxies)
    if not origin_stop or not dest_stop:
        return None

    day = travel_date.date() if isinstance(travel_date, datetime) else travel_date
    payload = {
        "IdPv": _IDPV_DEONIBUS,
        "IdPais": _IDPAIS_BRASIL,
        "IdPadOrigen": origin_stop[0],
        "IdPadDestino": dest_stop[0],
        "FechaIda": day.isoformat(),
        "FechaVuelta": None,
        "Adultos": passengers,
        "Menores": 0,
        "Infantes": 0,
        "OrigenEsAgrupador": origin_stop[1],
        "DestinoEsAgrupador": dest_stop[1],
    }
    kwargs = _http_kwargs(proxies)
    kwargs["headers"] = {
        "Content-Type": "application/json; charset=utf-8",
        "Origin": "https://deonibus.com",
        "Referer": "https://deonibus.com/",
    }
    try:
        resp = requests.post(
            f"{_BFF_BASE}/buses/SearchBusTickets",
            data=json.dumps(payload),
            **kwargs,
        )
    except Exception as e:
        log.warning(f"DeOnibus BFF: SearchBusTickets falhou ({type(e).__name__}: {e})")
        return None
    if resp.status_code != 200:
        log.warning(f"DeOnibus BFF: SearchBusTickets HTTP {resp.status_code}")
        return None
    try:
        data = resp.json()
    except ValueError:
        log.warning(f"DeOnibus BFF: SearchBusTickets resposta não-JSON (HTTP {resp.status_code})")
        return None
    if not isinstance(data, dict) or not data.get("servicios"):
        return None
    return data


def _dotnet_date_naive_brt(value: str | None) -> datetime | None:
    """/Date(1799377500000)/ (epoch ms UTC) → datetime naive BRT."""
    if not value:
        return None
    match = _DOTNET_DATE.search(value)
    if not match:
        return None
    try:
        dt = datetime.fromtimestamp(int(match.group(1)) / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None
    return dt.astimezone(_BRT_TZ).replace(tzinfo=None)


def parse_deonibus_bff(
    data: dict, origin: City, destination: City, travel_date: date,
    booking_url: str | None = None,
) -> list[TripSegment]:
    """Extrai trechos do JSON ``/buses/SearchBusTickets`` da BFF p10.

    Datas em BRT-naive via os epoch-milis do campo ``/Date(...)`` (o campo
    ``*SegunCultura`` é display-only e varia por cultura — nunca usado).
    Duplicatas saem por (empresa, saída, chegada, preço, qualidade) —
    mesmo padrão das demais fontes.

    T3 (aditivo): dados já pagos pela BFF que antes eram descartados:

    - ``terminal`` <- ``padOrigen`` (rodoviaria/terminal de partida);
    - ``original_price_brl`` <- ``precioAnteriorMayor`` SÓ quando > 0
      (desconto real; 0/ausente -> None, não inventa);
    - ``seats_available`` <- ``butacas`` (lugares livres; 0/ausente -> None);
    - ``amenities`` <- ``beneficios`` (lista da BFF) + "E-ticket" quando
      ``aceptaEticket``; ausentes/vazios -> ``[]``.
    """
    if booking_url is None:
        from src.scrapers.deonibus import build_deonibus_url
        booking_url = build_deonibus_url(origin, destination, travel_date)

    trips: list[TripSegment] = []
    seen: set[tuple] = set()
    for svc in data.get("servicios") or []:
        price = svc.get("precio")
        if not price or price <= 0:
            continue
        dep = _dotnet_date_naive_brt(svc.get("fechaSalida"))
        arr = _dotnet_date_naive_brt(svc.get("fechaLlegada"))
        if dep is None or arr is None:
            continue

        company = (svc.get("nombreProveedor") or svc.get("nombreProveedorTransportista")
                   or "DeOnibus").strip()
        bus_type = svc.get("calidad")
        # T3: campos aditivos (só quando o dado existe no payload)
        terminal = str(svc.get("padOrigen") or "").strip() or None
        previous_price = svc.get("precioAnteriorMayor")
        original_price_brl = (
            round(float(previous_price), 2)
            if isinstance(previous_price, (int, float)) and previous_price > price
            else None
        )
        seats = svc.get("butacas")
        seats_available = int(seats) if isinstance(seats, (int, float)) and seats >= 0 else None
        amenities = [str(b) for b in (svc.get("beneficios") or []) if b]
        if svc.get("aceptaEticket"):
            amenities.append("E-ticket")

        key = (company, dep, arr, round(float(price), 2), bus_type)
        if key in seen:
            continue
        seen.add(key)

        trips.append(TripSegment(
            origin_city=origin,
            destination_city=destination,
            departure=dep,
            arrival=arr,
            price_brl=round(float(price), 2),
            bus_company=company,
            source="deonibus",
            bus_type=bus_type,
            booking_url=booking_url,
            terminal=terminal,
            original_price_brl=original_price_brl,
            seats_available=seats_available,
            amenities=amenities,
        ))
    return trips


def _first_service_sample(data: dict) -> dict | None:
    """1 amostra de serviço do shape (``servicios[0]``)."""
    for svc in (data or {}).get("servicios") or []:
        if isinstance(svc, dict):
            return svc
    return None


def shape_fingerprint(payload: dict) -> str:
    """Hash estável do shape da BFF p10 (sentinela de drift T1).

    Mesmo payload -> mesmo hash; chave de topo nova/ausente -> hash muda.
    """
    return _fp_core(payload, _first_service_sample(payload))


# T1: chave de topo que a BFF p10 deve trazer. A BFF respondeu mas o
# parser zerou e ela está ausente => entra em missing_keys do bff_drift
# (o shape_hash captura a mudança interna dos serviços).
_EXPECTED_TOP_KEYS: tuple[str, ...] = ("servicios",)


def bff_missing_keys(payload: dict) -> list[str]:
    """T1: chaves de topo esperadas ausentes no payload da BFF p10."""
    if not isinstance(payload, dict):
        return list(_EXPECTED_TOP_KEYS)
    return [k for k in _EXPECTED_TOP_KEYS if k not in payload]
