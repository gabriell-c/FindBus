"""Tests for BusonScraper.

Buson uses API /napi/searches/{id} to return trips.
"""
import asyncio
import unittest
from datetime import date
from unittest.mock import patch

from src.core.models import City
from src.scrapers.buson import BusonScraper, parse_buson_trip


def make_city(name: str, state: str, slug_buson: str | None = None) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        lat=-21.17 if "Ribeirao" in name else -18.91,
        lon=-47.81 if "Ribeirao" in name else -48.28,
        slug_clickbus=None,
        slug_buser=None,
        slug_flixbus=None,
        slug_deonibus=None,
        slug_buson=slug_buson,
    )


class TestBusonTripParser(unittest.TestCase):
    """Test parse_buson_trip with real API structure."""

    def test_parse_returns_valid_trips(self):
        origin = make_city("São Paulo", "SP")
        destination = make_city("Curitiba", "PR")
        travel_date = date(2026, 9, 30)

        trip_data = {
            "prices": [
                {
                    "total": 12499,
                    "segment_xids": ["BUSCO:EXECUTIVO:2026-09-30T22:40:00:2026-10-01T05:10:00"],
                }
            ]
        }

        segment = parse_buson_trip(trip_data, origin, destination, travel_date)
        self.assertIsNotNone(segment)
        self.assertEqual(segment.price_brl, 124.99)
        self.assertEqual(segment.bus_company, "BUSCO")
        self.assertEqual(segment.source, "buson")
        # Overnight: dep 22:40, arr 05:10 (+1 day)
        self.assertEqual(segment.departure.hour, 22)
        self.assertEqual(segment.departure.minute, 40)
        self.assertEqual(segment.arrival.hour, 5)
        self.assertEqual(segment.arrival.minute, 10)
        self.assertEqual(segment.arrival.day, 1)
        self.assertEqual(segment.arrival.month, 10)

    def test_parse_dismisses_empty_cards(self):
        origin = make_city("São Paulo", "SP")
        destination = make_city("Curitiba", "PR")
        travel_date = date(2026, 9, 30)

        # No prices
        trip_data = {}
        segment = parse_buson_trip(trip_data, origin, destination, travel_date)
        self.assertIsNone(segment)

        # Empty prices
        trip_data = {"prices": []}
        segment = parse_buson_trip(trip_data, origin, destination, travel_date)
        self.assertIsNone(segment)

        # Invalid segment_xid format
        trip_data = {
            "prices": [
                {"total": 1000, "segment_xids": ["invalid"]}
            ]
        }
        segment = parse_buson_trip(trip_data, origin, destination, travel_date)
        self.assertIsNone(segment)

    def test_parse_real_card_without_spaces_between_tokens(self):
        """Real Buson API response may have no spaces in segment_xid."""
        origin = make_city("São Paulo", "SP")
        destination = make_city("Curitiba", "PR")
        travel_date = date(2026, 9, 30)

        # segment_xid format: COMPANY:TYPE:DEP_TIME:ARR_TIME
        trip_data = {
            "prices": [
                {
                    "total": 8990,
                    "segment_xids": ["ExpressoPenha:Convencional:2026-09-30T08:00:00:2026-09-30T14:30:00"],
                }
            ]
        }

        segment = parse_buson_trip(trip_data, origin, destination, travel_date)
        self.assertIsNotNone(segment)
        self.assertEqual(segment.price_brl, 89.90)
        self.assertEqual(segment.bus_company, "ExpressoPenha")
        self.assertEqual(segment.bus_type, "Convencional")
        self.assertEqual(segment.departure.strftime("%H:%M"), "08:00")
        self.assertEqual(segment.arrival.strftime("%H:%M"), "14:30")


class TestBusonScraper(unittest.TestCase):
    """Test BusonScraper async interface."""

    def setUp(self):
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Curitiba", "PR")
        self.travel_date = date(2026, 9, 30)
        self.scraper = BusonScraper()

    @patch("src.scrapers.buson.BusonScraper._search_sync")
    def test_search_resolves_uuids(self, mock_sync):
        """_search should call _search_sync with correct args."""
        mock_sync.return_value = []
        loop = asyncio.new_event_loop()
        try:
            trips = loop.run_until_complete(
                self.scraper._search(self.origin, self.destination, self.travel_date)
            )
            self.assertEqual(len(trips), 0)
            mock_sync.assert_called_once_with(self.origin, self.destination, self.travel_date)
        finally:
            loop.close()

    @patch("src.scrapers.buson.BusonScraper._search_sync")
    def test_fetch_failure_returns_empty(self, mock_sync):
        mock_sync.return_value = []
        loop = asyncio.new_event_loop()
        try:
            trips = loop.run_until_complete(
                self.scraper._search(self.origin, self.destination, self.travel_date)
            )
            self.assertEqual(len(trips), 0)
        finally:
            loop.close()

    def test_build_search_url_returns_base(self):
        """_build_search_url returns the base Buson URL."""
        url = self.scraper._build_search_url(self.origin, self.destination, self.travel_date)
        self.assertEqual(url, "https://www.buson.com.br")

    @patch("src.scrapers.buson.BusonScraper._search_sync")
    def test_empty_uuid_results_in_empty(self, mock_sync):
        """When API returns no trips, scraper returns empty list."""
        mock_sync.return_value = []
        loop = asyncio.new_event_loop()
        try:
            trips = loop.run_until_complete(
                self.scraper._search(self.origin, self.destination, self.travel_date)
            )
            self.assertEqual(len(trips), 0)
        finally:
            loop.close()


if __name__ == "__main__":
    unittest.main()
