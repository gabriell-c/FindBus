"""
Tests for FlixBusScraper using Camoufox (browser automation).
FlixBus uses a SPA that opens results in shop.flixbus.com.br.
"""
import asyncio
import unittest
from unittest.mock import MagicMock, AsyncMock, patch
import pytest
from datetime import date, timedelta
from src.core.models import City
from src.scrapers.flixbus import FlixBusScraper, parse_flixbus_html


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


def _create_mock_fox(html: str, current_url: str = "https://shop.flixbus.com.br/search"):
    """Cria um mock do AsyncCamoufox para testes."""
    mock_page = MagicMock()
    mock_page.url = current_url
    mock_page.content = AsyncMock(return_value=html)

    async def mock_goto(url, **kwargs):
        pass

    async def mock_wait_for_timeout(ms):
        pass

    async def mock_click():
        pass

    async def mock_type(text):
        pass

    async def mock_fill(text):
        pass

    async def mock_query_selector(sel):
        m = MagicMock()
        m.click = mock_click
        m.type = mock_type
        m.fill = mock_fill
        return m

    mock_page.goto = mock_goto
    mock_page.wait_for_timeout = mock_wait_for_timeout
    mock_page.click = mock_click
    mock_page.type = mock_type
    mock_page.fill = mock_fill
    mock_page.query_selector = mock_query_selector

    mock_fox = MagicMock()
    mock_fox.new_page = AsyncMock(return_value=mock_page)

    async def mock_start():
        return mock_fox

    async def mock_close():
        pass

    mock_fox.start = mock_start
    mock_fox.close = mock_close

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
    @patch('camoufox.async_api.AsyncCamoufox')
    def test_http_429_raises(self, MockCamoufox):
        """Test HTTP 429 handling returns empty."""
        mock_fox = _create_mock_fox("<html><body>429 Too Many Requests</body></html>")
        MockCamoufox.return_value = mock_fox
        trips = _run_async(self.scraper._search(self.origin, self.destination, self.travel_date))
        self.assertEqual(len(trips), 0)

    @pytest.mark.integration
    @patch('camoufox.async_api.AsyncCamoufox')
    def test_404_page_returns_empty(self, MockCamoufox):
        """Test 404 page returns empty."""
        mock_fox = _create_mock_fox("<html><body>Error 404</body></html>")
        MockCamoufox.return_value = mock_fox
        trips = _run_async(self.scraper._search(self.origin, self.destination, self.travel_date))
        self.assertEqual(len(trips), 0)

    @pytest.mark.integration
    @patch('camoufox.async_api.AsyncCamoufox')
    def test_no_matching_price_returns_empty(self, MockCamoufox):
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


if __name__ == "__main__":
    unittest.main()
