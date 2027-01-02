"""BFF direta do BlaBlaCar BR — hermetic, zero rede/browser.

Descoberta (2027-01): a página SSR da busca embute a resposta crua do
``/trip/search/v9`` em ``window["__INFRASTRUCTURE__cache"]`` — o caller
``blablacar_bff`` faz o ``GET`` com curl_cffi (warm-up p/ o anti-bot
DataDome) e extrai o payload. Cobre o fluxo completo com a fixture real
(``tests/fixtures/blablacar_bff_search.json``):

- ``_extract_infrastructure_cache`` / ``_extract_blablacar_bff``: HTML -> payload;
- ``parse_blablacar_bff``: payload -> trechos (preço tokenizado, dayDelta,
  empresa, booking URL, dedupe, HIGHLIGHTED + TRIP);
- orquestração em ``BlaBlaCarScraper._search_sync``: BFF ok -> sem browser;
  BFF falhou -> Camoufox (caminho atual intacto).
"""
import copy
import json
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.core.models import City, TripSegment
from src.scrapers.blablacar import BlaBlaCarScraper
from src.scrapers.blablacar_bff import (
    fetch_blablacar_bff,
    parse_blablacar_bff,
    _extract_blablacar_bff,
    _parse_tokenized_price,
    shape_fingerprint,
)
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch
from tests.camoufox_mocks import FakeSession, mock_camoufox

_FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "blablacar_bff_search.json")
    .read_text(encoding="utf-8")
)

# 7 HIGHLIGHTED + 5 TRIP (o TRIP sem preço é pulado) = 12
_EXPECTED_SEGMENTS = 12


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
    )


ORIGIN = make_city("São Paulo", "SP")
DESTINATION = make_city("Rio de Janeiro", "RJ")
TRAVEL_DATE = date(2027, 1, 8)


def _wrap_html(payload: dict) -> str:
    """HTML mínimo no formato do SSR real (cache embutida + web-storage)."""
    return (
        "<html><head></head><body>"
        f'<script>window["__INFRASTRUCTURE__cache"]='
        f'{{"/trip/search/v9?%7B%7D":{{"value":{json.dumps(payload)},'
        '"expiresAt":999}}}};'
        'window["__INFRASTRUCTURE__web-storage"]={};'
        "</script></body></html>"
    )


class TestExtractInfrastructureCache(unittest.TestCase):
    """Extrair a cache embutida do HTML SSR."""

    def test_extracts_payload(self):
        html = _wrap_html(_FIXTURE)
        payload = _extract_blablacar_bff(html)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["searchUUID"], _FIXTURE["searchUUID"])
        self.assertEqual(len(payload["resultsContent"]["searchItems"]), 8)

    def test_missing_cache_returns_none(self):
        self.assertIsNone(_extract_blablacar_bff("<html><body>sem cache</body></html>"))
        self.assertIsNone(_extract_blablacar_bff(""))

    def test_tolerates_js_undefined(self):
        """O blob real é JS (permite undefined) — normaliza p/ JSON."""
        html = (
            '<script>window["__INFRASTRUCTURE__cache"]={"k":{"value":'
            f'{json.dumps({"resultsContent": {"searchItems": []}})},'
            '"expiresAt":undefined}};</script>'
        )
        payload = _extract_blablacar_bff(html)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["resultsContent"], {"searchItems": []})

    def test_no_results_content_returns_none(self):
        payload = {"searchUUID": "x", "resultsContent": None}
        self.assertIsNone(_extract_blablacar_bff(_wrap_html(payload)))


