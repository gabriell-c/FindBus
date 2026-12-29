from datetime import datetime

from src.core.models import City
from src.utils.booking_urls import build_buser_url, build_clickbus_url, build_deonibus_url, get_booking_url


def _city(name: str, state: str, slug_buser: str | None = None, slug_deonibus: str | None = None) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        latitude=0.0,
        longitude=0.0,
        slug_buser=slug_buser,
        slug_deonibus=slug_deonibus,
    )


def test_buser_url_uses_onibus_path_not_busca():
    origin = _city("Ribeirão Preto", "SP", "ribeirao-preto-sp")
    dest = _city("Campinas", "SP", "campinas-sp")
    url = build_buser_url(origin, dest, datetime(2026, 10, 2))
    assert url == "https://www.buser.com.br/onibus/ribeirao-preto-sp/campinas-sp?data=2026-10-02"
    assert "/busca?" not in url


def test_clickbus_url_uses_onibus_path():
    origin = _city("São Paulo", "SP")
    dest = _city("Curitiba", "PR")
    url = build_clickbus_url(origin, dest, "02/10/2026")
    assert url == "https://www.clickbus.com.br/onibus/sao-paulo-sp/curitiba-pr?data=2026-10-02"
    assert "/autocarro/" not in url


def test_deonibus_url_uses_deonibus_deep_link():
    origin = _city("Ribeirão Preto", "SP", slug_deonibus="ribeirao-preto-sp")
    dest = _city("São Paulo", "SP", slug_deonibus="sao-paulo-sp")
    url = build_deonibus_url(origin, dest)
    assert url == "https://deonibus.com/passagens-de-onibus/ribeirao-preto-sp-todos-para-sao-paulo-sp-todos"


def test_get_booking_url_deonibus_returns_deonibus_url():
    origin = _city("Ribeirão Preto", "SP")
    dest = _city("São Paulo", "SP")
    url = get_booking_url("deonibus", origin, dest, datetime(2026, 10, 2))
    assert url == "https://deonibus.com/passagens-de-onibus/ribeirao-preto-sp-todos-para-sao-paulo-sp-todos"


def test_get_booking_url_known_sources_return_correct_urls():
    origin = _city("Ribeirão Preto", "SP", slug_buser="ribeirao-preto-sp")
    dest = _city("Campinas", "SP", slug_buser="campinas-sp")
    assert get_booking_url("buser", origin, dest, "02/10/2026") == build_buser_url(origin, dest, "02/10/2026")
    assert get_booking_url("clickbus", origin, dest, "02/10/2026") == build_clickbus_url(origin, dest, "02/10/2026")


def test_get_booking_url_unknown_source_returns_none():
    origin = _city("Ribeirão Preto", "SP")
    dest = _city("São Paulo", "SP")
    assert get_booking_url("xyz", origin, dest, datetime(2026, 10, 2)) is None
    assert get_booking_url("", origin, dest, datetime(2026, 10, 2)) is None
    assert get_booking_url(None, origin, dest, datetime(2026, 10, 2)) is None
