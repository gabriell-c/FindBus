"""
Tests for FlixBusScraper using Camoufox (browser automation).
FlixBus uses a SPA that opens results in shop.flixbus.com.br.
"""
import asyncio
import unittest
from unittest.mock import MagicMock, patch
import pytest
from datetime import date, timedelta
from src.core.models import City
from src.scrapers.flixbus import FlixBusScraper, parse_flixbus_html
from tests.camoufox_mocks import FakeSession, make_identity, mock_camoufox


def make_city(name: str, state: str, slug: str = None) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        lat=0.0,
        lon=0.0,
        slug_clickbus=None,
        slug_buser=None,
        slug_flixbus=slug,
        aliases=[],
    )


def _run_async(coro):
    """Helper para rodar coroutine em testes síncronos."""
    return asyncio.run(coro)


def _create_mock_fox(html: str, status: int = 200):
    """Cria um mock do Camoufox sync (a API que o scraper usa de verdade):
    ``Camoufox(**launch_opts)`` -> ``fox.start()`` -> ``fox.browser`` ->
    ``browser.new_context(**ctx)`` -> ``context.new_page()``."""
    mock_page = MagicMock()
    mock_page.content = MagicMock(return_value=html)
    mock_page.goto = MagicMock(return_value=MagicMock(status=status))
    mock_page.wait_for_timeout = MagicMock()
    mock_page.evaluate = MagicMock(return_value=False)
    mock_page.query_selector = MagicMock(return_value=None)

    mock_context = MagicMock()
    mock_context.new_page = MagicMock(return_value=mock_page)

    mock_browser = MagicMock()
    mock_browser.new_context = MagicMock(return_value=mock_context)
    mock_browser.close = MagicMock()

    mock_fox = MagicMock()
    mock_fox.start = MagicMock()
    mock_fox.browser = mock_browser

    return mock_fox


class TestFlixBusScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = FlixBusScraper()
        self.origin = make_city("São Paulo", "SP", "sao-paulo-sp")
        self.destination = make_city("Uberlândia", "MG", "uberlandia-mg")
        self.travel_date = date.today() + timedelta(days=7)

    def test_default_company(self):
        """FlixBus uses FlixBus as company name."""
        sample_html = """
        <html>
        <li data-e2e="search-result-item">
            <div data-e2e="search-result-departure-time"><time datetime="2026-10-05T06:50:00Z">06:50</time></div>
            <div data-e2e="search-result-arrival-time"><time datetime="2026-10-05T09:20:00Z">09:20</time></div>
            <span data-e2e="search-result-prices">R$ 144,99</span>
        </li>
        </html>
        """
        trips = parse_flixbus_html(sample_html, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].bus_company, "FlixBus")

    def test_parse_price_format(self):
        """Test parsing price formats."""
        sample_html = """
        <html>
        <li data-e2e="search-result-item">
            <div data-e2e="search-result-departure-time"><time datetime="2026-10-05T03:50:00Z">03:50</time></div>
            <div data-e2e="search-result-arrival-time"><time datetime="2026-10-05T06:20:00Z">06:20</time></div>
            <span data-e2e="search-result-prices">R$&nbsp;144<sup>,99</sup></span>
        </li>
        </html>
        """
        trips = parse_flixbus_html(sample_html, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].price_brl, 144.99)

    @pytest.mark.integration
    @patch('src.scrapers.flixbus.fetch_flixbus_bff', return_value=None)
    @patch('src.scrapers.flixbus.Camoufox')
    def test_http_429_raises(self, MockCamoufox, _mock_fetch_bff):
        """Test HTTP 429 handling returns empty."""
        mock_fox = _create_mock_fox("<html><body>429 Too Many Requests</body></html>", status=429)
        MockCamoufox.return_value = mock_fox
        trips = _run_async(self.scraper._search(self.origin, self.destination, self.travel_date))
        self.assertEqual(len(trips), 0)

    @pytest.mark.integration
    @patch('src.scrapers.flixbus.fetch_flixbus_bff', return_value=None)
    @patch('src.scrapers.flixbus.Camoufox')
    def test_404_page_returns_empty(self, MockCamoufox, _mock_fetch_bff):
        """Test 404 page returns empty."""
        mock_fox = _create_mock_fox("<html><body>Error 404</body></html>", status=404)
        MockCamoufox.return_value = mock_fox
        trips = _run_async(self.scraper._search(self.origin, self.destination, self.travel_date))
        self.assertEqual(len(trips), 0)

    @pytest.mark.integration
    @patch('src.scrapers.flixbus.fetch_flixbus_bff', return_value=None)
    @patch('src.scrapers.flixbus.Camoufox')
    def test_no_matching_price_returns_empty(self, MockCamoufox, _mock_fetch_bff):
        sample_html = """
        <html>
        <li data-e2e="search-result-item">
            <div data-e2e="search-result-departure-time"><time datetime="2026-10-05T03:50:00Z">03:50</time></div>
            <div data-e2e="search-result-arrival-time"><time datetime="2026-10-05T06:20:00Z">06:20</time></div>
            <span>No price here</span>
        </li>
        </html>
        """
        mock_fox = _create_mock_fox(sample_html)
        MockCamoufox.return_value = mock_fox
        trips = _run_async(self.scraper._search(self.origin, self.destination, self.travel_date))
        self.assertEqual(len(trips), 0)


