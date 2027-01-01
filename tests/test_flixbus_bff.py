"""BFF direta do FlixBus (global.api.flixbus.com) — hermetic, zero rede/browser.

Cobre o fluxo completo com o payload amostra capturado em descoberta
(2027-01: GET /search/service/v4/search, SP -> Rio, 08.01.2027, BRL):

- ``parse_flixbus_bff``: fixture JSON -> trechos (preço c/ sem taxa da
  plataforma, dedupe, fallback de empresa);
- ``resolve_flixbus_city_id`` / ``fetch_flixbus_bff``: HTTP mockado
  (autocomplete + v4/search), com e sem falha;
- orquestração em ``FlixBusScraper._search_sync``: BFF ok -> sem browser;
  BFF falhou -> Camoufox (caminho atual intacto).
"""
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from src.core.models import City
from src.scrapers.flixbus import FlixBusScraper
from src.scrapers.flixbus_bff import (
    fetch_flixbus_bff,
    parse_flixbus_bff,
    resolve_flixbus_city_id,
)
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch
from tests.camoufox_mocks import FakeSession, mock_camoufox

_FLIXBR_UUID = "af4f8ad0-0d75-4925-9f64-fff8bb0e2e62"
_RIO_UUID = "9b87f1a2-cb85-49ab-93e5-b6456bc9f85c"

# Payload amostra real do GET /search/service/v4/search (descoberta 2027-01),
# enxuto: 2 resultados únicos + 1 duplicado (dedupe) + 1 sem preço.
FLIXBUS_BFF_SAMPLE = {
    "response_uuid": "test-uuid",
    "trips": [
        {
            "departure_city_id": _FLIXBR_UUID,
            "arrival_city_id": _RIO_UUID,
            "date": "2027-01-08T00:00:00-03:00",
            "means_of_transport": ["bus"],
            "results": {
                "direct:r1:e1:a1": {
                    "uid": "direct:r1:e1:a1",
                    "status": "available",
                    "transfer_type": "Direto",
                    "departure": {"date": "2027-01-08T19:40:00-03:00", "city_id": _FLIXBR_UUID, "station_id": "e1"},
                    "arrival": {"date": "2027-01-09T03:25:00-03:00", "city_id": _RIO_UUID, "station_id": "a1"},
                    "price": {"total": 112.99, "original": 112.99, "average": 112.99,
                              "total_with_platform_fee": 123.98, "average_with_platform_fee": 123.98},
                    "legs": [{"operator_id": "flixbr", "brand_id": None, "sub_brand_id": None}],
                },
                "direct:r1:e1:a2": {
                    "uid": "direct:r1:e1:a2",
                    "status": "available",
                    "transfer_type": "Direto",
                    "departure": {"date": "2027-01-08T06:50:00-03:00", "city_id": _FLIXBR_UUID, "station_id": "e1"},
                    "arrival": {"date": "2027-01-08T09:20:00-03:00", "city_id": _RIO_UUID, "station_id": "a2"},
                    "price": {"total": 99.9, "original": 99.9, "average": 99.9,
                              "total_with_platform_fee": 110.89, "average_with_platform_fee": 110.89},
                    "legs": [{"operator_id": "flixbr", "brand_id": None, "sub_brand_id": None}],
                },
                # mesmo (empresa, horários, preço) -> dedupe
                "direct:r1:e1:a3": {
                    "uid": "direct:r1:e1:a3",
                    "status": "available",
                    "departure": {"date": "2027-01-08T19:40:00-03:00", "city_id": _FLIXBR_UUID, "station_id": "e1"},
                    "arrival": {"date": "2027-01-09T03:25:00-03:00", "city_id": _RIO_UUID, "station_id": "a1"},
                    "price": {"total": 112.99, "original": 112.99, "average": 112.99,
                              "total_with_platform_fee": 123.98, "average_with_platform_fee": 123.98},
                    "legs": [{"operator_id": "flixbr", "brand_id": None, "sub_brand_id": None}],
                },
                # status diferente de "available" -> ignorado
                "direct:r1:e2:a2": {
                    "uid": "direct:r1:e2:a2",
                    "status": "sold_out",
                    "departure": {"date": "2027-01-08T10:00:00-03:00", "city_id": _FLIXBR_UUID, "station_id": "e2"},
                    "arrival": {"date": "2027-01-08T13:00:00-03:00", "city_id": _RIO_UUID, "station_id": "a2"},
                    "price": {"total": 50.0, "total_with_platform_fee": 60.99},
                    "legs": [{"operator_id": "flixbr"}],
                },
            },
        },
    ],
    "operators": {"flixbr": {"label": "FLIXBUS TRANSPORTE E TECNOLOGIA DO BRASIL LTDA.", "key": "flixbr", "id": "flixbr"}},
    "brands": {},
    "cities": {
        _FLIXBR_UUID: {"name": "São Paulo, SP", "slug": "sao-paulo-sp", "legacy_id": 49811, "id": _FLIXBR_UUID},
        _RIO_UUID: {"name": "Rio de Janeiro, RJ", "slug": "rio-de-janeiro-rj", "legacy_id": 49621, "id": _RIO_UUID},
    },
    "stations": {},
    "global_platform_fees": [{"fee_amount": "10.99", "ab_test_flag": None, "ab_test_flag_value": None}],
    "platform_fee_in_price_required": False,
}

