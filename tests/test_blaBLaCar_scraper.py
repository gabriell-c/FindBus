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
        lat=-23.55,
        lon=-46.63,
        slug_clickbus=None,
        slug_buser=None,
        slug_flixbus=None,
        slug_deonibus=None,
        slug_buson=None,
    )


class TestBlaBlaCarHTMLParser(unittest.TestCase):
    """Test parse_blablacar_html with real HTML structure."""

    def test_parse_empty_html(self):
        trips = parse_blablacar_html("<html><body></body></html>")
        self.assertEqual(len(trips), 0)

    def test_parse_real_card(self):
        """Real card structure from BlaBLaCar."""
        html = """
        <article data-testid="e2e-srp-card">
            <span>
                <a href="/trip?source=PRO_PARTNER&id=...">
                    <img class="carrier" alt="Expresso Penha" />
                </a>
            </span>
            <p data-testid="e2e-itinerary-departure-time">01:30</p>
            <p data-testid="e2e-itinerary-arrival-time">09:25</p>
            <span data-testid="e2e-tripcard-price-price-value">R$ 99,52</span>
        </article>
        """
        trips = parse_blablacar_html(html)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0]["departure"], "01:30")
        self.assertEqual(trips[0]["arrival"], "09:25")
        self.assertEqual(trips[0]["price"], 99.52)
        self.assertEqual(trips[0]["company"], "Expresso Penha")

    def test_parse_overnight_times_kept_as_hhmm(self):
        """Overnight trips keep HH:MM format in departure/arrival."""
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


class TestBlaBlaCarScraper(unittest.TestCase):
    """Test BlaBlaCarScraper async interface."""

    def setUp(self):
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Curitiba", "PR")
        self.travel_date = date(2026, 9, 30)
        self.scraper = BlaBlaCarScraper()

    def test_build_search_url_uses_city_names_and_iso_date(self):
        url = build_blablacar_url(self.origin, self.destination, self.travel_date)
        expected = (
            "https://www.blablacar.com.br/search"
            "?fn=S%C3%A3o%20Paulo&tn=Curitiba&db=2026-09-30"
            "&seats=1&search_origin=BUS_HOME&transport_type=BUS"
        )
        self.assertEqual(url, expected)

    def test_build_url_helper_matches_scraper(self):
        """Helper and scraper build the same URL."""
        helper_url = build_blablacar_url(self.origin, self.destination, self.travel_date)
        scraper_url = self.scraper._build_search_url(self.origin, self.destination, self.travel_date)
        self.assertEqual(helper_url, scraper_url)

    def test_fetch_failure_returns_empty(self):
        with patch.object(self.scraper, "_fetch_html", side_effect=RuntimeError("blocked")):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                self.assertEqual(len(trips), 0)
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

        with patch.object(self.scraper, "_fetch_html", return_value=html):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                self.assertEqual(len(trips), 1)
                self.assertEqual(trips[0].arrival.day, 1)
                self.assertEqual(trips[0].arrival.month, 10)
            finally:
                loop.close()

    def test_search_parses_html_into_segments(self):
        html = """
        <article data-testid="e2e-srp-card">
            <img class="carrier" alt="Cometa" />
            <p data-testid="e2e-itinerary-departure-time">06:00</p>
            <p data-testid="e2e-itinerary-arrival-time">14:30</p>
            <span data-testid="e2e-tripcard-price-price-value">R$ 120,00</span>
        </article>
        """

        with patch.object(self.scraper, "_fetch_html", return_value=html):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                self.assertEqual(len(trips), 1)
                self.assertEqual(trips[0].bus_company, "Cometa")
                self.assertEqual(trips[0].price_brl, 120.00)
                self.assertEqual(trips[0].departure.strftime("%H:%M"), "06:00")
                self.assertEqual(trips[0].arrival.strftime("%H:%M"), "14:30")
            finally:
                loop.close()


if __name__ == "__main__":
    unittest.main()