class TestFlixBusParser(unittest.TestCase):
    """Testes unitários para parse_flixbus_html."""

    def _make_cities(self):
        origin = make_city("São Paulo", "SP", "sao-paulo-sp")
        destination = make_city("Uberlândia", "MG", "uberlandia-mg")
        travel_date = date.today() + timedelta(days=7)
        return origin, destination, travel_date

    def test_parse_empty_html(self):
        origin, destination, travel_date = self._make_cities()
        trips = parse_flixbus_html("<html></html>", origin, destination, travel_date)
        self.assertEqual(len(trips), 0)

    def test_parse_multiple_trips(self):
        origin, destination, travel_date = self._make_cities()
        sample_html = """
        <html>
        <li data-e2e="search-result-item">
            <div data-e2e="search-result-departure-time"><time datetime="2026-10-05T03:50:00Z">03:50</time></div>
            <div data-e2e="search-result-arrival-time"><time datetime="2026-10-05T06:20:00Z">06:20</time></div>
            <span data-e2e="search-result-prices">R$ 144,99</span>
        </li>
        <li data-e2e="search-result-item">
            <div data-e2e="search-result-departure-time"><time datetime="2026-10-05T08:00:00Z">08:00</time></div>
            <div data-e2e="search-result-arrival-time"><time datetime="2026-10-05T11:30:00Z">11:30</time></div>
            <span data-e2e="search-result-prices">R$ 129,99</span>
        </li>
        </html>
        """
        trips = parse_flixbus_html(sample_html, origin, destination, travel_date)
        self.assertEqual(len(trips), 2)
        self.assertEqual(trips[0].price_brl, 144.99)
        self.assertEqual(trips[1].price_brl, 129.99)

    def test_parse_missing_data_skips(self):
        """Cards sem preço ou horário são ignorados."""
        origin, destination, travel_date = self._make_cities()
        sample_html = """
        <html>
        <li data-e2e="search-result-item">
            <div data-e2e="search-result-departure-time"><time datetime="2026-10-05T03:50:00Z">03:50</time></div>
            <div data-e2e="search-result-arrival-time"><time datetime="2026-10-05T06:20:00Z">06:20</time></div>
            <span data-e2e="search-result-prices">R$ 144,99</span>
        </li>
        <li data-e2e="search-result-item">
            <div>Sem horário</div>
        </li>
        </html>
        """
        trips = parse_flixbus_html(sample_html, origin, destination, travel_date)
        self.assertEqual(len(trips), 1)


class TestFlixBusStealthInitScript(unittest.TestCase):
    """SCR-P4: o contexto Camoufox aplica o init-script de WebGL/device da
    identidade (mesmo do caminho patchright do orquestrador) — antes o
    browser reportava o renderer real da máquina, incoerente com a cara."""

    def setUp(self):
        self.scraper = FlixBusScraper()
        self.origin = make_city("São Paulo", "SP", "sao-paulo-sp")
        self.destination = make_city("Uberlândia", "MG", "uberlandia-mg")
        self.travel_date = date.today() + timedelta(days=7)

    def _run_pass(self, identity):
        session = FakeSession(identity=identity)
        fox, browser, context, page = mock_camoufox(page_html="<html>ok</html>")
        with patch('src.scrapers.flixbus.Camoufox', return_value=fox), \
             patch('src.scrapers.flixbus.simulate_human_activity'), \
             patch('src.scrapers.flixbus.human_delay_ms', return_value=0), \
             patch('src.scrapers.flixbus.detect_challenge', return_value=False), \
             patch('src.scrapers.flixbus.try_solve_challenge', return_value=False):
            result = self.scraper._scrape_camoufox(
                session, self.origin, self.destination, self.travel_date,
                "https://shop.flixbus.com.br/search?departureCity=x",
            )
        return result, context

    def test_init_script_applied_with_identity(self):
        ident = make_identity()
        (trips, signals), context = self._run_pass(ident)
        context.add_init_script.assert_called_once()
        script = context.add_init_script.call_args.args[0]
        self.assertIn(ident.webgl_vendor, script)
        self.assertIn(ident.webgl_renderer, script)
        self.assertEqual(trips, [])
        self.assertTrue(signals["zero_results"])

    def test_no_identity_no_init_script(self):
        _, context = self._run_pass(None)
        context.add_init_script.assert_not_called()


if __name__ == "__main__":
    unittest.main()