AUTOCOMPLETE_SP = [
    {"score": 14.6, "country": "br", "name": "São Paulo, SP", "subdivision_code": "BR-SP",
     "legacy_id": 49811, "id": _FLIXBR_UUID, "is_flixbus_city": True},
    {"score": 3.0, "country": "pt", "name": "São Paulo, IL", "subdivision_code": "PT-04",
     "legacy_id": 99, "id": "other-uuid", "is_flixbus_city": True},
]


def make_city(name: str, state: str, slug: str | None = None) -> City:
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


def _http_response(status: int = 200, payload: object = None) -> MagicMock:
    import json as _json

    resp = MagicMock()
    resp.status_code = status
    resp.content = _json.dumps(payload).encode("utf-8") if payload is not None else b""
    return resp


class TestParseFlixBusBff(unittest.TestCase):
    """Parser do payload v4/search (fixture real)."""

    def setUp(self):
        self.origin = make_city("São Paulo", "SP", "sao-paulo-sp")
        self.destination = make_city("Rio de Janeiro", "RJ", "rio-de-janeiro-rj")
        self.travel_date = date(2027, 1, 8)

    def test_parse_sample_produces_segments(self):
        trips = parse_flixbus_bff(FLIXBUS_BFF_SAMPLE, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)
        by_price = sorted(trips, key=lambda t: t.price_brl)
        # taxa da plataforma incluída (platform_fee_in_price_required=false)
        self.assertEqual(by_price[0].price_brl, 110.89)
        self.assertEqual(by_price[1].price_brl, 123.98)
        self.assertEqual({t.bus_company for t in trips},
                         {"FLIXBUS TRANSPORTE E TECNOLOGIA DO BRASIL LTDA."})
        for t in trips:
            self.assertEqual(t.source, "flixbus")

    def test_times_are_naive_brt_overnight(self):
        trips = parse_flixbus_bff(FLIXBUS_BFF_SAMPLE, self.origin, self.destination, self.travel_date)
        overnight = next(t for t in trips if t.price_brl == 123.98)
        self.assertEqual(overnight.departure.strftime("%Y-%m-%d %H:%M"), "2027-01-08 19:40")
        self.assertEqual(overnight.arrival.strftime("%Y-%m-%d %H:%M"), "2027-01-09 03:25")
        self.assertIsNone(overnight.departure.tzinfo)

    def test_fee_in_price_uses_total(self):
        sample = {**FLIXBUS_BFF_SAMPLE, "platform_fee_in_price_required": True}
        trips = parse_flixbus_bff(sample, self.origin, self.destination, self.travel_date)
        self.assertEqual({t.price_brl for t in trips}, {112.99, 99.9})

    def test_empty_payload_returns_empty(self):
        self.assertEqual(parse_flixbus_bff({}, self.origin, self.destination, self.travel_date), [])
        self.assertEqual(parse_flixbus_bff({"trips": []}, self.origin, self.destination, self.travel_date), [])

    def test_operator_fallback_to_flixbus(self):
        sample = {**FLIXBUS_BFF_SAMPLE, "operators": {}}
        trips = parse_flixbus_bff(sample, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)
        self.assertEqual({t.bus_company for t in trips}, {"FlixBus"})


