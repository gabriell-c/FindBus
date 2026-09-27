from datetime import datetime

from src.core.models import City
from src.utils.booking_urls import build_buser_url, build_clickbus_url


def _city(name: str, state: str, slug_buser: str | None = None) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        latitude=0.0,
        longitude=0.0,
        slug_buser=slug_buser,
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
