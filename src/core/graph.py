import logging
from datetime import datetime
from src.config import settings
from src.core.models import City, TripSegment, ConnectionInfo, RouteOption
# Facade de métricas de rota: route_deviation_factor mora em distance.py
# (geometria pura, vizinha do haversine) — re-exportado aqui para evitar
# import circular, já que o filtro de hubs em distance.py consome a função.
from src.core.distance import route_deviation_factor

log = logging.getLogger(__name__)

__all__ = [
    "calculate_savings",
    "is_connection_viable",
    "meets_savings_threshold",
    "build_combined_routes",
    "route_deviation_factor",
]


def calculate_savings(direct_price: float, combined_price: float) -> tuple[float, float]:
    """Calcula economia absoluta (R$) e percentual entre rota direta e combinada.

    Retorna (savings_brl, savings_pct).
    savings_brl = max(direct_price - combined_price, 0) — baldeação mais cara
    que a direta não gera "economia" (clamp em 0, nunca negativo).
    savings_pct = (savings_brl / direct_price) * 100
    """
    if direct_price <= 0:
        return 0.0, 0.0
    savings_brl = max(direct_price - combined_price, 0.0)
    savings_pct = (savings_brl / direct_price) * 100
    return round(savings_brl, 2), round(savings_pct, 2)


def is_connection_viable(arrival_first: datetime, departure_second: datetime) -> bool:
    """Verifica se a janela de conexão entre dois trechos é viável.

    Regra: min_connection_minutes <= delta <= max_connection_minutes
    Valores lidos de settings.rules.
    """
    delta_minutes = (departure_second - arrival_first).total_seconds() / 60
    return settings.rules.min_connection_minutes <= delta_minutes <= settings.rules.max_connection_minutes


def meets_savings_threshold(direct_price: float, combined_price: float) -> bool:
    """Verifica se a economia da combinação atinge o limiar mínimo configurado.

    Regra: savings_pct >= min_savings_percentage OU savings_brl >= min_savings_brl
    """
    savings_brl, savings_pct = calculate_savings(direct_price, combined_price)
    if savings_brl <= 0:
        return False
    return (savings_pct >= settings.rules.min_savings_percentage or
            savings_brl >= settings.rules.min_savings_brl)


def _is_hub_city(city: City, hub_city: City) -> bool:
    """Se a cidade é o hub: por ibge_id quando os dois lados têm; senão, nome + UF."""
    if city is hub_city:
        return True
    if city.ibge_id and hub_city.ibge_id:
        return city.ibge_id == hub_city.ibge_id
    return (city.name, city.state) == (hub_city.name, hub_city.state)


def build_combined_routes(
    first_legs: list[TripSegment],
    second_legs: list[TripSegment],
    hub_city: City,
    direct_cheapest_price: float
) -> list[RouteOption]:
    """Cruza todas as combinações de primeira perna (O->H) com segunda perna (H->D).

    Para cada par (leg1, leg2):
    0. Coerência com o hub: leg1 tem que terminar em `hub_city` e leg2 tem que
       partir dele (ibge_id, ou nome + UF quando faltante). Par incoerente é
       pulado com log.debug — quem chama pode passar pernas puras O→H/H→D
       malformadas sem estourar a função.
    1. Verifica se a janela de conexão é viável
       (``min_connection_minutes`` <= delta <= ``max_connection_minutes``).
    2. Calcula o preço total combinado.
    3. Se há rota direta (``direct_cheapest_price > 0``), a economia atinge o
       limiar mínimo (``min_savings_percentage`` OU ``min_savings_brl``) —
       ambos em ``settings.rules``. Sem rota direta, qualquer baldeação entra.
    4. Cria o RouteOption com ConnectionInfo.

    Retorna lista de RouteOption ordenada por preço total ascendente.
    """
    combined_routes: list[RouteOption] = []

    for leg1 in first_legs:
        if not _is_hub_city(leg1.destination_city, hub_city):
            log.debug(
                "Perna O->H fora do hub descartada: termina em %s, hub esperado %s",
                leg1.destination_city.name, hub_city.name,
            )
            continue
        for leg2 in second_legs:
            if not _is_hub_city(leg2.origin_city, hub_city):
                log.debug(
                    "Perna H->D fora do hub descartada: parte de %s, hub esperado %s",
                    leg2.origin_city.name, hub_city.name,
                )
                continue

            if not is_connection_viable(leg1.arrival, leg2.departure):
                continue

            combined_price = leg1.price_brl + leg2.price_brl

            if direct_cheapest_price > 0 and not meets_savings_threshold(direct_cheapest_price, combined_price):
                continue

            connection = ConnectionInfo(
                hub_city=hub_city,
                arrival_first_leg=leg1.arrival,
                departure_second_leg=leg2.departure,
            )

            route = RouteOption(
                legs=[leg1, leg2],
                connection=connection,
                direct_reference_price=direct_cheapest_price,
            )

            combined_routes.append(route)

    combined_routes.sort(key=lambda r: r.total_price)
    return combined_routes