class TestResolveFlixBusCityId(unittest.TestCase):
    """Resolver slug->UUID via autocomplete (HTTP mockado) + cache de processo."""

    def setUp(self):
        import src.scrapers.flixbus_bff as mod

        mod._CITY_ID_CACHE.clear()

    def test_resolves_matching_state(self):
        with patch("src.scrapers.flixbus_bff._http_get",
                   return_value=_http_response(200, AUTOCOMPLETE_SP)):
            self.assertEqual(resolve_flixbus_city_id("São Paulo", "SP"), _FLIXBR_UUID)

    def test_unaccented_name_matches(self):
        with patch("src.scrapers.flixbus_bff._http_get",
                   return_value=_http_response(200, AUTOCOMPLETE_SP)):
            self.assertEqual(resolve_flixbus_city_id("Sao Paulo", "SP"), _FLIXBR_UUID)

    def test_unknown_city_returns_none_and_caches(self):
        with patch("src.scrapers.flixbus_bff._http_get",
                   return_value=_http_response(200, [])) as http:
            self.assertIsNone(resolve_flixbus_city_id("Cidade Fantasma", "ZZ"))
            self.assertIsNone(resolve_flixbus_city_id("Cidade Fantasma", "ZZ"))
            self.assertEqual(http.call_count, 1)  # 2ª chamada só no cache

    def test_http_failure_returns_none(self):
        with patch("src.scrapers.flixbus_bff._http_get",
                   return_value=_http_response(503)):
            self.assertIsNone(resolve_flixbus_city_id("São Paulo", "SP"))


class TestFetchFlixBusBff(unittest.TestCase):
    """Fetch do v4/search (autocomplete + busca, HTTP mockado)."""

    def setUp(self):
        import src.scrapers.flixbus_bff as mod

        mod._CITY_ID_CACHE.clear()
        self.origin = make_city("São Paulo", "SP", "sao-paulo-sp")
        self.destination = make_city("Rio de Janeiro", "RJ", "rio-de-janeiro-rj")
        self.travel_date = date(2027, 1, 8)

    def _patch_http(self, search_payload, search_status: int = 200,
                    autocomplete=True):
        def _route(url, params=None, proxies=None, timeout=30):
            if "autocomplete" in url:
                if not autocomplete:
                    return _http_response(200, [])
                q = (params or {}).get("q", "")
                if q.lower().startswith("rio"):
                    return _http_response(200, [{
                        "name": "Rio de Janeiro, RJ", "subdivision_code": "BR-RJ",
                        "legacy_id": 49621, "id": _RIO_UUID, "is_flixbus_city": True}])
                return _http_response(200, AUTOCOMPLETE_SP)
            return _http_response(search_status, search_payload)

        return patch("src.scrapers.flixbus_bff._http_get", side_effect=_route)

    def test_success_returns_payload(self):
        with self._patch_http(FLIXBUS_BFF_SAMPLE):
            data = fetch_flixbus_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNotNone(data)
        self.assertEqual(len(data["trips"]), 1)

    def test_search_error_returns_none(self):
        with self._patch_http({"code": 400, "message": "x"}, search_status=400):
            self.assertIsNone(fetch_flixbus_bff(self.origin, self.destination, self.travel_date))

    def test_missing_city_returns_none_without_search(self):
        with self._patch_http(FLIXBUS_BFF_SAMPLE, autocomplete=False) as http:
            self.assertIsNone(fetch_flixbus_bff(self.origin, self.destination, self.travel_date))
        urls = [c.args[0] for c in http.call_args_list]
        self.assertTrue(all("autocomplete" in u for u in urls))


