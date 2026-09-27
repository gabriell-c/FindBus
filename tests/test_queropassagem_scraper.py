"""
Tests for QueropassagemScraper.
QueroPassagem uses simple HTTP POST (no browser automation), synchronous.
"""
import asyncio
import unittest
from unittest.mock import patch
from datetime import date, datetime
from src.core.models import City
from src.scrapers.queropassagem import QueroPassagemScraper


def make_city(name: str, state: str) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        lat=0.0,
        lon=0.0,
        slug_clickbus=None,
        slug_buser=None,
        slug_flixbus=None,
        aliases=[],
    )


def _run_async(coro):
    """Helper para rodar coroutine em testes síncronos."""
    return asyncio.run(coro)


class TestQueroPassagemScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = QueroPassagemScraper()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date.today()

    def test_format_city_name(self):
        """Test city name formatting."""
        result = self.scraper._format_city_name("São Paulo")
        self.assertIsInstance(result, str)
        self.assertTrue(len(result) > 0)

    @patch('urllib.request.urlopen')
    def test_http_error_returns_empty(self, mock_urlopen):
        """Test that HTTP errors return empty trips."""
        from urllib.error import HTTPError
        mock_urlopen.side_effect = HTTPError(None, 404, "Not Found", None, None)

        travel_dt = datetime.combine(self.travel_date, datetime.min.time())
        trips = _run_async(self.scraper._search(self.origin, self.destination, travel_dt))
        self.assertEqual(len(trips), 0)

    @patch('urllib.request.urlopen')
    def test_connection_error_returns_empty(self, mock_urlopen):
        """Test that connection errors return empty trips."""
        mock_urlopen.side_effect = Exception("Connection refused")

        travel_dt = datetime.combine(self.travel_date, datetime.min.time())
        trips = _run_async(self.scraper._search(self.origin, self.destination, travel_dt))
        self.assertEqual(len(trips), 0)


if __name__ == "__main__":
    unittest.main()