class TestParseBlablacarBff(unittest.TestCase):
    """payload v9 -> trechos (fixture real)."""

    def setUp(self):
        self.origin = ORIGIN
        self.destination = DESTINATION
        self.travel_date = TRAVEL_DATE

    def test_parse_produces_expected_segments(self):
        trips = parse_blablacar_bff(_FIXTURE, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), _EXPECTED_SEGMENTS)
        for t in trips:
            self.assertEqual(t.source, "blablacar")
            self.assertEqual(t.origin_city.name, "São Paulo")
            self.assertEqual(t.destination_city.name, "Rio de Janeiro")

    def test_overnight_roll_to_next_day(self):
        trips = parse_blablacar_bff(_FIXTURE, self.origin, self.destination, self.travel_date)
        overnight = next(
            t for t in trips if t.departure.strftime("%d/%m %H:%M") == "08/01 23:59"
        )
        self.assertEqual(overnight.arrival.strftime("%d/%m %H:%M"), "09/01 09:00")
        # HIGHLIGHTED com dayDelta={"label":"+1"}
        via_diamond = next(
            t for t in trips if t.departure.strftime("%H:%M") == "21:00"
        )
        self.assertEqual(via_diamond.arrival.strftime("%d/%m %H:%M"), "09/01 05:20")
        self.assertEqual(via_diamond.price_brl, 145.9)

    def test_price_from_tokens(self):
        trips = parse_blablacar_bff(_FIXTURE, self.origin, self.destination, self.travel_date)
        self.assertIn(179.91, [t.price_brl for t in trips])
        self.assertIn(399.99, [t.price_brl for t in trips])

    def test_tokenized_price_thousands_separator(self):
        """Preço BRL >= R$ 1.000 traz separador de milhar no token INTEGER."""
        self.assertEqual(
            _parse_tokenized_price(
                {"tokenizedPrice": [{"value": "R$ "}, {"value": "1.234"}, {"value": ",56"}]}
            ),
            1234.56,
        )
        self.assertEqual(
            _parse_tokenized_price(
                {"tokenizedPrice": [{"value": "R$ "}, {"value": "12.345"}, {"value": ",67"}]}
            ),
            12345.67,
        )
        # Sem separador (preço < R$ 1.000): comportamento anterior
        self.assertEqual(
            _parse_tokenized_price(
                {"tokenizedPrice": [{"value": "R$ "}, {"value": "179"}, {"value": ",91"}]}
            ),
            179.91,
        )
        # Sem separador, 4 dígitos inteiros (outros formatos de token)
        self.assertEqual(
            _parse_tokenized_price(
                {"tokenizedPrice": [{"value": "R$ "}, {"value": "1234"}, {"value": ",56"}]}
            ),
            1234.56,
        )

    def test_company_and_type(self):
        trips = parse_blablacar_bff(_FIXTURE, self.origin, self.destination, self.travel_date)
        companies = {t.bus_company for t in trips}
        self.assertIn("AGUIA BRANCA", companies)
        self.assertIn("NOVA ITAPEMIRIM", companies)
        leito = next(t for t in trips if t.bus_type == "Leito")
        self.assertEqual(leito.price_brl, 179.91)

    def test_booking_url_built_from_multimodal(self):
        trips = parse_blablacar_bff(_FIXTURE, self.origin, self.destination, self.travel_date)
        for t in trips:
            self.assertIsNotNone(t.booking_url)
            self.assertIn("/trip?source=PRO_PARTNER&id=", t.booking_url)
            self.assertIn("search_uuid=", t.booking_url)

    def test_fallback_booking_url_when_multimodal_missing(self):
        data = json.loads(json.dumps(_FIXTURE))  # deep copy
        # tira o multimodalId de todos os TRIP p/ forçar o fallback
        for item in data["resultsContent"]["searchItems"]:
            if item.get("type") == "TRIP":
                item["multimodalId"] = None
            elif item.get("type") == "HIGHLIGHTED_TRIPS":
                for trip in item["trips"]:
                    dt = trip.get("detailedTrip", {})
                    dt["multimodalId"] = None
        trips = parse_blablacar_bff(
            data, self.origin, self.destination, self.travel_date,
            booking_url="https://www.blablacar.com.br/search?fallback=1",
        )
        for t in trips:
            self.assertEqual(t.booking_url, "https://www.blablacar.com.br/search?fallback=1")

    def test_empty_payload(self):
        self.assertEqual(parse_blablacar_bff({}, self.origin, self.destination, self.travel_date), [])


