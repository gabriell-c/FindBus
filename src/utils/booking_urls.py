"""
Utility para gerar URLs de busca dos sites de ônibus.
"""
from datetime import datetime
from typing import Optional
from src.core.models import City


def build_clickbus_url(origin: City, destination: City, travel_date: datetime) -> str:
    """Gerar URL de busca do ClickBus."""
    orig_slug = origin.slug_clickbus or origin.name.lower().replace(' ', '-').replace("'", "")
    dest_slug = destination.slug_clickbus or destination.name.lower().replace(' ', '-').replace("'", "")
    date_str = travel_date.strftime("%d/%m/%Y")

    # Tentar padrão com autocarro
    url = f"https://www.clickbus.com.br/autocarro/{orig_slug}-para-{dest_slug}?data={date_str}"
    return url


def build_buser_url(origin: City, destination: City, travel_date: datetime) -> str:
    """Gerar URL de busca do Buser."""
    orig_slug = origin.slug_buser or origin.name.lower().replace(' ', '-')
    dest_slug = destination.slug_buser or destination.name.lower().replace(' ', '-')
    date_str = travel_date.strftime("%d/%m/%Y")

    # Padrão: /busca?from=X&to=Y&date=DD/MM/YYYY
    url = f"https://www.buser.com.br/busca?from={orig_slug}&to={dest_slug}&date={date_str}"
    return url


def build_flixbus_url(origin: City, destination: City, travel_date: datetime) -> str:
    """Gerar URL de busca do FlixBus Brasil."""
    # FlixBus Brasil usa o mesmo domínio que o site principal
    date_str = travel_date.strftime("%d/%m/%Y")

    # Padrão testado: /busca?from={origem}&to={destino}&date={data}
    url = f"https://www.flixbus.com.br/busca?from={origin.name.lower().replace(' ', '-')}&to={destination.name.lower().replace(' ', '-')}&date={date_str}"
    return url


def get_booking_url(source: str, origin: City, destination: City, travel_date: datetime) -> str:
    """
    Gerar URL de busca baseado na fonte do scraper.
    Retorna URL genérica se a fonte não for reconhecida.
    """
    source_lower = source.lower()

    if 'buser' in source_lower:
        return build_buser_url(origin, destination, travel_date)
    elif 'clickbus' in source_lower:
        return build_clickbus_url(origin, destination, travel_date)
    elif 'flixbus' in source_lower:
        return build_flixbus_url(origin, destination, travel_date)
    else:
        # Fallback para a página inicial
        return f"https://www.{source_lower}.com.br"
