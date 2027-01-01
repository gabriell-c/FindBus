"""Tests for BlaBlaCarScraper.

URL real:
  /search?fn={origem}&tn={destino}&db=YYYY-MM-DD&seats=1&search_origin=BUS_HOME&transport_type=BUS
Cards reais: article[data-testid=e2e-srp-card]
"""
import asyncio
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from src.core.models import City
from src.scrapers.blablacar import (
    BlaBlaCarScraper,
    build_blablacar_segments,
    build_blablacar_url,
    parse_blablacar_html,
)
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch
from tests.camoufox_mocks import FakeSession, make_identity, mock_camoufox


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
    """Desativa o orquestrador real (rede/pacing) nos testes de browser.

    ``fetch_blablacar_bff`` (BFF 1º do ``_search_sync``) também é desligado:
    sem rede, a orquestração deve provar o fallback p/ o caminho Camoufox.
    """
    return [
        patch.object(_stealth_orch, "begin_search", return_value=_FakeSession()),
        patch.object(_stealth_orch, "retry_direct", return_value=None),
        patch("src.scrapers.blablacar.fetch_blablacar_bff", return_value=None),
    ]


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
        patches = _patch_orchestrator()
        for p in patches:
            p.start()
        try:
            with patch.object(self.scraper, "_scrape_camoufox", side_effect=RuntimeError("blocked")):
                loop = asyncio.new_event_loop()
                try:
                    trips = loop.run_until_complete(
                        self.scraper._search(self.origin, self.destination, self.travel_date)
                    )
                    self.assertEqual(len(trips), 0)
                finally:
                    loop.close()
        finally:
            for p in reversed(patches):
                p.stop()

    def test_overnight_arrival_rolls_to_next_day(self):
        html = """
        <article data-testid="e2e-srp-card">
            <p data-testid="e2e-itinerary-departure-time">22:10</p>
            <p data-testid="e2e-itinerary-arrival-time">01:40</p>
            <span data-testid="e2e-tripcard-price-price-value">R$ 90,00</span>
        </article>
        """
        segments = build_blablacar_segments(
            parse_blablacar_html(html), self.origin, self.destination, self.travel_date
        )
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": False}
        patches = _patch_orchestrator()
        for p in patches:
            p.start()
        try:
            with patch.object(self.scraper, "_scrape_camoufox", return_value=(segments, signals)):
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
        finally:
            for p in reversed(patches):
                p.stop()

    def test_search_parses_html_into_segments(self):
        html = """
        <article data-testid="e2e-srp-card">
            <img class="carrier" alt="Cometa" />
            <p data-testid="e2e-itinerary-departure-time">06:00</p>
            <p data-testid="e2e-itinerary-arrival-time">14:30</p>
            <span data-testid="e2e-tripcard-price-price-value">R$ 120,00</span>
        </article>
        """
        segments = build_blablacar_segments(
            parse_blablacar_html(html), self.origin, self.destination, self.travel_date
        )
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": False}
        patches = _patch_orchestrator()
        for p in patches:
            p.start()
        try:
            with patch.object(self.scraper, "_scrape_camoufox", return_value=(segments, signals)):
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
        finally:
            for p in reversed(patches):
                p.stop()


class TestBlaBlaCarStealthContext(unittest.TestCase):
    """SCR-P4: contexto Camoufox aplica o init-script de WebGL/device da
    identidade; SCR-P6: challenge detectado -> tenta o solver configurado
    e re-lê a página (padrão clickbus/buser/flixbus)."""

    def setUp(self):
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Curitiba", "PR")
        self.travel_date = date(2026, 9, 30)
        self.scraper = BlaBlaCarScraper()
        self.url = build_blablacar_url(self.origin, self.destination, self.travel_date)

    def _run_pass(self, identity, page_html: str,
                  challenge_html: str | None = None,
                  solver_available: bool = True):
        session = FakeSession(identity=identity)
        fox, browser, context, page = mock_camoufox(page_html=page_html)
        if challenge_html is not None:
            page.content = MagicMock(side_effect=[challenge_html, page_html])
        solve_calls: list[tuple] = []
        with patch("src.scrapers.blablacar.Camoufox", return_value=fox), \
             patch("src.scrapers.blablacar.detect_challenge",
                   side_effect=lambda html: challenge_html is not None and "CHALLENGE" in html), \
             patch("src.scrapers.blablacar.try_solve_challenge",
                   side_effect=lambda pg, src: (solve_calls.append((pg, src)) or solver_available)), \
             patch("src.scrapers.blablacar.human_delay_ms", return_value=0):
            result = self.scraper._scrape_camoufox(
                session, self.origin, self.destination, self.travel_date, self.url
            )
        return result, context, browser, page, solve_calls

    def test_init_script_applied_with_identity(self):
        ident = make_identity()
        (trips, signals), context, _, _, _ = self._run_pass(ident, "<html>ok</html>")
        context.add_init_script.assert_called_once()
        script = context.add_init_script.call_args.args[0]
        self.assertIn(ident.webgl_vendor, script)
        self.assertIn(ident.webgl_renderer, script)
        self.assertEqual(trips, [])

    def test_no_identity_no_init_script(self):
        _, context, _, _, _ = self._run_pass(None, "<html>ok</html>")
        context.add_init_script.assert_not_called()

    def test_challenge_triggers_solver_and_rereads(self):
        (trips, signals), _, _, page, solve_calls = self._run_pass(
            make_identity(), "<html>ok</html>", challenge_html="CHALLENGE PAGE"
        )
        self.assertEqual(trips, [])
        self.assertIs(signals["challenge"], False)  # resolvido na re-leitura
        self.assertEqual(len(solve_calls), 1)
        self.assertEqual(page.content.call_count, 2)

    def test_challenge_without_solver_keeps_signal(self):
        (trips, signals), _, _, page, solve_calls = self._run_pass(
            make_identity(), "<html>ok</html>",
            challenge_html="CHALLENGE PAGE", solver_available=False,
        )
        self.assertEqual(trips, [])
        self.assertIs(signals["challenge"], True)
        self.assertEqual(len(solve_calls), 1)
        self.assertEqual(page.content.call_count, 1)


if __name__ == "__main__":
    unittest.main()