class TestBlablacarAdditiveFields(unittest.TestCase):
    """T3: amenities/terminal/original_price_brl já pagos pela BFF (fixture real)."""

    def setUp(self):
        self.origin = ORIGIN
        self.destination = DESTINATION
        self.travel_date = TRAVEL_DATE

    def test_amenities_labels_from_travel_details(self):
        trips = parse_blablacar_bff(_FIXTURE, self.origin, self.destination, self.travel_date)
        self.assertTrue(all("E-ticket" in t.amenities for t in trips))
        with_usb = [t for t in trips if "Tomadas USB" in t.amenities]
        self.assertTrue(with_usb)
        # código SEM label não vira string vazia
        self.assertTrue(all(a for a in trips[0].amenities))

    def test_terminal_is_departure_secondary_location(self):
        trips = parse_blablacar_bff(_FIXTURE, self.origin, self.destination, self.travel_date)
        by_dep = {t.departure.strftime("%H:%M"): t for t in trips}
        self.assertEqual(by_dep["21:00"].terminal, "Barra Funda")
        self.assertEqual(by_dep["10:00"].terminal, "Rodoviária do Tietê")

    def test_original_price_brl_with_discount(self):
        trips = parse_blablacar_bff(_FIXTURE, self.origin, self.destination, self.travel_date)
        # 00:05 tem DOIS trechos (179.91 e 199.9) — casa por preço + hora
        seg = next(t for t in trips
                   if t.price_brl == 179.91 and t.departure.strftime("%H:%M") == "00:05")
        self.assertEqual(seg.original_price_brl, 283.95)  # -37% (tokenizedOriginalPrice)
        for t in trips:
            if t.original_price_brl is not None:
                self.assertGreater(t.original_price_brl, t.price_brl)

    def test_original_price_none_without_discount(self):
        trips = parse_blablacar_bff(_FIXTURE, self.origin, self.destination, self.travel_date)
        by_dep = {t.departure.strftime("%H:%M"): t for t in trips}
        self.assertIsNone(by_dep["21:00"].original_price_brl)  # sem price.discount na fixture


class TestBlablacarShapeFingerprint(unittest.TestCase):
    """T1 (consumo): hash estável do shape do v9 — stable, chaves de topo
    novas/ausentes quebram o hash."""

    def test_same_payload_same_hash(self):
        h1 = shape_fingerprint(_FIXTURE)
        h2 = shape_fingerprint(copy.deepcopy(_FIXTURE))
        self.assertEqual(h1, h2)
        self.assertRegex(h1, r"^[0-9a-f]{64}$")

    def test_new_top_key_changes_hash(self):
        base = shape_fingerprint(_FIXTURE)
        mutated = copy.deepcopy(_FIXTURE)
        mutated["experiments"] = {}
        self.assertNotEqual(shape_fingerprint(mutated), base)

    def test_missing_top_key_changes_hash(self):
        base = shape_fingerprint(_FIXTURE)
        mutated = copy.deepcopy(_FIXTURE)
        del mutated["searchFlowUUID"]
        self.assertNotEqual(shape_fingerprint(mutated), base)

    def test_trip_shape_change_changes_hash(self):
        base = shape_fingerprint(_FIXTURE)
        mutated = copy.deepcopy(_FIXTURE)
        for item in mutated["resultsContent"]["searchItems"]:
            if item.get("type") == "HIGHLIGHTED_TRIPS":
                item["trips"][0]["detailedTrip"]["travelDetails"]["newField"] = 1
                break
        self.assertNotEqual(shape_fingerprint(mutated), base)


