"""Onda R1 — wrapper generico de operadoras (``src/scrapers/operadora.py``).

Hermetico: orquestrador mockado (``FakeSession`` do ``tests/camoufox_mocks``
— saída DIRETA, sem proxy/rede), BFF via patch no nome do modulo e Camoufox
mockado (padrão ``mock_camoufox``). O idiom exercitado e o mesmo das 8
fontes: ``_bff_first_search`` (O19) — BFF ok → sem browser; BFF falhou →
Camoufox (XHR jcatlm / HTML embutido do white-label); operadora de
cobertura (segments: false) → [] honesto sem orquestrador.
"""
import json
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from src.scrapers.operadora import OperadoraScraper, get_operadora_scrapers
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch
from tests.camoufox_mocks import FakeSession, mock_camoufox

from tests.test_operadora_bff import JCATLM_ROUTES, WL_DEPARTURES_PAYLOAD, make_city, shape_fingerprint


def _ssr_html(next_data: dict) -> str:
    """Pagina SSR white-label: o JSON em ``__NEXT_DATA__`` (recon guaira)."""
    payload = json.dumps({
        "props": {"pageProps": {"pageData": next_data}},
        "page": "/onibus/[from]/[to]",
    })
    return f'<script id="__NEXT_DATA__" type="application/json">{payload}</script>'


class TestOperadoraWrapperBase(unittest.TestCase):

    def setUp(self):
        self.origin = make_city("Belo Horizonte", "MG")
        self.destination = make_city("São Paulo", "SP")
        self.day = date(2027, 1, 9)
        self.session = FakeSession(identity=None, exit_key="direct", proxy_url=None)
        p_retry = patch.object(_stealth_orch, "retry_direct", return_value=None)
        p_retry.start()
        self._handles = [p_retry]

    def tearDown(self):
        for p in reversed(self._handles):
            p.stop()

    def _begin_search_patch(self):
        return patch.object(_stealth_orch, "begin_search", return_value=self.session)


class TestJcatlmWrapper(TestOperadoraWrapperBase):
    """expresso_do_sul (company 4): BFF 1º + fallback Camoufox (XHR getRoutes)."""

    def test_bff_ok_returns_without_browser(self):
        scraper = OperadoraScraper("expresso_do_sul")
        with self._begin_search_patch(), \
             patch("src.scrapers.operadora.fetch_operadora_bff",
                   return_value=JCATLM_ROUTES) as bff, \
             patch("src.scrapers.operadora.Camoufox") as fox:
            trips = scraper._search_sync(self.origin, self.destination, self.day)
        self.assertEqual(len(trips), 2)
        self.assertEqual(bff.call_count, 1)
        fox.assert_not_called()  # BFF ok → nem abre browser
        self.assertEqual(self.session.reports[-1], {"path": "bff"})

    def test_bff_drift_records_sentinel_then_browser(self):
        """BFF respondeu mas parser zerou → evento bff_drift (T1) com o
        fingerprint da PRÓPRIA operadora ANTES do fallback (que zera no
        mock — a sentinela e o caminho 'browser' no report sao o contrato)."""
        scraper = OperadoraScraper("expresso_do_sul")
        drift = {"foo": 1}  # sem success/result → parser zera
        with self._begin_search_patch(), \
             patch("src.scrapers.operadora.fetch_operadora_bff", return_value=drift), \
             patch("src.scrapers.operadora.resolve_jcatlm_place", return_value=None), \
             patch("src.scrapers.operadora.Camoufox") as fox, \
             patch("src.scrapers.operadora.detect_challenge", return_value=False), \
             patch("src.scrapers.base.record_bff_drift") as drift_rec:
            trips = scraper._search_sync(self.origin, self.destination, self.day)
        self.assertEqual(trips, [])
        self.assertEqual(self.session.reports[-1].get("path"), "browser")
        fox.assert_called()  # o fallback de fato tentou o browser
        drift_rec.assert_called_once()
        kwargs = drift_rec.call_args.kwargs
        self.assertEqual(kwargs["source"], "expresso_do_sul")
        self.assertEqual(kwargs["shape_hash"], shape_fingerprint("expresso_do_sul", drift))
        self.assertEqual(kwargs["missing_keys"], ["success", "result"])

    def test_bff_none_falls_to_jcatlm_browser_xhr(self):
        """BFF indisponível → Camoufox abre o deep-link da skin e captura a
        XHR getRoutes (o handler registrado em page.on é acionado durante a
        espera — mesmo loop de 20s do Buson)."""
        scraper = OperadoraScraper("expresso_do_sul")
        fox, browser, context, page = mock_camoufox(page_html="<html></html>")
        captured_handlers: list = []
        page.on = MagicMock(side_effect=lambda event, handler: captured_handlers.append(handler))

        fake_resp = MagicMock(status=200, url="https://api.jcatlm.com.br/route/v1/getRoutes")
        fake_resp.json = MagicMock(return_value=JCATLM_ROUTES)

        def _wait(ms):
            if captured_handlers:
                captured_handlers[0](fake_resp)

        page.wait_for_timeout = MagicMock(side_effect=_wait)

        with self._begin_search_patch(), \
             patch("src.scrapers.operadora.fetch_operadora_bff", return_value=None), \
             patch("src.scrapers.operadora.resolve_jcatlm_place",
                   side_effect=lambda slug, city, kind, origin_id=None, proxies=None:
                   5410 if kind == "origin" else -1), \
             patch("src.scrapers.operadora.Camoufox", return_value=fox), \
             patch("src.scrapers.operadora.detect_challenge", return_value=False):
            trips = scraper._search_sync(self.origin, self.destination, self.day)

        self.assertEqual(len(trips), 2)
        self.assertEqual(trips[0].source, "expresso_do_sul")
        self.assertEqual(self.session.reports[-1].get("path"), "browser")
        self.assertFalse(self.session.reports[-1].get("zero_results", True))
        # deep-link com os ids reais + data_ida em DDMMYYYY (bundle JCA)
        goto_url = page.goto.call_args[0][0]
        self.assertIn("/resultado-de-busca?origem_id=5410&destino_id=-1&data_ida=09012027", goto_url)
        self.assertTrue(goto_url.startswith("https://www.expressodosul.com.br"))


