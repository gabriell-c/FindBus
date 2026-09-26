"""Tests for ClickBusScraper.

Uses module-level parse_clickbus_api() and build_clickbus_url().
Fetches real data via Camoufox with mocked _fetch_api_data.
"""
import asyncio
import unittest
from datetime import date
from unittest.mock import patch

from src.core.models import City
from src.scrapers.clickbus import (
    ClickBusScraper,
    build_clickbus_url,
    parse_clickbus_api,
)


def make_city(name: str, state: str, slug: str = None) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        lat=0.0,
        lon=0.0,
        slug_clickbus=slug,
        slug_buser=None,
        slug_flixbus=None,
        aliases=[],
    )


SAMPLE_API_RESPONSE = {
    "trips": [
        {
            "type": "direct",
            "price": 168.15,
            "isReservable": True,
            "parts": [
                {
                    "price": 168.15,
                    "departure": {"time": "17:00:00", "date": "2026-09-26"},
                    "arrival": {"time": "22:00:00", "date": "2026-09-26"},
                    "travelCompany": {"name": "Cometa"},
                    "serviceClass": {"name": "Convencional"},
                },
                {
                    "price": 258.54,
                    "departure": {"time": "17:00:00", "date": "2026-09-26"},
                    "arrival": {"time": "22:00:00", "date": "2026-09-26"},
                    "travelCompany": {"name": "Cometa"},
                    "serviceClass": {"name": "Cama"},
                },
            ],
        },
        {
            "type": "direct",
            "price": 159.49,
            "isReservable": True,
            "parts": [
                {
                    "price": 159.49,
                    "departure": {"time": "18:00:00", "date": "2026-09-26"},
                    "arrival": {"time": "23:00:00", "date": "2026-09-26"},
                    "travelCompany": {"name": "Rapido Ribeirao"},
                    "serviceClass": {"name": "Convencional"},
                },
            ],
        },
        # No_price part (should be skipped)
        {
            "type": "direct",
            "price": None,
            "isReservable": False,
            "parts": [
                {
                    "price": None,
                    "departure": {"time": "06:00:00", "date": "2026-09-26"},
                    "arrival": {"time": "11:00:00", "date": "2026-09-26"},
                    "travelCompany": {"name": "Empresa Sem preco"},
                    "serviceClass": {"name": "Convencional"},
                },
            ],
        },
        # Overnight trip
        {
            "type": "direct",
            "price": 199.90,
            "isReservable": True,
            "parts": [
                {
                    "price": 199.90,
                    "departure": {"time": "23:00:00", "date": "2026-09-26"},
                    "arrival": {"time": "06:00:00", "date": "2026-09-27"},
                    "travelCompany": {"name": "Nocturno Express"},
                    "serviceClass": {"name": "Leito"},
                },
            ],
        },
    ],
}


class TestClickBusAPIParser(unittest.TestCase):
    def test_parse_real_api_response(self):
        results = parse_clickbus_api(SAMPLE_API_RESPONSE)
        self.assertEqual(len(results), 4)

        # Cometa Convencional
        self.assertEqual(results[0]["company"], "Cometa")
        self.assertEqual(results[0]["bus_type"], "Convencional")
        self.assertEqual(results[0]["departure"], "17:00")
        self.assertEqual(results[0]["arrival"], "22:00")
        self.assertEqual(results[0]["price"], 168.15)

        # Cometa Cama (mesmo horario, diferente class)
        self.assertEqual(results[1]["company"], "Cometa")
        self.assertEqual(results[1]["bus_type"], "Cama")
        self.assertEqual(results[1]["price"], 258.54)

        # Rapido Ribeirao
        self.assertEqual(results[2]["company"], "Rapido Ribeirao")
        self.assertEqual(results[2]["price"], 159.49)

        # Nocturno Express (overnight)
        self.assertEqual(results[3]["company"], "Nocturno Express")
        self.assertEqual(results[3]["bus_type"], "Leito")
        self.assertEqual(results[3]["departure"], "23:00")
        self.assertEqual(results[3]["arrival"], "06:00")

    def test_parse_empty_trips(self):
        self.assertEqual(parse_clickbus_api({"trips": []}), [])

    def test_parse_no_trips_key(self):
        self.assertEqual(parse_clickbus_api({}), [])

    def test_parse_null_price_skipped(self):
        """Trips with no price should not appear in results."""
        results = parse_clickbus_api(SAMPLE_API_RESPONSE)
        companies = [r["company"] for r in results]
        self.assertNotIn("Empresa Sem preco", companies)

    def test_parse_overnight_trip(self):
        results = parse_clickbus_api(SAMPLE_API_RESPONSE)
        nocturno = [r for r in results if r["company"] == "Nocturno Express"]
        self.assertEqual(len(nocturno), 1)
        self.assertEqual(nocturno[0]["departure"], "23:00")
        self.assertEqual(nocturno[0]["arrival"], "06:00")

    def test_parse_deduplicates_same_trip(self):
        """Two parts with same company/time/price/type should be deduplicated."""
        data = {
            "trips": [
                {
                    "type": "direct",
                    "price": 100.0,
                    "parts": [
                        {
                            "price": 100.0,
                            "departure": {"time": "10:00:00", "date": "2026-01-01"},
                            "arrival": {"time": "14:00:00", "date": "2026-01-01"},
                            "travelCompany": {"name": "Teste"},
                            "serviceClass": {"name": "Convencional"},
                        },
                        {
                            "price": 100.0,
                            "departure": {"time": "10:00:00", "date": "2026-01-01"},
                            "arrival": {"time": "14:00:00", "date": "2026-01-01"},
                            "travelCompany": {"name": "Teste"},
                            "serviceClass": {"name": "Convencional"},
                        },
                    ],
                }
            ]
        }
        results = parse_clickbus_api(data)
        self.assertEqual(len(results), 1)

    def test_parse_missing_company_defaults_to_clickbus(self):
        data = {
            "trips": [
                {
                    "type": "direct",
                    "price": 50.0,
                    "parts": [
                        {
                            "price": 50.0,
                            "departure": {"time": "08:00:00", "date": "2026-01-01"},
                            "arrival": {"time": "12:00:00", "date": "2026-01-01"},
                            "travelCompany": None,
                            "serviceClass": None,
                        },
                    ],
                }
            ]
        }
        results = parse_clickbus_api(data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["company"], "ClickBus")

    def test_parse_missing_class(self):
        data = {
            "trips": [
                {
                    "type": "direct",
                    "price": 75.0,
                    "parts": [
                        {
                            "price": 75.0,
                            "departure": {"time": "09:00:00", "date": "2026-01-01"},
                            "arrival": {"time": "13:00:00", "date": "2026-01-01"},
                            "travelCompany": {"name": "Teste"},
                            "serviceClass": None,
                        },
                    ],
                }
            ]
        }
        results = parse_clickbus_api(data)
        self.assertEqual(len(results), 1)
        self.assertIsNone(results[0]["bus_type"])