class TestFetchBlablacarBff(unittest.TestCase):
    """fetch_blablacar_bff: HTTP mockado (curl_cffi)."""

    def setUp(self):
        self.origin = ORIGIN
        self.destination = DESTINATION
        self.travel_date = TRAVEL_DATE

    def test_success_returns_payload(self):
        html = _wrap_html(_FIXTURE)
        resp = MagicMock()
        resp.status_code = 200
        resp.text = html
        with patch("src.scrapers.blablacar_bff.requests.Session") as mock_session:
            sess = mock_session.return_value
            sess.get.return_value = resp
            data = fetch_blablacar_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNotNone(data)
        self.assertEqual(data["searchUUID"], _FIXTURE["searchUUID"])
        # warm-up (home) + busca = 2 GET
        self.assertEqual(sess.get.call_count, 2)

    def test_403_returns_none(self):
        resp403 = MagicMock(status_code=403, text="<challenge>")
        with patch("src.scrapers.blablacar_bff.requests.Session") as mock_session:
            sess = mock_session.return_value
            sess.get.return_value = resp403
            data = fetch_blablacar_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNone(data)

    def test_403_reuses_session_and_warmups_once(self):
        """Item 7: 1 único warm-up por busca — a sessão (cookies DataDome)
        persiste e as 2 tentativas de busca reutilizam o MESMO session; a
        home NÃO é re-aberta na 2ª tentativa."""
        resp403 = MagicMock(status_code=403, text="<challenge>")
        with patch("src.scrapers.blablacar_bff.requests.Session") as mock_session:
            sess = mock_session.return_value
            sess.get.return_value = resp403
            data = fetch_blablacar_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNone(data)
        # 1 sessão única (antes era 1 por tentativa)
        mock_session.assert_called_once()
        urls = [c.args[0] for c in sess.get.call_args_list]
        warmups = [u for u in urls if u == "https://www.blablacar.com.br/"]
        self.assertEqual(len(warmups), 1, "1 único warm-up p/ as 2 tentativas")
        # 1 warm-up + 2 buscas = 3 GETs (antes 4)
        self.assertEqual(len(urls), 3)

    def test_success_reuses_warmup_cookies_in_same_session(self):
        """Item 7: na 2ª tentativa a sessão quente (cookies da 1ª) é
        reutilizada — mesmo objeto de sessão nas duas buscas."""
        warmup = MagicMock(status_code=200, text="<home>")
        first = MagicMock(status_code=403, text="<challenge>")
        second = MagicMock(status_code=200, text=_wrap_html(_FIXTURE))
        with patch("src.scrapers.blablacar_bff.requests.Session") as mock_session:
            sess = mock_session.return_value
            sess.get.side_effect = [warmup, first, second]  # warmup + busca1 403 + busca2 200
            data = fetch_blablacar_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNotNone(data)
        mock_session.assert_called_once()  # 1 sessão p/ as 2 tentativas
        self.assertEqual(sess.get.call_count, 3)  # 1 warm-up + 2 buscas


    def test_200_without_cache_returns_none(self):
        resp = MagicMock(status_code=200, text="<html>sem cache</html>")
        with patch("src.scrapers.blablacar_bff.requests.Session") as mock_session:
            sess = mock_session.return_value
            sess.get.return_value = resp
            data = fetch_blablacar_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNone(data)

    def test_proxies_forwarded(self):
        resp = MagicMock(status_code=200, text=_wrap_html(_FIXTURE))
        with patch("src.scrapers.blablacar_bff.requests.Session") as mock_session:
            sess = mock_session.return_value
            sess.get.return_value = resp
            fetch_blablacar_bff(
                self.origin, self.destination, self.travel_date,
                proxies={"http": "http://1.2.3.4:8080", "https": "http://1.2.3.4:8080"},
            )
            # ambos os GET (warm-up + busca) com proxy
            for call in sess.get.call_args_list:
                self.assertIn("proxies", call.kwargs)

    def test_network_error_returns_none(self):
        with patch("src.scrapers.blablacar_bff.requests.Session") as mock_session:
            mock_session.return_value.get.side_effect = ConnectionError("falhou")
            data = fetch_blablacar_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNone(data)


