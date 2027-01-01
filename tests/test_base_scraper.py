"""SCR-P5: fluxo retry/report centralizado em BaseScraper._scrape_with_direct_retry.

A matriz cobre os 5 ramos do helper (antes era copy-paste nos 7 scrapers —
exatamente essa duplicação gerou a assimetria do SCR-P6):
1. trechos na 1ª passada -> reporta a principal e devolve
2. vazio + saída proxy + retry com trechos -> reporta o retry e devolve
3. vazio + saída proxy + retry vazio -> reporta as duas e devolve a principal
4. vazio + saída direta -> retry_direct nem é chamado
5. vazio + retry_direct desligado (None) -> reporta só a principal
"""
import unittest
from unittest.mock import patch

from src.scrapers.base import BaseScraper
from src.scrapers.stealth.orchestrator import orchestrator as _orch


class _FakeSession:
    """Sessão falsa: registra os reports para inspeção (report real é idempotente)."""

    def __init__(self, exit_key: str = "1.2.3.4:8080", identity=None):
        self.exit_key = exit_key
        self.identity = identity
        self.proxy_url = None if exit_key == "direct" else "http://1.2.3.4:8080"
        self.reports: list[dict] = []

    def report(self, **kwargs):
        self.reports.append(kwargs)


class _ProbeScraper(BaseScraper):
    """Scraper mínimo para exercitar só o helper.

    Os resultados são indexados pela saída da sessão: a passada principal
    (proxy) e o retry (IP direto) recebem os MESMOS args — o que muda é a
    sessão, exatamente como nos 7 scrapers.
    """

    source_name: str = "probe"

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.results: dict[str, tuple] = {}

    async def _search(self, origin, destination, travel_date):
        return []

    def _build_search_url(self, origin, destination, travel_date) -> str:
        return ""

    def scrape(self, session, *args) -> tuple:
        self.calls.append((session.exit_key, args))
        return self.results[session.exit_key]


class TestScrapeWithDirectRetry(unittest.TestCase):
    def test_main_success_reports_main_and_skips_retry(self):
        s = _ProbeScraper()
        s.results["1.2.3.4:8080"] = (["trip-1"], {"zero_results": False})
        sess = _FakeSession("1.2.3.4:8080")
        with patch.object(_orch, "retry_direct") as rd:
            trips = s._scrape_with_direct_retry(sess, s.scrape, "arg-x")
        self.assertEqual(trips, ["trip-1"])
        self.assertEqual(s.calls, [("1.2.3.4:8080", ("arg-x",))])
        rd.assert_not_called()
        # T2 (stealth): o caminho browser marca os sinais com path="browser"
        self.assertEqual(sess.reports, [{"zero_results": False, "path": "browser"}])

    def test_main_empty_retry_success(self):
        s = _ProbeScraper()
        s.results["1.2.3.4:8080"] = ([], {"zero_results": True, "timeout": False})
        s.results["direct"] = (["trip-r"], {"zero_results": False})
        sess = _FakeSession("1.2.3.4:8080")
        retry_sess = _FakeSession("direct")
        with patch.object(_orch, "retry_direct", return_value=retry_sess) as rd:
            trips = s._scrape_with_direct_retry(sess, s.scrape, "arg-x")
        self.assertEqual(trips, ["trip-r"])
        rd.assert_called_once_with("probe")
        self.assertEqual(s.calls, [("1.2.3.4:8080", ("arg-x",)), ("direct", ("arg-x",))])
        # T2 (stealth): a passada browser marca path="browser" no report
        self.assertEqual(retry_sess.reports, [{"zero_results": False, "path": "browser"}])
        self.assertEqual(sess.reports, [])

    def test_both_empty_reports_both_sessions(self):
        s = _ProbeScraper()
        s.results["1.2.3.4:8080"] = ([], {"zero_results": True, "http_error": True})
        s.results["direct"] = ([], {"zero_results": True, "challenge": True})
        sess = _FakeSession("1.2.3.4:8080")
        retry_sess = _FakeSession("direct")
        with patch.object(_orch, "retry_direct", return_value=retry_sess):
            trips = s._scrape_with_direct_retry(sess, s.scrape, "arg-x")
        self.assertEqual(trips, [])
        self.assertEqual(retry_sess.reports, [{"zero_results": True, "challenge": True, "path": "browser"}])
        self.assertEqual(sess.reports, [{"zero_results": True, "http_error": True, "path": "browser"}])

    def test_direct_exit_never_calls_retry_direct(self):
        s = _ProbeScraper()
        s.results["direct"] = ([], {"zero_results": True})
        sess = _FakeSession("direct")
        with patch.object(_orch, "retry_direct") as rd:
            trips = s._scrape_with_direct_retry(sess, s.scrape, "arg-x")
        self.assertEqual(trips, [])
        rd.assert_not_called()
        self.assertEqual(sess.reports, [{"zero_results": True, "path": "browser"}])

    def test_retry_direct_disabled_reports_main_only(self):
        s = _ProbeScraper()
        s.results["1.2.3.4:8080"] = ([], {"zero_results": True, "timeout": True})
        sess = _FakeSession("1.2.3.4:8080")
        with patch.object(_orch, "retry_direct", return_value=None) as rd:
            trips = s._scrape_with_direct_retry(sess, s.scrape, "arg-x")
        self.assertEqual(trips, [])
        rd.assert_called_once_with("probe")
        self.assertEqual(sess.reports, [{"zero_results": True, "timeout": True, "path": "browser"}])

    def test_scrape_exception_propagates_to_caller(self):
        """O helper NÃO engole exceção da passada — o except do _search_sync
        (que reporta timeout/zero_results) continua dono do tratamento."""
        s = _ProbeScraper()

        def boom(session, *args):
            raise RuntimeError("blocked")

        sess = _FakeSession("direct")
        with patch.object(_orch, "retry_direct", return_value=None):
            with self.assertRaises(RuntimeError):
                s._scrape_with_direct_retry(sess, boom, "arg-x")
        self.assertEqual(sess.reports, [])


if __name__ == "__main__":
    unittest.main()