class TestBuildClickBusUrl(unittest.TestCase):
    def test_build_url_with_slugs(self):
        origin = make_city("São Paulo", "SP", "sao-paulo-sp-todos")
        dest = make_city("Ribeirao Preto", "SP", "ribeirao-preto-sp")
        url = build_clickbus_url(origin, dest, date(2026, 9, 26))
        self.assertEqual(
            url,
            "https://www.clickbus.com.br/onibus/sao-paulo-sp-todos/ribeirao-preto-sp?departureDate=2026-09-26",
        )

    def test_build_url_without_slug_returns_none(self):
        origin = make_city("Cidade X", "UF", None)
        dest = make_city("Cidade Y", "UF", "cidade-y")
        self.assertIsNone(build_clickbus_url(origin, dest, date(2026, 9, 26)))

    def test_build_url_no_slug_on_destination_returns_none(self):
        origin = make_city("Cidade X", "UF", "cidade-x")
        dest = make_city("Cidade Y", "UF", None)
        self.assertIsNone(build_clickbus_url(origin, dest, date(2026, 9, 26)))


class TestClickBusScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = ClickBusScraper()
        self.origin = make_city("São Paulo", "SP", "sao-paulo-sp-todos")
        self.destination = make_city("Ribeirao Preto", "SP", "ribeirao-preto-sp")
        self.travel_date = date(2026, 9, 26)

    def test_build_search_url_with_slugs(self):
        url = self.scraper._build_search_url(self.origin, self.destination, self.travel_date)
        self.assertIn("sao-paulo-sp-todos", url)
        self.assertIn("ribeirao-preto-sp", url)
        self.assertIn("2026-09-26", url)

    def test_build_search_url_raises_without_slug(self):
        origin = make_city("Sem Slug", "UF", None)
        with self.assertRaises(ValueError):
            self.scraper._build_search_url(origin, self.destination, self.travel_date)

    def test_fetch_failure_returns_empty(self):
        async def fail(_url):
            raise RuntimeError("network error")

        with patch.object(self.scraper, "_fetch_api_data", fail):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                self.assertEqual(len(trips), 0)
            finally:
                loop.close()

    def test_no_api_response_returns_empty(self):
        with patch.object(self.scraper, "_fetch_api_data", return_value=None):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                self.assertEqual(len(trips), 0)
            finally:
                loop.close()

    def test_search_parses_api_into_segments(self):
        with patch.object(
            self.scraper, "_fetch_api_data", return_value=SAMPLE_API_RESPONSE
        ):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                self.assertEqual(len(trips), 4)
                # First trip: Cometa Convencional
                self.assertEqual(trips[0].bus_company, "Cometa")
                self.assertEqual(trips[0].bus_type, "Convencional")
                self.assertEqual(trips[0].price_brl, 168.15)
                self.assertEqual(trips[0].departure.hour, 17)
                self.assertEqual(trips[0].arrival.hour, 22)
                self.assertEqual(trips[0].source, "clickbus")

                # Second trip: Cometa Cama
                self.assertEqual(trips[1].bus_type, "Cama")
                self.assertEqual(trips[1].price_brl, 258.54)

                # Third trip: Rapido Ribeirao
                self.assertEqual(trips[2].bus_company, "Rapido Ribeirao")
                self.assertEqual(trips[2].price_brl, 159.49)

                # Fourth trip: Nocturno Express (overnight)
                self.assertEqual(trips[3].bus_company, "Nocturno Express")
                self.assertEqual(trips[3].bus_type, "Leito")
                self.assertEqual(trips[3].price_brl, 199.90)
            finally:
                loop.close()

    def test_overnight_arrival_rolls_to_next_day(self):
        with patch.object(
            self.scraper, "_fetch_api_data", return_value=SAMPLE_API_RESPONSE
        ):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                nocturno = [t for t in trips if t.bus_company == "Nocturno Express"]
                self.assertEqual(len(nocturno), 1)
                self.assertEqual(nocturno[0].arrival.day, 27)
                self.assertEqual(nocturno[0].arrival.hour, 6)
            finally:
                loop.close()


if __name__ == "__main__":
    unittest.main()
