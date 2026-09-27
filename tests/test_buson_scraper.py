"""Tests for BusonScraper.

URL real: /pt/bus-schedules-results/{uuid_origem}/{uuid_destino}?outbound_date=YYYY-MM-DD
Cards reais: [data-cy-type=departure-card] com data-cy-name, horário e preço.
"""
import asyncio
import unittest
from datetime import date
from unittest.mock import patch

from src.core.models import City
from src.scrapers.buson import BusonScraper, build_buson_url, parse_buson_html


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
        slug_buson=slug_buson,
        aliases=[],
    )


SAMPLE_CARD_HTML = """
<ul>
<li data-cy-type="departure-card" data-cy-name="Satelite Norte" class="t-1xi2c4n-wrapper">
  <div data-cy="departure-card-locations">
    Horario de saida 00:45 Origem Terminal Rodoviario de Ribeirao Preto
    Duracao 4h 40m Horario de chegada 05:25 Destino Rodoviaria de Uberlandia
  </div>
  <button data-cy="select-departure">R$139</button>
</li>
<li data-cy-type="departure-card" data-cy-name="UTIL">
  <div data-cy="departure-card-locations"></div>
  <button data-cy="select-departure">R$90</button>
</li>
</ul>
"""


class TestBusonHTMLParser(unittest.TestCase):
    def test_parse_returns_valid_trips(self):
        trips = parse_buson_html(SAMPLE_CARD_HTML)
        self.assertEqual(len(trips), 1)
        trip = trips[0]
        self.assertEqual(trip["departure"], "00:45")
        self.assertEqual(trip["arrival"], "05:25")
        self.assertEqual(trip["price"], 139.0)
        self.assertEqual(trip["company"], "Satelite Norte")

    def test_parse_dismisses_empty_cards(self):
        html = '<div data-cy-type="departure-card" data-cy-name="Util"></div>'
        self.assertEqual(parse_buson_html(html), [])

    def test_parse_real_card_without_spaces_between_tokens(self):
        html = """
        <div data-cy-type="departure-card" data-cy-name="Eucatur">
          <div data-cy="departure-card-locations">
            Horario de saida 01:05Origem Terminal
            Duracao5h 30mHorario de chegada 06:35Destino Rodoviaria
          </div>
          <button data-cy="select-departure">R$118</button>
        </div>
        """
        trips = parse_buson_html(html)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0]["departure"], "01:05")
        self.assertEqual(trips[0]["arrival"], "06:35")
        self.assertEqual(trips[0]["price"], 118.0)


class TestBusonScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = BusonScraper()
        self.origin = make_city("Ribeirao Preto", "SP")
        self.destination = make_city("Uberlandia", "MG")
        self.travel_date = date(2026, 9, 30)

    def test_build_url_format(self):
        url = build_buson_url(
            "0c14d083-0fb7-4243-afd2-4fff3ca5a100",
            "375dd587-9001-acbd-84a4-683dedeadb03",
            date(2026, 9, 30),
        )
        self.assertIn("/pt/bus-schedules-results/", url)
        self.assertIn("0c14d083-0fb7-4243-afd2-4fff3ca5a100", url)
        self.assertIn("375dd587-9001-acbd-84a4-683dedeadb03", url)
        self.assertIn("outbound_date=2026-09-30", url)
        self.assertIn("adults=1", url)

    def test_build_search_url_uses_slug_when_present(self):
        origin = make_city("Ribeirao Preto", "SP", slug_buson="aaa")
        dest = make_city("Uberlandia", "MG", slug_buson="bbb")
        url = self.scraper._build_search_url(origin, dest, self.travel_date)
        self.assertIn("/aaa/bbb", url)
        self.assertIn("outbound_date=2026-09-30", url)

    @patch("src.scrapers.buson.buson_resolve_city_uuid")
    @patch("src.scrapers.buson.BusonScraper._fetch_html")
    def test_search_resolves_uuids(self, mock_fetch, mock_resolve):
        mock_resolve.side_effect = [
            "0c14d083-0fb7-4243-afd2-4fff3ca5a100",
            "375dd587-9001-acbd-84a4-683dedeadb03",
        ]
        mock_fetch.return_value = SAMPLE_CARD_HTML

        loop = asyncio.new_event_loop()
        try:
            trips = loop.run_until_complete(
                self.scraper._search(self.origin, self.destination, self.travel_date)
            )
            self.assertEqual(len(trips), 1)
            self.assertEqual(trips[0].source, "buson")
            self.assertEqual(trips[0].price_brl, 139.0)
            self.assertEqual(trips[0].bus_company, "Satelite Norte")
            mock_resolve.assert_any_call(self.origin)
            mock_resolve.assert_any_call(self.destination)
        finally:
            loop.close()

    @patch("src.scrapers.buson.buson_resolve_city_uuid")
    @patch("src.scrapers.buson.BusonScraper._fetch_html")
    def test_slug_buson_skips_resolve(self, mock_fetch, mock_resolve):
        origin = make_city("Ribeirao Preto", "SP", slug_buson="hardcoded-uuid")
        dest = make_city("Uberlandia", "MG", slug_buson="hardcoded-uuid-2")
        mock_fetch.return_value = "<html></html>"

        loop = asyncio.new_event_loop()
        try:
            trips = loop.run_until_complete(
                self.scraper._search(origin, dest, self.travel_date)
            )
            self.assertEqual(len(trips), 0)
            mock_resolve.assert_not_called()
        finally:
            loop.close()

    @patch("src.scrapers.buson.buson_resolve_city_uuid")
    def test_empty_uuid_results_in_empty(self, mock_resolve):
        mock_resolve.return_value = None
        loop = asyncio.new_event_loop()
        try:
            trips = loop.run_until_complete(
                self.scraper._search(self.origin, self.destination, self.travel_date)
            )
            self.assertEqual(len(trips), 0)
        finally:
            loop.close()

    @patch("src.scrapers.buson.buson_resolve_city_uuid")
    @patch("src.scrapers.buson.BusonScraper._fetch_html")
    def test_fetch_failure_returns_empty(self, mock_fetch, mock_resolve):
        mock_resolve.side_effect = ["aaa", "bbb"]

        async def fail(_url):
            raise RuntimeError("blocked")

        mock_fetch.side_effect = fail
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
