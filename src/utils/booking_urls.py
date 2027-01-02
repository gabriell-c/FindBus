"""
URLs de busca dos sites de ônibus — FONTE UNICA do link de booking (item 17).

Cada operadora tem slugs e query string próprios — a URL que entregamos ao
usuário é a MESMA que o scraper navega de fato:

- ``clickbus``/``flixbus``/``deonibus``: o builder que o módulo do scraper
  exporta (``src/scrapers/clickbus.py`` etc.) — ex.: o FlixBus é
  ``shop.flixbus.com.br/search?departureCity=...``, não o caminho legado
  ``flixbus.com.br/onibus`` que as cópias antigas daqui haviam divergido;
- ``buser``/``queropassagem``: os builders deste módulo (usados em
  produção pelas próprias fontes: ``buser.py`` e ``queropassagem_bff.py``);
- ``buson``/``busbud``: sem deep-link GET estável — o chamador faz
  fallback para a home da operadora (regra P6, documentada no dispatcher).

Item 17 (débito técnico): as cópias divergentes que viviam aqui
(``build_clickbus_url``/``build_flixbus_url``/``build_deonibus_url`` do
módulo — metade morta, usada só por testes/probes) foram removidas; o
dispatcher ``get_booking_url`` delega pros builders de referência acima.
O backend faz o MESMO (``build_real_booking_url`` em ``backend/main.py``):
ninguém mantém mais uma URL "à mão".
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


def _as_date(travel_date: DateLike) -> date | None:
    """Coerce ``DateLike`` p/ ``date`` (os builders de referência tomam
    ``date``); string não-parseável → None (o dispatcher devolve None
    honesta, nunca URL inventada)."""
    if isinstance(travel_date, datetime):
        return travel_date.date()
    if isinstance(travel_date, date):
        return travel_date
    try:
        return date.fromisoformat(_date_iso(travel_date))
    except ValueError:
        return None


def build_buser_url(origin: City, destination: City, travel_date: DateLike) -> str:
    """Buser: só ``/onibus/{origem-uf}/{destino-uf}?data=YYYY-MM-DD``
    (``/busca?from=...`` dá 404). Usado em produção pelo ``buser.py``."""
    orig_slug = _city_slug(origin, "buser")
    dest_slug = _city_slug(destination, "buser")
    return (
        f"https://www.buser.com.br/onibus/{orig_slug}/{dest_slug}"
        f"?data={_date_iso(travel_date)}"
    )


def build_queropassagem_url(origin: City, destination: City, travel_date: DateLike) -> str:
    """URL de busca QueroPassagem: /onibus/{origem}-para-{destino}?ida=DD-MM-YYYY.

    É o deep-link GET real da página de rota (o BFF T15 lê o JWT assinado
    dessa página em ``data-original-searches`` e chama ``GET /search/<jwt>``).
    O slug segue o padrão do site ``{nome-ascii}-{uf}`` — mesmíssima forma
    que a lista de cidades do site usa (ver docs/recon_queropassagem.md).
    Usado em produção pelo ``queropassagem_bff.py``.
    """
    o = origin.slug_queropassagem or _city_slug(origin, "queropassagem")
    d = destination.slug_queropassagem or _city_slug(destination, "queropassagem")
    return f"https://www.queropassagem.com.br/onibus/{o}-para-{d}?ida={_date_ida(travel_date)}"


def _reference_builder(source_lower: str, origin: City, destination: City,
                       travel_date: DateLike) -> str | None:
    """Builders de referência — a FONTE UNICA do que cada fonte exporta.

    ``clickbus``/``flixbus``/``deonibus``: o builder do próprio módulo do
    scraper (a URL que ele navega; o FlixBus usa o padrão
    ``shop.flixbus.com.br/search`` — a referência do item 17). Os imports
    ficam NO FUNÇÃO: este é um módulo folha de ``src/utils`` e não puxa a
    árvore dos scrapers (camoufox e cia.) no import — o MESMO padrão que
    ``buser.py``/``queropassagem_bff.py`` usam na direção oposta.
    Devolve None quando a cidade não tem o slug do provedor ou a data não
    parseia — o dispatcher decide o warning.
    """
    d = _as_date(travel_date)
    if d is None:
        return None
    if "clickbus" in source_lower:
        from src.scrapers.clickbus import build_clickbus_url
        return build_clickbus_url(origin, destination, d)
    if "flixbus" in source_lower:
        from src.scrapers.flixbus import build_flixbus_url
        return build_flixbus_url(origin, destination, d)
    if "deonibus" in source_lower:
        from src.scrapers.deonibus import build_deonibus_url
        return build_deonibus_url(origin, destination, d)
    if "buser" in source_lower:
        return build_buser_url(origin, destination, d)
    if "queropassagem" in source_lower:
        return build_queropassagem_url(origin, destination, d)
    return None


# P6: fontes CONHECIDAS que não têm deep-link GET estável — a webapp faz
# fallback para a home de busca da operadora. Tratadas à parte das fontes
# desconhecidas: ambas caem em None, mas o warning muda ("sem URL de booking
# (fallback p/ home)" vs. "fonte desconhecida"). T15 (2027-01): queropassagem
# ganhou deep-link real (build_queropassagem_url) e saiu do conjunto.
_KNOWN_SOURCES_WITHOUT_BOOKING_URL: frozenset[str] = frozenset(
    {"buson", "blablacar"}
)

# Fontes conhecidas COM builder de referência (item 17).
_KNOWN_SOURCES_WITH_BOOKING_URL: tuple[str, ...] = (
    "clickbus", "flixbus", "deonibus", "buser", "queropassagem",
)


def get_booking_url(source: str, origin: City, destination: City, travel_date: DateLike) -> str | None:
    """URL de booking por fonte — delega à FONTE UNICA (item 17).

    - fonte conhecida → o builder que a fonte usa de fato (ver
      ``_reference_builder``); builder que devolve None (cidade sem o slug
      do provedor, data inparseável) → None com warning próprio — nunca
      caímos silenciosamente em uma URL errada de outra operadora;
    - fonte conhecida SEM deep-link (buson/blablacar) → None com
      log.warning "sem URL de booking (fallback p/ home)" — nunca a
      mensagem enganosa de "fonte desconhecida" (são conhecidas; só não têm
      URL direta; quem chama cai na home da operadora);
    - fonte desconhecida → None com log.warning nomeando a source.
    """
    source_lower = (source or "").lower()
    url = _reference_builder(source_lower, origin, destination, travel_date)
    if url is not None:
        return url
    # P6: fonte conhecida sem deep-link → None com o warning correto
    if any(k in source_lower for k in _KNOWN_SOURCES_WITHOUT_BOOKING_URL):
        log.warning(
            "Fonte '%s' não tem URL de booking (deep-link GET) — "
            "chamador deve fazer fallback p/ home da operadora.", source,
        )
        return None
    if not any(k in source_lower for k in _KNOWN_SOURCES_WITH_BOOKING_URL):
        log.warning("Fonte desconhecida '%s' para URL de booking — retornando None.", source)
        return None
    log.warning(
        "Fonte '%s' conhecida mas sem slug/provider p/ montar a URL de booking — "
        "retornando None (o builder de referência recusou).", source,
    )
    return None