class TestWlWrapper(TestOperadoraWrapperBase):
    """guaira (clientId 10810): fallback lê o JSON EMBUTIDO do HTML SSR —
    mais robusto que interceptar XHR (a carga e server-side, recon)."""

    def test_bff_none_falls_to_wl_ssr(self):
        scraper = OperadoraScraper("guaira")
        next_data = {"departureDate": "2027-01-11", "trips": WL_DEPARTURES_PAYLOAD["trips"]}
        fox, browser, context, page = mock_camoufox(
            page_html=_ssr_html(next_data))
        with self._begin_search_patch(), \
             patch("src.scrapers.operadora.fetch_operadora_bff", return_value=None), \
             patch("src.scrapers.operadora.resolve_wl_slug",
                   side_effect=lambda slug, city, proxies=None:
                   "campinas-sp" if city.name.lower().startswith("c") else "araras-sp"), \
             patch("src.scrapers.operadora.Camoufox", return_value=fox), \
             patch("src.scrapers.operadora.detect_challenge", return_value=False):
            trips = scraper._search_sync(
                make_city("Campinas", "SP"), make_city("Araras", "SP"), date(2027, 1, 11))
        self.assertEqual(len(trips), 2)
        self.assertEqual(trips[0].source, "guaira")
        self.assertEqual(self.session.reports[-1].get("path"), "browser")
        goto_url = page.goto.call_args[0][0]
        self.assertEqual(goto_url, "https://danubio-braganca.clickbus.com.br"
                                    "/onibus/campinas-sp/araras-sp?departureDate=2027-01-11")


class TestCatalogWrapper(TestOperadoraWrapperBase):
    """aguia_branca (segments: false): [] honesto SEM orquestrador/browser —
    o catálogo não fecha trecho (CR-1); o caminho HTML e R2."""

    def test_catalog_operadora_returns_empty_no_orchestrator(self):
        scraper = OperadoraScraper("aguia_branca")
        with patch.object(_stealth_orch, "begin_search") as begin:
            trips = scraper._search_sync(make_city("Vitória", "ES"),
                                        make_city("Juiz de Fora", "MG"), self.day)
        self.assertEqual(trips, [])
        begin.assert_not_called()

    def test_unknown_slug_returns_empty_no_orchestrator(self):
        scraper = OperadoraScraper("operadora_inexistente")
        with patch.object(_stealth_orch, "begin_search") as begin:
            trips = scraper._search_sync(self.origin, self.destination, self.day)
        self.assertEqual(trips, [])
        begin.assert_not_called()


class TestOperadoraRegistry(TestOperadoraWrapperBase):
    """get_operadora_scrapers: uma instancia por operadora com trechos — as
    de cobertura ficam fora por design (a ponte p/ o wiring do R2)."""

    def test_registry_has_only_segment_operadoras(self):
        registry = dict(get_operadora_scrapers())
        self.assertEqual(set(registry), {"expresso_do_sul", "viacao_1001", "cometa", "guaira"})
        for slug, scraper in registry.items():
            self.assertIsInstance(scraper, OperadoraScraper)
            self.assertEqual(scraper.source_name, slug)
        self.assertNotIn("aguia_branca", registry)

    def test_registry_scrapers_are_fresh_instances(self):
        self.assertIsNot(get_operadora_scrapers()[0][1], get_operadora_scrapers()[0][1])


if __name__ == "__main__":
    unittest.main()
