"""Tests for BlaBlaCarScraper.

URL real:
  /search?fn={origem}&tn={destino}&db=YYYY-MM-DD&seats=1&search_origin=BUS_HOME&transport_type=BUS
Cards reais: article[data-testid=e2e-srp-card]
"""
import asyncio
import unittest
from datetime import date
from unittest.mock import patch
from urllib.parse import unquote

from src.core.models import City
from src.scrapers.blablacar import (
    BlaBlaCarScraper,
    build_blablacar_url,
    parse_blablacar_html,
)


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


SAMPLE_CARD_HTML = """
<article data-testid="e2e-srp-card">
  <a href="/trip?source=PRO_PARTNER&amp;id=abc&amp;search_origin=BUS_HOME">
    <p data-testid="e2e-itinerary-departure-time">01:35</p>
    <p data-testid="e2e-itinerary-duration-time">4h35</p>
    <p data-testid="e2e-itinerary-arrival-time">06:10</p>
  </a>
  <p data-testid="e2e-tripcard-price-class">Executivo</p>
  <span data-testid="e2e-tripcard-price-price-value">R$&nbsp;60,64</span>
  <img data-testid="e2e-carrier-data" alt="Eucatur" src="https://example.com/logo.jpeg">
</article>
<article data-testid="e2e-srp-card">
  <p>card sem horario</p>
</article>
"""


class TestBlaBlaCarHTMLParser(unittest.TestCase):
    def test_parse_real_card(self):
        trips = parse_blablacar_html(SAMPLE_CARD_HTML)
        self.assertEqual(len(trips), 1)
        trip = trips[0]
        self.assertEqual(trip["departure"], "01:35")
        self.assertEqual(trip["arrival"], "06:10")
        self.assertEqual(trip["price"], 60.64)
        self.assertEqual(trip["company"], "Eucatur")
        self.assertEqual(trip["bus_type"], "Executivo")
        self.assertIn("/trip?", trip["booking_url"])

    def test_parse_empty_html(self):
        self.assertEqual(parse_blablacar_html("<html><body>nada</body></html>"), [])

    def test_parse_overnight_times_kept_as_hhmm(self):
        html = """
        <article data-testid="e2e-srp-card">
          <p data-testid="e2e-itinerary-departure-time">22:10</p>
          <p data-testid="e2e-itinerary-arrival-time">01:40</p>
          <span data-testid="e2e-tripcard-price-price-value">R$ 90,00</span>
        </article>
        """
        trips = parse_blablacar_html(html)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0]["departure"], "22:10")
        self.assertEqual(trips[0]["arrival"], "01:40")
        self.assertEqual(trips[0]["company"], "BlaBlaCar")


class TestBlaBlaCarScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = BlaBlaCarScraper()
        self.origin = make_city("Ribeirão Preto", "SP")
        self.destination = make_city("Uberlândia", "MG")
        self.travel_date = date(2026, 9, 30)

    def test_build_search_url_uses_city_names_and_iso_date(self):
        url = self.scraper._build_search_url(
            self.origin, self.destination, self.travel_date
        )
        decoded = unquote(url)
        self.assertIn("blablacar.com.br/search?", url)
        self.assertIn("fn=Ribeirão Preto", decoded)
        self.assertIn("tn=Uberlândia", decoded)
        self.assertIn("db=2026-09-30", url)
        self.assertIn("search_origin=BUS_HOME", url)
        self.assertIn("transport_type=BUS", url)
        self.assertNotIn("ribeirao-preto", url)

    def test_build_url_helper_matches_scraper(self):
        self.assertEqual(
            build_blablacar_url(self.origin, self.destination, self.travel_date),
            self.scraper._build_search_url(self.origin, self.destination, self.travel_date),
        )

    def test_fetch_failure_returns_empty(self):
        async def fail(_url):
            raise RuntimeError("blocked")

        with patch.object(self.scraper, "_fetch_html", fail):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                self.assertEqual(len(trips), 0)
            finally:
                loop.close()

    def test_search_parses_html_into_segments(self):
        async def fake_html(_url):
            return SAMPLE_CARD_HTML

        with patch.object(self.scraper, "_fetch_html", fake_html):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                self.assertEqual(len(trips), 1)
                self.assertEqual(trips[0].source, "blablacar")
                self.assertEqual(trips[0].price_brl, 60.64)
                self.assertEqual(trips[0].bus_company, "Eucatur")
                self.assertEqual(trips[0].bus_type, "Executivo")
                self.assertEqual(trips[0].departure.hour, 1)
                self.assertEqual(trips[0].arrival.hour, 6)
            finally:
                loop.close()

    def test_overnight_arrival_rolls_to_next_day(self):
        html = """
        <article data-testid="e2e-srp-card">
          <p data-testid="e2e-itinerary-departure-time">22:10</p>
          <p data-testid="e2e-itinerary-arrival-time">01:40</p>
          <span data-testid="e2e-tripcard-price-price-value">R$ 90,00</span>
        </article>
        """

        async def fake_html(_url):
            return html

        with patch.object(self.scraper, "_fetch_html", fake_html):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                self.assertEqual(trips[0].arrival.day, 1)
                self.assertEqual(trips[0].arrival.month, 10)
            finally:
                loop.close()


if __name__ == "__main__":
    unittest.main()