class TestBlaBlaCarBffOrchestration(unittest.TestCase):
    """_search_sync: BFF 1ª -> browser só quando a BFF não entrega trechos."""

    def setUp(self):
        self.scraper = BlaBlaCarScraper()
        self.origin = ORIGIN
        self.destination = DESTINATION
        self.travel_date = TRAVEL_DATE

    def _results_html(self) -> str:
        return """
        <html><article data-testid="e2e-srp-card">
            <p data-testid="e2e-itinerary-departure-time">01:30</p>
            <p data-testid="e2e-itinerary-arrival-time">09:25</p>
            <span data-testid="e2e-tripcard-price-price-value">R$ 99,52</span>
        </article></html>"""

    def test_bff_ok_returns_without_browser(self):
        session = FakeSession()
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.blablacar.fetch_blablacar_bff", return_value=_FIXTURE) as bff, \
             patch("src.scrapers.blablacar.parse_blablacar_bff") as parser, \
             patch("src.scrapers.blablacar.Camoufox") as camoufox:
            parser.return_value = [
                TripSegment(
                    origin_city=self.origin, destination_city=self.destination,
                    departure=datetime(2027, 1, 8, 1, 30),
                    arrival=datetime(2027, 1, 8, 9, 25),
                    price_brl=99.52, bus_company="X", source="blablacar",
                )
            ]
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(bff.call_count, 1)
        camoufox.assert_not_called()
        self.assertEqual(len(session.reports), 1)
        self.assertFalse(session.reports[0].get("zero_results", False))

    def test_bff_failure_falls_back_to_browser(self):
        session = FakeSession()
        fox, _browser, _context, _page = mock_camoufox(page_html=self._results_html())
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.blablacar.fetch_blablacar_bff", return_value=None) as bff, \
             patch("src.scrapers.blablacar.parse_blablacar_bff"), \
             patch("src.scrapers.blablacar.Camoufox", return_value=fox) as camoufox, \
             patch("src.scrapers.blablacar.detect_challenge", return_value=False), \
             patch("src.scrapers.blablacar.try_solve_challenge", return_value=False), \
             patch("src.scrapers.blablacar.human_delay_ms", return_value=0):
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].price_brl, 99.52)
        self.assertEqual(bff.call_count, 1)
        camoufox.assert_called_once()

    def test_bff_data_but_unparseable_falls_back_to_browser(self):
        session = FakeSession()
        fox, _browser, _context, _page = mock_camoufox(page_html=self._results_html())
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.blablacar.fetch_blablacar_bff", return_value={"resultsContent": None}), \
             patch("src.scrapers.blablacar.parse_blablacar_bff", return_value=[]), \
             patch("src.scrapers.blablacar.Camoufox", return_value=fox), \
             patch("src.scrapers.blablacar.detect_challenge", return_value=False), \
             patch("src.scrapers.blablacar.try_solve_challenge", return_value=False), \
             patch("src.scrapers.blablacar.human_delay_ms", return_value=0):
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].source, "blablacar")

    def test_bff_drift_recorded_on_unparseable_payload(self):
        """T1: BFF SSR respondeu mas o parse deu zero -> evento bff_drift no
        audit (shape_hash + missing_keys); o browser assume e reporta
        path='browser' (T2)."""
        import tempfile

        import src.scrapers.stealth.audit as audit_mod
        from src.scrapers.stealth.audit import RotationAudit

        session = FakeSession()
        fox, _browser, _context, _page = mock_camoufox(page_html=self._results_html())
        drift_payload = {"foo": 1}  # sem "resultsContent" -> parser zera
        with tempfile.TemporaryDirectory() as tmp:
            aud = RotationAudit(path=f"{tmp}/ev.jsonl")
            with patch.object(_stealth_orch, "begin_search", return_value=session), \
                 patch.object(_stealth_orch, "retry_direct", return_value=None), \
                 patch("src.scrapers.blablacar.fetch_blablacar_bff", return_value=drift_payload), \
                 patch("src.scrapers.blablacar.parse_blablacar_bff", return_value=[]), \
                 patch("src.scrapers.blablacar.Camoufox", return_value=fox), \
                 patch("src.scrapers.blablacar.detect_challenge", return_value=False), \
                 patch("src.scrapers.blablacar.try_solve_challenge", return_value=False), \
                 patch("src.scrapers.blablacar.human_delay_ms", return_value=0), \
                 patch.object(audit_mod, "audit", aud):
                trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
            drift = [e for e in aud.tail(10) if e["event"] == "bff_drift"]
        self.assertEqual(len(trips), 1)
        self.assertEqual(len(drift), 1)
        self.assertEqual(drift[0]["source"], "blablacar")
        self.assertEqual(drift[0]["missing_keys"], ["resultsContent"])
        self.assertEqual(drift[0]["shape_hash"], shape_fingerprint(drift_payload))
        self.assertEqual(session.reports[-1].get("path"), "browser")


if __name__ == "__main__":
    unittest.main()
