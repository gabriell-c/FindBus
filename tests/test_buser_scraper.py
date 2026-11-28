"""
Tests for BuserScraper using Playwright (browser automation).
Uses sync API (run_in_executor) to avoid Windows asyncio subprocess issues.
"""
import asyncio
import unittest
from unittest.mock import MagicMock, patch
from datetime import date, timedelta
from src.core.models import City
from src.scrapers.buser import BuserScraper
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch


class _FakeSession:
    """Sessão sem rede: saída direta, report no-op."""
    exit_key = "direct"
    proxy_url = None
    identity = None

    @property
    def proxies(self):
        return None

    def report(self, **kwargs):
        pass


def _patch_orchestrator():
    """Desativa o orquestrador real (rede/pacing) nos testes de browser."""
    return [
        patch.object(_stealth_orch, "begin_search", return_value=_FakeSession()),
        patch.object(_stealth_orch, "retry_direct", return_value=None),
    ]


def make_city(name: str, state: str, slug: str = None) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        lat=0.0,
        lon=0.0,
        slug_clickbus=None,
        slug_buser=slug,
        slug_flixbus=None,
        aliases=[],
    )


class _AsyncContextManager:
    """Helper to make any object behave as an async context manager."""
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, exc_type, exc, tb):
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
        return _AsyncContextManager(MockPlaywrightManager(mock_browser))

    return sync_playwright_mock, mock_browser, mock_page


class TestBuserScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = BuserScraper()
        self.origin = make_city("São Paulo", "SP", "sao-paulo-sp")
        self.destination = make_city("Rio de Janeiro", "RJ", "rio-de-janeiro-rj")
        self.travel_date = date(2026, 9, 25)

    def test_404_page_returns_empty(self):
        """Test that a 404 page returns an empty list of trips."""
        signals = {"http_error": True, "challenge": False, "timeout": False, "zero_results": True}
        patches = _patch_orchestrator()
        for p in patches:
            p.start()
        try:
            with patch.object(BuserScraper, "_scrape_via_browser", return_value=([], signals)):
                trips = asyncio.run(self.scraper._search(self.origin, self.destination, self.travel_date))
        finally:
            for p in reversed(patches):
                p.stop()
        self.assertEqual(len(trips), 0)

    def test_parse_price_format(self):
        """Test that price is correctly parsed from the API response."""
        sample_data = {
            "groups_by_date": [
                {
                    "datetime_ida": "2026-09-25T08:00:00-03:00",
                    "grupos": [
                        {
                            "extra_mkp_extra": {"preco_final": 150.50},
                            "company_id": 860,
                            "datetime_ida": "2026-09-25T08:00:00-03:00",
                            "chegada_ida": "2026-09-25T12:30:00-03:00",
                        }
                    ]
                }
            ]
        }
        trips = self.scraper._parse_results(sample_data, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].price_brl, 150.5)
        self.assertEqual(trips[0].bus_company, "Buser")

    def test_fetch_and_parse_success(self):
        """Test successful fetch and parsing of trip data."""
        sample_data = {
            "groups_by_date": [
                {
                    "datetime_ida": "2026-09-25T08:00:00-03:00",
                    "grupos": [
                        {
                            "extra_mkp_extra": {"preco_final": 200.00},
                            "company_id": 860,
                            "datetime_ida": "2026-09-25T08:00:00-03:00",
                            "chegada_ida": "2026-09-25T14:00:00-03:00",
                        },
                        {
                            "extra_mkp_extra": {"preco_final": 180.00},
                            "company_id": 1,
                            "datetime_ida": "2026-09-25T10:00:00-03:00",
                            "chegada_ida": "2026-09-25T16:00:00-03:00",
                        }
                    ]
                }
            ]
        }
        trips = self.scraper._parse_results(sample_data, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)
        self.assertEqual(trips[0].price_brl, 200.0)
        self.assertEqual(trips[1].price_brl, 180.0)

    def test_http_429_raises(self):
        """Test that HTTP 429 (Too Many Requests) is handled gracefully."""
        signals = {"http_error": True, "challenge": False, "timeout": False, "zero_results": True}
        patches = _patch_orchestrator()
        for p in patches:
            p.start()
        try:
            with patch.object(BuserScraper, "_scrape_via_browser", return_value=([], signals)):
                trips = asyncio.run(self.scraper._search(self.origin, self.destination, self.travel_date))
        finally:
            for p in reversed(patches):
                p.stop()
        self.assertEqual(len(trips), 0)

    def test_no_matching_price_returns_empty(self):
        sample_data = {"groups_by_date": []}
        trips = self.scraper._parse_results(sample_data, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 0)

    def test_default_company_when_not_found(self):
        sample_data = {
            "groups_by_date": [
                {
                    "datetime_ida": "2026-09-25T08:00:00-03:00",
                    "grupos": [
                        {
                            "extra_mkp_extra": {"preco_final": 200.00},
                            "company_id": 999,  # Unknown company
                            "datetime_ida": "2026-09-25T08:00:00-03:00",
                            "chegada_ida": "2026-09-25T12:00:00-03:00",
                        }
                    ]
                }
            ]
        }
        trips = self.scraper._parse_results(sample_data, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].bus_company, "Buser")


if __name__ == "__main__":
    unittest.main()
