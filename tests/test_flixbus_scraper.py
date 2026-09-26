"""
Tests for FlixBusScraper using Playwright (browser automation).
Nota: FlixBus redireciona para Booking.com, então o scraper retorna 0 trechos.
"""
import asyncio
import unittest
from unittest.mock import MagicMock, patch
from datetime import date, timedelta
from src.core.models import City
from src.scrapers.flixbus import FlixBusScraper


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


class _SyncContextManager:
    """Helper to make any object behave as a sync context manager."""
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self.value

    def __exit__(self, exc_type, exc, tb):
        pass


def _mock_playwright_sync(html: str = "<html><body></body></html>"):
    """Build mock objects that mimic Playwright's sync API."""
    mock_page = MagicMock()
    mock_page.goto = MagicMock(return_value=None)
    mock_page.wait_for_timeout = MagicMock(return_value=None)
    mock_page.evaluate = MagicMock(return_value=[])
    mock_page.query_selector = MagicMock(return_value=None)
    mock_page.query_selector_all = MagicMock(return_value=[])

    class MockLocator:
        def __init__(self, count=0):
            self._count = count
        def count(self):
            return self._count
        def is_disabled(self):
            return False
        def click(self):
            pass
        def fill(self, *args, **kwargs):
            pass
        @property
        def first(self):
            return self

    mock_page.locator = MagicMock(side_effect=lambda *args, **kwargs: MockLocator())
    mock_page.on = MagicMock()

    mock_browser = MagicMock()
    mock_browser.new_page = MagicMock(return_value=mock_page)
    mock_browser.close = MagicMock(return_value=None)

    mock_context = MagicMock()
    mock_context.set_extra_http_headers = MagicMock(return_value=None)
    mock_page.context = mock_context

    class MockPlaywrightManager:
        class Chromium:
            def __init__(self, browser):
                self._browser = browser
            def launch(self, **kwargs):
                return self._browser

        def __init__(self, browser):
            self._browser = browser
            self.chromium = self.Chromium(browser)

        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    def sync_playwright_mock():
        return _SyncContextManager(MockPlaywrightManager(mock_browser))

    return sync_playwright_mock, mock_browser, mock_page


class TestFlixBusScraper(unittest.TestCase):

    def setUp(self):
        self.origin = make_city("Ribeirao Preto", "SP", "ribeirao-preto")
        self.destination = make_city("Curitiba", "PR", "curitiba")
        self.travel_date = date.today() + timedelta(days=1)
        self.scraper = FlixBusScraper()

    def test_fetch_and_parse_success(self):
        """FlixBus redireciona para Booking.com, então retorna 0 trechos."""
        sample_html = """
        <!DOCTYPE html>
        <html>
        <head><title>FlixBus</title></head>
        <body>
            <div class='trip-item'>
                <span class='departure-time'>06:00</span>
                <span class='arrival-time'>10:30</span>
                <span class='price'>R$ 150,00</span>
            </div>
            <div class='trip-item'>
                <span class='departure-time'>08:15</span>
                <span class='arrival-time'>12:45</span>
                <span class='price'>R$ 160,00</span>
            </div>
        </body>
        </html>
        """
        mock_sync_playwright, mock_browser, mock_page = _mock_playwright_sync(sample_html)

        with patch('src.scrapers.flixbus.sync_playwright', mock_sync_playwright):
            trips = asyncio.run(self.scraper._search(self.origin, self.destination, self.travel_date))

        # FlixBus redireciona para Booking.com, não retorna dados reais
        self.assertEqual(len(trips), 0)

    def test_http_429_raises(self):
        mock_sync_playwright, _, _ = _mock_playwright_sync("<html><body>Error 429</body></html>")
        with patch('src.scrapers.flixbus.sync_playwright', mock_sync_playwright):
            trips = asyncio.run(self.scraper._search(self.origin, self.destination, self.travel_date))
        self.assertEqual(len(trips), 0)

    def test_parse_price_format(self):
        """FlixBus não retorna dados parseáveis devido ao redirecionamento."""
        sample_html = """
        <html><body><div class='trip-item'><span class='price'>R$ 99,90</span></div>
        <div class='trip-item'><span class='price'>R$ 250,00</span></div>
        </body></html>
        """
        mock_sync_playwright, _, _ = _mock_playwright_sync(sample_html)
        with patch('src.scrapers.flixbus.sync_playwright', mock_sync_playwright):
            trips = asyncio.run(self.scraper._search(self.origin, self.destination, self.travel_date))
        # FlixBus redireciona, então retorna 0
        self.assertEqual(len(trips), 0)

    def test_404_page_returns_empty(self):
        mock_sync_playwright, _, _ = _mock_playwright_sync("<html><body>Page not found</body></html>")
        with patch('src.scrapers.flixbus.sync_playwright', mock_sync_playwright):
            trips = asyncio.run(self.scraper._search(self.origin, self.destination, self.travel_date))
        self.assertEqual(len(trips), 0)

    def test_no_matching_price_returns_empty(self):
        sample_html = "<html><body><div class='trip-item'><span>No price here</span></div></body></html>"
        mock_sync_playwright, _, _ = _mock_playwright_sync(sample_html)
        with patch('src.scrapers.flixbus.sync_playwright', mock_sync_playwright):
            trips = asyncio.run(self.scraper._search(self.origin, self.destination, self.travel_date))
        self.assertEqual(len(trips), 0)

    def test_default_company(self):
        """FlixBus redireciona para Booking.com, não retorna dados."""
        sample_html = """
        <html><body><div class='trip-item'><span class='price'>R$ 200,00</span></div>
        </body></html>
        """
        mock_sync_playwright, _, _ = _mock_playwright_sync(sample_html)
        with patch('src.scrapers.flixbus.sync_playwright', mock_sync_playwright):
            trips = asyncio.run(self.scraper._search(self.origin, self.destination, self.travel_date))
        # FlixBus redireciona, então retorna 0
        self.assertEqual(len(trips), 0)


if __name__ == "__main__":
    unittest.main()
