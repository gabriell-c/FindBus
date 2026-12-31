"""Tests for BusonScraper.

Buson uses API /napi/searches/{id} to return trips.
"""
import asyncio
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from src.core.models import City
from src.scrapers.buson import BusonScraper, parse_buson_trip
from tests.camoufox_mocks import FakeSession, make_identity, mock_camoufox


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


class TestBusonCamoufoxContext(unittest.TestCase):
    """SCR-P3/P4: o contexto Camoufox herda a identidade do par — antes o
    Buson fazia rotação de IP mas descartava a metade 'identidade' do par
    (new_context() vazio: fingerprint default do Camoufox, sem o init-script
    de WebGL que os demais scrapers aplicam)."""

    def setUp(self):
        self.scraper = BusonScraper()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Curitiba", "PR")
        self.travel_date = date(2026, 9, 30)

    def _run_pass(self, session, page_html: str = "<html><body>buson ok</body></html>"):
        fox, browser, context, page = mock_camoufox(page_html=page_html)
        with patch("src.scrapers.buson.Camoufox", return_value=fox), \
             patch("src.scrapers.buson.detect_challenge", return_value=False), \
             patch("src.scrapers.buson.try_solve_challenge", return_value=False), \
             patch("src.scrapers.buson.human_delay_ms", return_value=0):
            return self.scraper._scrape_camoufox(
                session, self.origin, self.destination, self.travel_date
            ), context, browser, page

    def test_context_uses_identity_kwargs(self):
        ident = make_identity()
        session = FakeSession(identity=ident)
        _, context, browser, _ = self._run_pass(session)
        browser.new_context.assert_called_once_with(
            locale=ident.locale,
            timezone_id=ident.timezone,
            viewport={"width": ident.viewport_width, "height": ident.viewport_height},
            extra_http_headers={"Accept-Language": ", ".join(ident.languages)},
        )
        context.close.assert_called_once()  # cleanup fecha o contexto

    def test_context_adds_stealth_init_script(self):
        ident = make_identity()
        session = FakeSession(identity=ident)
        (trips, signals), context, _, _ = self._run_pass(session)
        context.add_init_script.assert_called_once()
        script = context.add_init_script.call_args.args[0]
        # o script reporta o hardware da identidade, não o da máquina
        self.assertIn(ident.webgl_vendor, script)
        self.assertIn(ident.webgl_renderer, script)
        self.assertEqual(trips, [])
        self.assertEqual(signals["zero_results"], True)

    def test_no_identity_keeps_default_context(self):
        session = FakeSession(identity=None)
        _, context, browser, _ = self._run_pass(session)
        browser.new_context.assert_called_once_with()  # kwargs vazios, como antes
        context.add_init_script.assert_not_called()


class TestBusonChallengeSolver(unittest.TestCase):
    """SCR-P6: detectou challenge -> tenta o solver configurado e re-lê a
    página (padrão clickbus/buser/flixbus; o Buson só rotacionava)."""

    def setUp(self):
        self.scraper = BusonScraper()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Curitiba", "PR")
        self.travel_date = date(2026, 9, 30)

    def test_challenge_triggers_solver_and_rereads(self):
        session = FakeSession(identity=make_identity())
        fox, browser, context, page = mock_camoufox()
        page.content = MagicMock(side_effect=["CHALLENGE PAGE", "CLEAN PAGE"])
        solve_calls: list[tuple] = []
        with patch("src.scrapers.buson.Camoufox", return_value=fox), \
             patch("src.scrapers.buson.detect_challenge", side_effect=lambda html: "CHALLENGE" in html), \
             patch("src.scrapers.buson.human_delay_ms", return_value=0), \
             patch("src.scrapers.buson.try_solve_challenge",
                   side_effect=lambda pg, src: (solve_calls.append((pg, src)) or True)):
            trips, signals = self.scraper._scrape_camoufox(
                session, self.origin, self.destination, self.travel_date
            )
        self.assertEqual(trips, [])
        self.assertIs(signals["challenge"], False)  # resolvido na re-leitura
        self.assertEqual(len(solve_calls), 1)
        self.assertIs(solve_calls[0][0], page)
        self.assertEqual(solve_calls[0][1], "buson")
        self.assertEqual(page.content.call_count, 2)

    def test_challenge_without_solver_keeps_signal(self):
        """Sem solver (default): o challenge segue reportado — o orquestrador
        rotaciona o par. Nada muda no comportamento padrão."""
        session = FakeSession(identity=make_identity())
        fox, browser, context, page = mock_camoufox()
        page.content = MagicMock(side_effect=["CHALLENGE PAGE"])
        with patch("src.scrapers.buson.Camoufox", return_value=fox), \
             patch("src.scrapers.buson.detect_challenge", side_effect=lambda html: "CHALLENGE" in html), \
             patch("src.scrapers.buson.try_solve_challenge", return_value=False) as solve:
            trips, signals = self.scraper._scrape_camoufox(
                session, self.origin, self.destination, self.travel_date
            )
        self.assertEqual(trips, [])
        self.assertIs(signals["challenge"], True)
        solve.assert_called_once_with(page, "buson")
