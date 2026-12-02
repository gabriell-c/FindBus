"""
Tests for DeOnibusScraper.
URL real: /passagens-de-onibus/{origem}-todos-para-{destino}-todos
Cards reais: li[itemtype=BusTrip] com data-gtm-travel-*.
"""
import asyncio
import unittest
from datetime import date
from unittest.mock import patch

from src.core.models import City
from src.scrapers.deonibus import (
    DeOnibusScraper,
    build_deonibus_url,
    parse_deonibus_html,
)


SAMPLE_CARD_HTML = """
<ul>
<li tabindex="0" class="jss91" itemscope="" itemtype="https://schema.org/BusTrip"
    data-gtm-travel-type="depart"
    data-gtm-travel-id="cf6aa14fef8d233661198cd981d83462_1"
    data-gtm-travel-category="oneway"
    data-gtm-travel-date="2026-09-30T18:30:00-03:00"
    data-gtm-travel-name="Ribeirão Preto - SP para Curitiba - PR"
    data-gtm-travel-variant="SemiLeito"
    data-gtm-travel-price="343.97"
    data-gtm-travel-position="1"
    data-gtm-travel-brand="Princesa do Paraná">
  <span itemprop="departureTime" class="jss108">18:30</span>
  <span class="jss109"><span>14h 5min</span></span>
  <span class="jss107" itemprop="arrivalTime">08:35<span class="jss95">+1</span></span>
  <span itemprop="price" class="jss138">343,97</span>
  <div itemprop="Provider" content="Princesa do Paraná"></div>
</li>
</ul>
"""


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
        slug_deonibus=None,
        slug_buson=None,
        slug_blablacar=None,
        aliases=[],
    )


class TestDeOnibusScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = DeOnibusScraper()
        self.origin = make_city("Sao Paulo", "SP")
        self.destination = make_city("Curitiba", "PR")
        self.travel_date = date(2026, 9, 30)

    def test_build_search_url_uses_new_format(self):
        """URL agora usa formato /passagens-de-onibus/{origem}-todos-para-{destino}-todos"""
        url = self.scraper._build_search_url(self.origin, self.destination, self.travel_date)
        self.assertIn("deonibus.com/passagens-de-onibus/", url)
        self.assertIn("sao-paulo-sp-todos-para-curitiba-pr-todos", url)
        # Novo formato não usa query param departureDate
        self.assertNotIn("departureDate", url)

    def test_build_url_matches_real_example(self):
        origin = make_city("Ribeirão Preto", "SP")
        dest = make_city("Curitiba", "PR")
        url = build_deonibus_url(origin, dest, date(2026, 9, 30))
        self.assertEqual(
            url,
            "https://deonibus.com/passagens-de-onibus/ribeirao-preto-sp-todos-para-curitiba-pr-todos",
        )

    def test_parse_real_card_html(self):
        trips = parse_deonibus_html(SAMPLE_CARD_HTML, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        trip = trips[0]
        self.assertEqual(trip.price_brl, 343.97)
        self.assertEqual(trip.bus_company, "Princesa do Paraná")
        self.assertEqual(trip.bus_type, "SemiLeito")
        self.assertEqual(trip.departure.hour, 18)
        self.assertEqual(trip.departure.minute, 30)
        self.assertEqual(trip.arrival.hour, 8)
        self.assertEqual(trip.arrival.minute, 35)
        self.assertEqual(trip.arrival.day, 1)
        self.assertEqual(trip.arrival.month, 10)

    def test_parse_empty_html_returns_empty(self):
        trips = parse_deonibus_html("<html><body>nada</body></html>", self.origin, self.destination, self.travel_date)
        self.assertEqual(trips, [])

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

    def test_search_parses_html_into_segments(self):
        with patch.object(self.scraper, "_fetch_html", return_value=SAMPLE_CARD_HTML):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                self.assertEqual(len(trips), 1)
                self.assertEqual(trips[0].source, "deonibus")
                self.assertEqual(trips[0].price_brl, 343.97)
                self.assertEqual(trips[0].bus_company, "Princesa do Paraná")
            finally:
                loop.close()

    def test_booking_url_points_to_deonibus_not_foreign(self):
        """Regressão: o botão 'comprar' de um trecho DeOnibus nunca pode apontar
        para outra operadora (era o bug do 'deonibus' abrindo a ClickBus)."""
        with patch.object(self.scraper, "_fetch_html", return_value=SAMPLE_CARD_HTML):
            loop = asyncio.new_event_loop()
            try:
                trips = loop.run_until_complete(
                    self.scraper._search(self.origin, self.destination, self.travel_date)
                )
                self.assertEqual(len(trips), 1)
                url = trips[0].booking_url
                self.assertIsNotNone(url, "trecho deonibus deve carregar booking_url")
                self.assertIn("deonibus.com", url, f"URL deveria ser do DeOnibus, veio {url}")
                self.assertNotIn("clickbus.com.br", url)
            finally:
                loop.close()


if __name__ == "__main__":
    unittest.main()
