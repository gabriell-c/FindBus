"""
Tests for BuserScraper using Playwright (browser automation).
Uses sync API (run_in_executor) to avoid Windows asyncio subprocess issues.
"""
import asyncio
import unittest
from unittest.mock import patch
from datetime import date, datetime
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

    def test_parse_results_real_datetimes_take_precedence_over_fallback(self):
        """Caminho 1 (P10): datetime real da API é usado; o fallback
        08:00/+4h só aparece quando o campo falta."""
        sample_data = {
            "groups_by_date": [
                {
                    "grupos": [
                        {
                            "extra_mkp_extra": {"preco_final": 99.00},
                            "company_name": "Flecha Limpa",
                            "datetime_ida": "2026-09-25T10:05:00-03:00",
                            "chegada_ida": "2026-09-25T13:20:00-03:00",
                        }
                    ]
                }
            ]
        }
        trips = self.scraper._parse_results(sample_data, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].departure.strftime("%H:%M"), "10:05")
        self.assertEqual(trips[0].arrival.strftime("%H:%M"), "13:20")
        self.assertEqual(trips[0].bus_company, "Flecha Limpa")

    def test_parse_results_missing_datetimes_use_conditional_fallback(self):
        """Caminho 2 (P10): sem datetime/chegada, o fallback condicional preenche
        08:00 (saída) e +4h (chegada) no dia da viagem — e não zera o trecho."""
        sample_data = {
            "groups_by_date": [
                {
                    "grupos": [
                        {
                            "extra_mkp_extra": {"preco_final": 77.00},
                            # datetime_ida/chegada_ida ausentes de propósito
                        }
                    ]
                }
            ]
        }
        trips = self.scraper._parse_results(sample_data, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].departure.date(), self.travel_date)
        self.assertEqual(trips[0].departure.hour, 8)
        self.assertEqual(trips[0].arrival.hour, 12)  # 08:00 + 4h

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


class TestBuserParseDatetime(unittest.TestCase):
    """BUG-4: valores com sufixo 'Z' (UTC) deviam ser convertidos pra hora
    local BR (America/Sao_Paulo) antes de virar naive — antes, o fuso era
    descartado sem conversão (horário 3h à frente)."""

    def setUp(self):
        self.scraper = BuserScraper()

    def test_utc_z_converts_to_brt_naive(self):
        """'Z' (UTC) vira hora local (-3) e sai naive do pipeline."""
        dt = self.scraper._parse_datetime("2026-09-25T11:00:00Z")
        self.assertIsNotNone(dt)
        self.assertIsNone(dt.tzinfo)
        self.assertEqual(dt, datetime(2026, 9, 25, 8, 0, 0))  # 11:00 UTC = 08:00 BRT

    def test_explicit_negative_offset_converts_to_brt_naive(self):
        dt = self.scraper._parse_datetime("2026-09-25T08:00:00-03:00")
        self.assertIsNotNone(dt)
        self.assertIsNone(dt.tzinfo)
        self.assertEqual(dt, datetime(2026, 9, 25, 8, 0, 0))

    def test_naive_string_passes_through_unchanged(self):
        """Sem Z/offset: nada de conversão — a string já é hora local."""
        dt = self.scraper._parse_datetime("2026-09-25T08:00:00")
        self.assertIsNotNone(dt)
        self.assertIsNone(dt.tzinfo)
        self.assertEqual(dt, datetime(2026, 9, 25, 8, 0, 0))

    def test_invalid_or_empty_returns_none(self):
        self.assertIsNone(self.scraper._parse_datetime(None))
        self.assertIsNone(self.scraper._parse_datetime(""))
        self.assertIsNone(self.scraper._parse_datetime("nao-e-data"))


if __name__ == "__main__":
    unittest.main()
