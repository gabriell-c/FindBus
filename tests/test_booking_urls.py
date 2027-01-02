"""Booking URL — FONTE UNICA por operadora (item 17).

Cada operadora tem slugs e query string próprios; a URL que o usuário
recebe é a MESMA que o scraper navega de fato:

- ``clickbus``/``flixbus``/``deonibus``: o builder do próprio módulo do
  scraper (``src/scrapers/clickbus.py`` etc. — a referência; ex.: o FlixBus
  usa ``shop.flixbus.com.br/search``, não o caminho legado que as cópias
  antigas de ``src/utils/booking_urls.py`` haviam divergido);
- ``buser``/``queropassagem``: os builders de ``src/utils/booking_urls.py``
  (usados em produção pelas próprias fontes);
- ``buson``/``blablacar``: sem deep-link GET estável (P6) → None com o
  warning "não tem URL de booking (fallback p/ home)" — nunca a mensagem
  enganosa de "Fonte desconhecida".

As cópias divergentes que viviam no módulo utils (metade morta) foram
removidas no item 17; ``get_booking_url`` agora é o dispatcher da fonte
única.
"""
import logging
from datetime import date, datetime

from src.core.models import City
from src.scrapers.clickbus import build_clickbus_url
from src.scrapers.deonibus import build_deonibus_url
from src.scrapers.flixbus import build_flixbus_url
from src.utils.booking_urls import (
    build_buser_url,
    build_queropassagem_url,
    get_booking_url,
)


def _city(name: str, state: str, **slugs: str | None) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        latitude=0.0,
        longitude=0.0,
        **slugs,
    )


# ── Builders de referência (o que cada fonte exporta) ───────────────────

def test_buser_url_uses_onibus_path_not_busca():
    origin = _city("Ribeirão Preto", "SP", slug_buser="ribeirao-preto-sp")
    dest = _city("Campinas", "SP", slug_buser="campinas-sp")
    url = build_buser_url(origin, dest, datetime(2026, 10, 2))
    assert url == "https://www.buser.com.br/onibus/ribeirao-preto-sp/campinas-sp?data=2026-10-02"
    assert "/busca?" not in url


def test_clickbus_url_uses_the_url_the_scraper_navigates():
    """Referência: o scraper ClickBus navega em ?departureDate c/ slug_clickbus."""
    origin = _city("Ribeirão Preto", "SP", slug_clickbus="ribeirao-preto-sp")
    dest = _city("Dourados", "MS", slug_clickbus="dourados-ms")
    url = build_clickbus_url(origin, dest, date(2026, 10, 2))
    assert url == "https://www.clickbus.com.br/onibus/ribeirao-preto-sp/dourados-ms?departureDate=2026-10-02"


def test_clickbus_url_without_provider_slugs_returns_none():
    url = build_clickbus_url(_city("Ribeirão Preto", "SP"), _city("São Paulo", "SP"), date(2026, 10, 2))
    assert url is None


def test_flixbus_url_uses_the_shop_search_reference():
    """Referência do item 17: o FlixBus navega em shop.flixbus.com.br/search
    (slug SEM UF + rideDate DD.MM.YYYY) — é essa a URL que o scraper usa."""
    origin = _city("São Paulo", "SP", slug_flixbus="sao-paulo")
    dest = _city("Rio de Janeiro", "RJ", slug_flixbus="rio-de-janeiro")
    url = build_flixbus_url(origin, dest, date(2026, 10, 2))
    assert url == (
        "https://shop.flixbus.com.br/search?departureCity=sao-paulo"
        "&arrivalCity=rio-de-janeiro&rideDate=02.10.2026"
    )
    assert "/onibus/" not in url  # NÃO o caminho legado (as cópias antigas divergiram)


def test_flixbus_url_without_provider_slugs_returns_none():
    url = build_flixbus_url(_city("São Paulo", "SP"), _city("Rio de Janeiro", "RJ"), date(2026, 10, 2))
    assert url is None


def test_deonibus_url_uses_deonibus_deep_link():
    origin = _city("Ribeirão Preto", "SP", slug_deonibus="ribeirao-preto-sp")
    dest = _city("São Paulo", "SP", slug_deonibus="sao-paulo-sp")
    url = build_deonibus_url(origin, dest, date(2026, 10, 2))
    assert url == "https://deonibus.com/passagens-de-onibus/ribeirao-preto-sp-todos-para-sao-paulo-sp-todos"


def test_deonibus_url_without_slugs_falls_back_to_computed_slug():
    url = build_deonibus_url(_city("Campo Grande", "MS"), _city("Curitiba", "PR"), date(2026, 10, 2))
    assert url == "https://deonibus.com/passagens-de-onibus/campo-grande-ms-todos-para-curitiba-pr-todos"


