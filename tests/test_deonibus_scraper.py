"""
Tests for DeOnibusScraper.
URL real: /passagens-de-onibus/{origem}-todos-para-{destino}-todos
Cards reais: li[itemtype=BusTrip] com data-gtm-travel-*.
"""
import asyncio
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from src.core.models import City
from src.scrapers.deonibus import (
    DeOnibusScraper,
    build_deonibus_url,
    parse_deonibus_html,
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
    """Desativa o orquestrador real (rede/pacing) nos testes de browser."""
    return [
        patch.object(_stealth_orch, "begin_search", return_value=_FakeSession()),
        patch.object(_stealth_orch, "retry_direct", return_value=None),
    ]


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

    def test_search_parses_html_into_segments(self):
        parsed = parse_deonibus_html(SAMPLE_CARD_HTML, self.origin, self.destination, self.travel_date)
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": False}
        patches = _patch_orchestrator()
        for p in patches:
            p.start()
        try:
            with patch.object(self.scraper, "_scrape_camoufox", return_value=(parsed, signals)):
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
        finally:
            for p in reversed(patches):
                p.stop()

    def test_booking_url_points_to_deonibus_not_foreign(self):
        """Regressão: o botão 'comprar' de um trecho DeOnibus nunca pode apontar
        para outra operadora (era o bug do 'deonibus' abrindo a ClickBus)."""
        parsed = parse_deonibus_html(SAMPLE_CARD_HTML, self.origin, self.destination, self.travel_date)
        signals = {"http_error": False, "challenge": False, "timeout": False, "zero_results": False}
        patches = _patch_orchestrator()
        for p in patches:
            p.start()
        try:
            with patch.object(self.scraper, "_scrape_camoufox", return_value=(parsed, signals)):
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
        finally:
            for p in reversed(patches):
                p.stop()


class TestDeOnibusStealthContext(unittest.TestCase):
    """SCR-P4: contexto Camoufox aplica o init-script de WebGL/device da
    identidade; SCR-P6: challenge detectado -> tenta o solver configurado
    e re-lê a página (padrão clickbus/buser/flixbus)."""

    def setUp(self):
        self.scraper = DeOnibusScraper()
        self.origin = make_city("Sao Paulo", "SP")
        self.destination = make_city("Curitiba", "PR")
        self.travel_date = date(2026, 9, 30)
        self.url = build_deonibus_url(self.origin, self.destination, self.travel_date)

    def _run_pass(self, identity, page_html: str,
                  challenge_html: str | None = None,
                  solver_available: bool = True):
        session = FakeSession(identity=identity)
        fox, browser, context, page = mock_camoufox(page_html=page_html)
        if challenge_html is not None:
            page.content = MagicMock(side_effect=[challenge_html, page_html])
        solve_calls: list[tuple] = []
        with patch("src.scrapers.deonibus.Camoufox", return_value=fox), \
             patch("src.scrapers.deonibus.detect_challenge",
                   side_effect=lambda html: challenge_html is not None and "CHALLENGE" in html), \
             patch("src.scrapers.deonibus.try_solve_challenge",
                   side_effect=lambda pg, src: (solve_calls.append((pg, src)) or solver_available)), \
             patch("src.scrapers.deonibus.human_delay_ms", return_value=0):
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
        # solver indisponível: a re-leitura não acontece — o sinal segue
        # True e o orquestrador rotaciona o par
        self.assertEqual(trips, [])
        self.assertIs(signals["challenge"], True)
        self.assertEqual(len(solve_calls), 1)
        self.assertEqual(page.content.call_count, 1)


if __name__ == "__main__":
    unittest.main()
