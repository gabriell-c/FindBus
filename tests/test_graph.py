import math
import unittest
from datetime import datetime
from src.config import settings
from src.core.models import City, TripSegment
from src.core.distance import filter_viable_hubs
from src.core.graph import build_combined_routes, calculate_savings, is_connection_viable, meets_savings_threshold, route_deviation_factor


def make_city(name, state, lat=0.0, lon=0.0):
    return City(ibge_id="0", name=name, state=state, lat=lat, lon=lon)

class TestGraph(unittest.TestCase):
    def setUp(self):
        self.origin = make_city("Ribeirão Preto", "SP")
        self.hub = make_city("São Paulo", "SP")
        self.destination = make_city("Curitiba", "PR")
        # leg1 O->H
        self.leg1 = TripSegment(
            origin_city=self.origin,
            destination_city=self.hub,
            departure=datetime(2026, 9, 20, 8, 0),
            arrival=datetime(2026, 9, 20, 10, 30),
            price_brl=150.0,
            bus_company="ClickBus",
            source="clickbus",
        )
        # leg2 H->D with viable connection (45 min waiting)
        self.leg2 = TripSegment(
            origin_city=self.hub,
            destination_city=self.destination,
            departure=datetime(2026, 9, 20, 11, 15),
            arrival=datetime(2026, 9, 20, 14, 0),
            price_brl=150.0,
            bus_company="Buser",
            source="buser",
        )
        # leg2_bad with too short waiting (10 min)
        self.leg2_bad = TripSegment(
            origin_city=self.hub,
            destination_city=self.destination,
            departure=datetime(2026, 9, 20, 10, 40),
            arrival=datetime(2026, 9, 20, 13, 30),
            price_brl=140.0,
            bus_company="Buser",
            source="buser",
        )
        # Direct price (cheapest) used as threshold
        self.direct_price = 380.0

    def test_is_connection_viable(self):
        # Good connection (45 min)
        self.assertTrue(is_connection_viable(self.leg1.arrival, self.leg2.departure))
        # Too short (10 min)
        self.assertFalse(is_connection_viable(self.leg1.arrival, self.leg2_bad.departure))

    def test_calculate_savings(self):
        savings_brl, savings_pct = calculate_savings(self.direct_price, 300.0)
        self.assertAlmostEqual(savings_brl, 80.0)
        self.assertAlmostEqual(savings_pct, 21.05, places=2)

    def test_meets_savings_threshold(self):
        # 300 vs direct 380 => 80brl, 21% -> passes (both thresholds)
        self.assertTrue(meets_savings_threshold(self.direct_price, 300.0))
        # 350 vs direct 380 => 30brl, 7.89% -> fails percentual, passes absolute -> passes
        self.assertTrue(meets_savings_threshold(self.direct_price, 350.0))
        # 371 vs direct 380 => 9brl, 2.37% -> fails both (9 < 10 and 2.37% < 5%)
        self.assertFalse(meets_savings_threshold(self.direct_price, 371.0))

    def test_build_combined_routes(self):
        combined = build_combined_routes(
            first_legs=[self.leg1],
            second_legs=[self.leg2, self.leg2_bad],
            hub_city=self.hub,
            direct_cheapest_price=self.direct_price,
        )
        # Only the viable leg2 should be kept
        self.assertEqual(len(combined), 1)
        route = combined[0]
        self.assertEqual(route.total_price, self.leg1.price_brl + self.leg2.price_brl)
        self.assertTrue(route.connection is not None)
        # Verify waiting minutes ~45
        self.assertAlmostEqual(route.connection.waiting_minutes, 45, delta=1)

    def _leg(self, origin, destination, dep, arr, price=150.0):
        return TripSegment(
            origin_city=origin,
            destination_city=destination,
            departure=dep,
            arrival=arr,
            price_brl=price,
            bus_company="ClickBus",
            source="clickbus",
        )

    def test_build_combined_routes_skips_malformed_legs(self):
        """Perna malformada (não fecha no hub) não produz RouteOption (P28)."""
        hub = City(ibge_id="3552906", name="São Paulo", state="SP", lat=-23.55, lon=-46.63)
        other = City(ibge_id="4106902", name="Curitiba", state="PR", lat=-25.43, lon=-49.27)
        end_city = City(ibge_id="3519101", name="Franca", state="SP", lat=-20.94, lon=-47.31)
        origin = City(ibge_id="3548507", name="Ribeirão Preto", state="SP", lat=-21.18, lon=-47.81)

        bad_leg1 = self._leg(origin, other, datetime(2026, 9, 20, 8, 0), datetime(2026, 9, 20, 10, 30))
        good_leg2 = self._leg(hub, end_city, datetime(2026, 9, 20, 11, 15), datetime(2026, 9, 20, 14, 0), price=120.0)
        bad_leg2 = self._leg(other, end_city, datetime(2026, 9, 20, 11, 15), datetime(2026, 9, 20, 14, 0), price=120.0)

        # O->H malformada (termina em outra cidade) + perna boa -> nada
        self.assertEqual(build_combined_routes([bad_leg1], [good_leg2], hub, self.direct_price), [])
        # O->H boa + H->D malformada (parte de outra cidade) -> nada
        good_leg1 = self._leg(origin, hub, datetime(2026, 9, 20, 8, 0), datetime(2026, 9, 20, 10, 30))
        self.assertEqual(build_combined_routes([good_leg1], [bad_leg2], hub, self.direct_price), [])
        # As duas malformadas -> nada
        self.assertEqual(build_combined_routes([bad_leg1], [bad_leg2], hub, self.direct_price), [])
        # Controle: perna coerente com o hub continua gerando rota
        routes = build_combined_routes([good_leg1], [good_leg2], hub, self.direct_price)
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0].connection.hub_city.ibge_id, "3552906")

    def test_route_deviation_factor_straight_line(self):
        """Hub sobre o eixo O-D: fator ≈ 1.0 (rota retilínea)."""
        o = City(ibge_id="1", name="O", state="SP", lat=-20.0, lon=-40.0)
        d = City(ibge_id="2", name="D", state="SP", lat=-20.0, lon=-30.0)
        h = City(ibge_id="3", name="H", state="SP", lat=-20.0, lon=-35.0)
        self.assertAlmostEqual(route_deviation_factor(o, h, d), 1.0, places=2)

    def test_route_deviation_factor_extreme(self):
        """Hub muito fora do eixo: fator ultrapassa o limite configurado."""
        o = City(ibge_id="1", name="O", state="SP", lat=-20.0, lon=-40.0)
        d = City(ibge_id="2", name="D", state="SP", lat=-20.0, lon=-30.0)
        h = City(ibge_id="3", name="X", state="SP", lat=-40.0, lon=-35.0)
        self.assertGreater(
            route_deviation_factor(o, h, d),
            settings.rules.max_route_deviation_factor,
        )

    def test_route_deviation_factor_zero_division_guard(self):
        """Origem == destino (dist = 0): inf, sem divisão por zero."""
        o = City(ibge_id="1", name="O", state="SP", lat=-20.0, lon=-40.0)
        h = City(ibge_id="3", name="H", state="SP", lat=-20.0, lon=-35.0)
        self.assertTrue(math.isinf(route_deviation_factor(o, h, o)))

    def test_filter_discards_hubs_by_deviation(self):
        """Integração: hub com desvio acima do fator é descartado pelo filtro."""
        o = City(ibge_id="1", name="O", state="SP", lat=-20.0, lon=-40.0, population=100_000)
        d = City(ibge_id="2", name="D", state="SP", lat=-20.0, lon=-36.0, population=100_000)
        on_axis = City(ibge_id="3", name="H1", state="SP", lat=-20.0, lon=-38.0, population=100_000)
        off_axis = City(ibge_id="4", name="H2", state="SP", lat=-35.0, lon=-38.0, population=100_000)
        hubs = filter_viable_hubs(o, d, [o, d, on_axis, off_axis])
        self.assertEqual([c.ibge_id for c in hubs], ["3"])


if __name__ == "__main__":
    unittest.main()