def test_queropassagem_url_uses_route_deep_link():
    """T15: a página de rota emite o JWT da BFF — o deep-link GET real."""
    origin = _city("São Paulo", "SP")
    dest = _city("Rio de Janeiro", "RJ")
    url = build_queropassagem_url(origin, dest, "02/01/2027")
    assert url == "https://www.queropassagem.com.br/onibus/sao-paulo-sp-para-rio-de-janeiro-rj?ida=02-01-2027"


# ── Dispatcher get_booking_url (a FONTE UNICA) ────────────────────────────

def test_get_booking_url_deonibus_returns_deonibus_url():
    origin = _city("Ribeirão Preto", "SP")
    dest = _city("São Paulo", "SP")
    url = get_booking_url("deonibus", origin, dest, datetime(2026, 10, 2))
    assert url == "https://deonibus.com/passagens-de-onibus/ribeirao-preto-sp-todos-para-sao-paulo-sp-todos"


def test_get_booking_url_dispatches_to_the_reference_builders():
    """Cada fonte conhecida sai pelo builder QUE A FONTE USA — 1 fonte de
    verdade (item 17); os dados de cada operadora não vaza pra URL de outra."""
    origin = _city("Ribeirão Preto", "SP",
                   slug_buser="ribeirao-preto-sp",
                   slug_clickbus="ribeirao-preto-sp",
                   slug_flixbus="ribeirao-preto")
    dest = _city("Campinas", "SP",
                 slug_buser="campinas-sp",
                 slug_clickbus="campinas-sp",
                 slug_flixbus="campinas")
    assert get_booking_url("buser", origin, dest, "02/10/2026") == build_buser_url(origin, dest, "02/10/2026")
    assert get_booking_url("clickbus", origin, dest, "02/10/2026") == build_clickbus_url(origin, dest, date(2026, 10, 2))
    assert get_booking_url("flixbus", origin, dest, "02/10/2026") == build_flixbus_url(origin, dest, date(2026, 10, 2))


def test_get_booking_url_unknown_source_returns_none():
    origin = _city("Ribeirão Preto", "SP")
    dest = _city("São Paulo", "SP")
    assert get_booking_url("xyz", origin, dest, datetime(2026, 10, 2)) is None
    assert get_booking_url("", origin, dest, datetime(2026, 10, 2)) is None
    assert get_booking_url(None, origin, dest, datetime(2026, 10, 2)) is None


def test_get_booking_url_queropassagem_returns_route_deep_link():
    """T15: qpx ganhou deep-link real (página de rota) — sai do 'sem URL'."""
    origin = _city("São Paulo", "SP")
    dest = _city("Rio de Janeiro", "RJ")
    url = get_booking_url("queropassagem", origin, dest, "02/01/2027")
    assert url == build_queropassagem_url(origin, dest, "02/01/2027")
    assert url.startswith("https://www.queropassagem.com.br/onibus/")


def test_get_booking_url_known_source_without_deeplink_returns_none(caplog):
    """P6 (ajustado p/ T15): buson/blablacar não têm deep-link GET — caem em
    None com o warning 'não tem URL de booking (fallback p/ home)', NÃO a
    mensagem enganosa de 'Fonte desconhecida'. queropassagem saiu do conjunto
    em T15 (agora tem deep-link real, ver teste acima)."""
    origin = _city("Ribeirão Preto", "SP")
    dest = _city("São Paulo", "SP")
    with caplog.at_level(logging.WARNING, logger="src.utils.booking_urls"):
        for src in ("buson", "blablacar"):
            assert get_booking_url(src, origin, dest, datetime(2026, 10, 2)) is None
        # as 2 fontes conhecidas sem deep-link caíram no caminho certo:
        assert sum(
            "não tem URL de booking" in r.getMessage()
            for r in caplog.records if r.name == "src.utils.booking_urls"
        ) == 2
        # e NENHUMA foi tratada como 'desconhecida':
        assert not any(
            "Fonte desconhecida" in r.getMessage()
            for r in caplog.records if r.name == "src.utils.booking_urls"
        )


def test_get_booking_url_known_source_without_provider_slug_returns_none(caplog):
    """Fonte conhecida mas cidade SEM o slug do provedor → None honesta
    (builder de referência recusa) — nunca URL inventada de outra operadora."""
    origin = _city("Ribeirão Preto", "SP")  # sem slug_clickbus
    dest = _city("São Paulo", "SP")
    with caplog.at_level(logging.WARNING, logger="src.utils.booking_urls"):
        assert get_booking_url("clickbus", origin, dest, datetime(2026, 10, 2)) is None
        assert any(
            "sem slug/provider" in r.getMessage()
            for r in caplog.records if r.name == "src.utils.booking_urls"
        )


def test_get_booking_url_unparseable_date_returns_none():
    origin = _city("Ribeirão Preto", "SP", slug_clickbus="ribeirao-preto-sp")
    dest = _city("São Paulo", "SP", slug_clickbus="sao-paulo-sp")
    assert get_booking_url("clickbus", origin, dest, "não-é-data") is None
