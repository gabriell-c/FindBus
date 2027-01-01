"""
URLs de busca dos sites de ônibus.

Buser só aceita /onibus/{origem-uf}/{destino-uf}?data=YYYY-MM-DD.
/busca?from=... dá 404.
"""
import logging
import unicodedata
from datetime import date, datetime
from typing import Union

from src.core.models import City

log = logging.getLogger(__name__)


DateLike = Union[datetime, date, str]


def _date_iso(travel_date: DateLike) -> str:
    if isinstance(travel_date, datetime):
        return travel_date.strftime("%Y-%m-%d")
    if isinstance(travel_date, date):
        return travel_date.isoformat()
    text = str(travel_date).strip()
    if "/" in text:
        day, month, year = text.split("/")
        return f"{year}-{month.zfill(2)}-{day.zfill(2)}"
    return text[:10]


def _date_ida(travel_date: DateLike) -> str:
    """Formato ``?ida=DD-MM-YYYY`` da QueroPassagem (ex.: 02-01-2027)."""
    year, month, day = _date_iso(travel_date).split("-")
    return f"{day}-{month}-{year}"


def _ascii_slug(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    return ascii_text.lower().replace("'", "").replace(" ", "-").replace("/", "-")


def _city_slug(city: City, source: str) -> str:
    if source == "buser" and city.slug_buser:
        return city.slug_buser
    name = _ascii_slug(city.name)
    state = (city.state or "").lower()
    if state and not name.endswith(f"-{state}"):
        return f"{name}-{state}"
    return name


def build_clickbus_url(origin: City, destination: City, travel_date: DateLike) -> str:
    orig_slug = _city_slug(origin, "clickbus")
    dest_slug = _city_slug(destination, "clickbus")
    return (
        f"https://www.clickbus.com.br/onibus/{orig_slug}/{dest_slug}"
        f"?data={_date_iso(travel_date)}"
    )


def build_buser_url(origin: City, destination: City, travel_date: DateLike) -> str:
    orig_slug = _city_slug(origin, "buser")
    dest_slug = _city_slug(destination, "buser")
    return (
        f"https://www.buser.com.br/onibus/{orig_slug}/{dest_slug}"
        f"?data={_date_iso(travel_date)}"
    )


def build_flixbus_url(origin: City, destination: City, travel_date: DateLike) -> str:
    orig_slug = _city_slug(origin, "flixbus")
    dest_slug = _city_slug(destination, "flixbus")
    return (
        f"https://www.flixbus.com.br/onibus/{orig_slug}/{dest_slug}"
        f"?data={_date_iso(travel_date)}"
    )


def build_deonibus_url(origin: City, destination: City) -> str:
    """URL de busca DeOnibus: {origem}-todos-para-{destino}-todos (sem data na URL).

    Mesmo padrão que o scraper deonibus e o backend/main.py usam.
    """

    def deonibus_slug(city: City) -> str:
        if city.slug_deonibus:
            return city.slug_deonibus
        base = _ascii_slug(city.name)
        state = (city.state or "").lower()
        return f"{base}-{state}" if state else base

    return f"https://deonibus.com/passagens-de-onibus/{deonibus_slug(origin)}-todos-para-{deonibus_slug(destination)}-todos"


def build_queropassagem_url(origin: City, destination: City, travel_date: DateLike) -> str:
    """URL de busca QueroPassagem: /onibus/{origem}-para-{destino}?ida=DD-MM-YYYY.

    É o deep-link GET real da página de rota (o BFF T15 lê o JWT assinado
    dessa página em ``data-original-searches`` e chama ``GET /search/<jwt>``).
    O slug segue o padrão do site ``{nome-ascii}-{uf}`` — mesmíssima forma
    que a lista de cidades do site usa (ver docs/recon_queropassagem.md).
    """
    o = origin.slug_queropassagem or _city_slug(origin, "queropassagem")
    d = destination.slug_queropassagem or _city_slug(destination, "queropassagem")
    return f"https://www.queropassagem.com.br/onibus/{o}-para-{d}?ida={_date_ida(travel_date)}"


# P6: fontes CONHECIDAS que não têm deep-link GET estável — a webapp faz
# fallback para a home de busca da operadora. Tratadas à parte das fontes
# desconhecidas: ambas caem em None, mas o warning muda ("sem URL de booking
# (fallback p/ home)" vs. "fonte desconhecida"). T15 (2027-01): queropassagem
# ganhou deep-link real (build_queropassagem_url) e saiu do conjunto.
_KNOWN_SOURCES_WITHOUT_BOOKING_URL: frozenset[str] = frozenset(
    {"buson", "blablacar"}
)


def get_booking_url(source: str, origin: City, destination: City, travel_date: DateLike) -> str | None:
    """URL de booking por fonte.

    - fonte conhecida SEM deep-link (buson/blablacar) → None com
      log.warning "sem URL de booking (fallback p/ home)" — nunca a mensagem
      enganosa de "fonte desconhecida" (são conhecidas; só não têm URL
      direta; quem chama cai na home da operadora);
    - fonte desconhecida → None com log.warning nomeando a source.
    Nunca caímos silenciosamente em uma URL errada de outra operadora.
    """
    source_lower = (source or "").lower()
    if "buser" in source_lower:
        return build_buser_url(origin, destination, travel_date)
    if "clickbus" in source_lower:
        return build_clickbus_url(origin, destination, travel_date)
    if "flixbus" in source_lower:
        return build_flixbus_url(origin, destination, travel_date)
    if "deonibus" in source_lower:
        return build_deonibus_url(origin, destination)
    if "queropassagem" in source_lower:
        # T15: deep-link GET real (a página de rota emite o JWT da BFF)
        return build_queropassagem_url(origin, destination, travel_date)
    # P6: fonte conhecida sem deep-link → None com o warning correto
    if any(k in source_lower for k in _KNOWN_SOURCES_WITHOUT_BOOKING_URL):
        log.warning(
            "Fonte '%s' não tem URL de booking (deep-link GET) — "
            "chamador deve fazer fallback p/ home da operadora.", source,
        )
        return None
    log.warning("Fonte desconhecida '%s' para URL de booking — retornando None.", source)
    return None