class TestFlixBusBffOrchestration(unittest.TestCase):
    """_search_sync: BFF 1º -> browser só quando a BFF não entrega trechos."""

    def setUp(self):
        self.scraper = FlixBusScraper()
        self.origin = make_city("São Paulo", "SP", "sao-paulo-sp")
        self.destination = make_city("Rio de Janeiro", "RJ", "rio-de-janeiro-rj")
        self.travel_date = date(2027, 1, 8)
        import src.scrapers.flixbus_bff as mod

        mod._CITY_ID_CACHE.clear()

    def _results_html(self) -> str:
        return """
        <html><li data-e2e="search-result-item">
            <div data-e2e="search-result-departure-time"><time datetime="2027-01-08T06:50:00Z">06:50</time></div>
            <div data-e2e="search-result-arrival-time"><time datetime="2027-01-08T09:20:00Z">09:20</time></div>
            <span data-e2e="search-result-prices">R$ 144,99</span>
        </li></html>"""

    def test_bff_ok_returns_without_browser(self):
        """BFF ok -> trechos SEM abrir browser; sessão reportada como sucesso."""
        session = FakeSession()
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.flixbus.fetch_flixbus_bff", return_value=FLIXBUS_BFF_SAMPLE) as bff, \
             patch("src.scrapers.flixbus.Camoufox") as camoufox:
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)
        self.assertEqual(bff.call_count, 1)
        camoufox.assert_not_called()
        self.assertEqual(len(session.reports), 1)
        self.assertFalse(session.reports[0].get("zero_results", False))
        for t in trips:
            self.assertIsNotNone(t.booking_url)
            self.assertIn("departureCity=sao-paulo-sp", t.booking_url)

    def test_bff_failure_falls_back_to_browser(self):
        """BFF None -> Camoufox (caminho atual) entrega os trechos do HTML."""
        session = FakeSession()
        fox, _browser, _context, _page = mock_camoufox(page_html=self._results_html())
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.flixbus.fetch_flixbus_bff", return_value=None) as bff, \
             patch("src.scrapers.flixbus.Camoufox", return_value=fox) as camoufox, \
             patch("src.scrapers.flixbus.simulate_human_activity"), \
             patch("src.scrapers.flixbus.human_delay_ms", return_value=0), \
             patch("src.scrapers.flixbus.detect_challenge", return_value=False), \
             patch("src.scrapers.flixbus.try_solve_challenge", return_value=False):
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].price_brl, 144.99)
        self.assertEqual(bff.call_count, 1)
        camoufox.assert_called_once()

    def test_bff_data_but_unparseable_falls_back_to_browser(self):
        """BFF respondeu mas o parse deu zero -> browser assume (padrão ClickBus)."""
        session = FakeSession()
        fox, _browser, _context, _page = mock_camoufox(page_html=self._results_html())
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.flixbus.fetch_flixbus_bff", return_value={"trips": []}), \
             patch("src.scrapers.flixbus.Camoufox", return_value=fox), \
             patch("src.scrapers.flixbus.simulate_human_activity"), \
             patch("src.scrapers.flixbus.human_delay_ms", return_value=0), \
             patch("src.scrapers.flixbus.detect_challenge", return_value=False), \
             patch("src.scrapers.flixbus.try_solve_challenge", return_value=False):
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].source, "flixbus")

    def test_bff_gets_session_proxies(self):
        """A saída do par (proxy) é repassada à BFF — mesma coerência do ClickBus."""
        session = FakeSession()
        captured: dict = {}

        def _fake_fetch(origin, destination, travel_date, proxies=None):
            captured["proxies"] = proxies
            return FLIXBUS_BFF_SAMPLE

        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.flixbus.fetch_flixbus_bff", side_effect=_fake_fetch), \
             patch("src.scrapers.flixbus.Camoufox"):
            self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(captured["proxies"], session.proxies)


if __name__ == "__main__":
    unittest.main()
