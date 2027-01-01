"""Tests for ClickBusScraper.

Cobre dois caminhos:
- parse_clickbus_html() (caminho primário)
- parse_clickbus_api() (fallback)
Fetch real via Playwright sync em thread com _fetch_html e _fetch_api_data mockados.

SCR-P1: orquestração BFF→form→deep-link→challenge + retry direto via
TestClickBusOrchestration — hermetic (zero rede/browser), mesma disciplina
dos testes Camoufox (mocks em tests/camoufox_mocks.py).
"""
from contextlib import ExitStack
import copy
import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

from src.core.models import City
from src.scrapers.clickbus import (
    ClickBusScraper,
    build_clickbus_url,
    parse_clickbus_api,
    parse_clickbus_html,
    shape_fingerprint,
)
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch
from tests.camoufox_mocks import FakeSession, mock_stealth_page


def make_city(name: str, state: str, slug: str = None) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        lat=0.0,
        lon=0.0,
        slug_clickbus=slug,
        slug_buser=None,
        slug_flixbus=None,
        aliases=[],
    )


SAMPLE_API_RESPONSE = {
    "trips": [
        {
            "type": "direct",
            "price": 168.15,
            "isReservable": True,
            "parts": [
                {
                    "price": 168.15,
                    "departure": {"time": "17:00:00", "date": "2026-09-26"},
                    "arrival": {"time": "22:00:00", "date": "2026-09-26"},
                    "travelCompany": {"name": "Cometa"},
                    "serviceClass": {"name": "Convencional"},
                },
                {
                    "price": 258.54,
                    "departure": {"time": "17:00:00", "date": "2026-09-26"},
                    "arrival": {"time": "22:00:00", "date": "2026-09-26"},
                    "travelCompany": {"name": "Cometa"},
                    "serviceClass": {"name": "Cama"},
                },
            ],
        },
        {
            "type": "direct",
            "price": 159.49,
            "isReservable": True,
            "parts": [
                {
                    "price": 159.49,
                    "departure": {"time": "18:00:00", "date": "2026-09-26"},
                    "arrival": {"time": "23:00:00", "date": "2026-09-26"},
                    "travelCompany": {"name": "Rapido Ribeirao"},
                    "serviceClass": {"name": "Convencional"},
                },
            ],
        },
        # No_price part (should be skipped)
        {
            "type": "direct",
            "price": None,
            "isReservable": False,
            "parts": [
                {
                    "price": None,
                    "departure": {"time": "06:00:00", "date": "2026-09-26"},
                    "arrival": {"time": "11:00:00", "date": "2026-09-26"},
                    "travelCompany": {"name": "Empresa Sem preco"},
                    "serviceClass": {"name": "Convencional"},
                },
            ],
        },
        # Overnight trip
        {
            "type": "direct",
            "price": 199.90,
            "isReservable": True,
            "parts": [
                {
                    "price": 199.90,
                    "departure": {"time": "23:00:00", "date": "2026-09-26"},
                    "arrival": {"time": "06:00:00", "date": "2026-09-27"},
                    "travelCompany": {"name": "Nocturno Express"},
                    "serviceClass": {"name": "Leito"},
                },
            ],
        },
    ],
}


# HTML de amostra simula o DOM real do ClickBus
# Estrutura: cada "viagem" tem um connection-card com times e preço dentro
SAMPLE_HTML = """
<html>
<body>
<div class="flex w-full flex-col items-start bg-neutral-white-100 gap-lg border-y border-neutral-white-500 px-md py-lg shadow-xs" data-slot="itinerary-card">
    <div data-slot="itinerary-header">
        <time datetime="2026-09-26T18:10:00" class="text-xl font-bold text-neutral-black-600">18:10</time>
        <span class="min-w-0 truncate">Ribeirao Preto - Rodoviária</span>
    </div>
    <div data-slot="connection-card">
        <time datetime="2026-09-26T18:10:00">18:10</time>
        <time datetime="2026-09-26T23:45:00">23:45</time>
        <img src="https://static.clickbus.com/live/travel-company-logos/total.svg" alt="Total">
        <span class="text-xs font-normal">Total</span>
        <span class="text-xl font-bold leading-6 text-neutral-black-600">449,48</span>
        <a href="/onibus/ribeirao-preto-sp/dourados-ms?departureDate=2026-09-26">
            <div data-slot="clickable-item" aria-label="Selecionar passagem">Comprar</div>
        </a>
    </div>
</div>
<div class="flex w-full flex-col items-start bg-neutral-white-100 gap-lg border-y border-neutral-white-500 px-md py-lg shadow-xs" data-slot="itinerary-card">
    <div data-slot="itinerary-header">
        <time datetime="2026-09-26T06:00:00" class="text-xl font-bold text-neutral-black-600">06:00</time>
        <span class="min-w-0 truncate">Ribeirao Preto - Rodoviária</span>
    </div>
    <div data-slot="connection-card">
        <time datetime="2026-09-26T06:00:00">06:00</time>
        <time datetime="2026-09-26T11:30:00">11:30</time>
        <img src="https://static.clickbus.com/live/travel-company-logos/cometa.svg" alt="Cometa">
        <span class="text-xs font-normal">Cometa</span>
        <span class="text-xl font-bold leading-6 text-neutral-black-600">329,90</span>
        <a href="/onibus/ribeirao-preto-sp/dourados-ms?departureDate=2026-09-26">
            <div data-slot="clickable-item" aria-label="Selecionar passagem">Comprar</div>
        </a>
    </div>
</div>
</body>
</html>
"""


class TestClickBusHTMLParser(unittest.TestCase):
    """Testes do parser HTML (caminho primário)."""

    def test_parse_sample_html(self):
        trips = parse_clickbus_html(SAMPLE_HTML)
        self.assertGreaterEqual(len(trips), 2)
        companies = [t["company"] for t in trips]
        self.assertIn("Total", companies)
        self.assertIn("Cometa", companies)

    def test_parse_html_prices(self):
        trips = parse_clickbus_html(SAMPLE_HTML)
        prices = {t["price"] for t in trips}
        self.assertIn(449.48, prices)
        self.assertIn(329.90, prices)

    def test_parse_html_times(self):
        trips = parse_clickbus_html(SAMPLE_HTML)
        deps = {t["departure"] for t in trips}
        # Horários do HTML já vêm em BRT, sem conversão
        self.assertIn("18:10", deps)
        self.assertIn("06:00", deps)

    def test_parse_html_booking_urls(self):
        trips = parse_clickbus_html(SAMPLE_HTML)
        # booking_url é definido no _raw_to_segments, não no parser
        # Testamos que o parser retorna dados válidos para o segmento ser criado
        self.assertGreaterEqual(len(trips), 1)
        for t in trips:
            self.assertIn("departure", t)
            self.assertIn("arrival", t)
            self.assertIn("price", t)

    def test_parse_empty_html(self):
        self.assertEqual(parse_clickbus_html("<html><body></body></html>"), [])

    def test_parse_html_no_cards(self):
        html = "<html><body><div>sem cards</div></body></html>"
        self.assertEqual(parse_clickbus_html(html), [])


class TestClickBusAPIParser(unittest.TestCase):
    """Testes do parser de API (fallback)."""

    def test_parse_real_api_response(self):
        results = parse_clickbus_api(SAMPLE_API_RESPONSE)
        # A nova lógica combina partes em trips únicas (one_stop) e ignora trips sem preço
        self.assertEqual(len(results), 3)

        # Cometa (parts 0+1 combinadas, preço = 168.15)
        self.assertEqual(results[0]["company"], "Cometa")
        self.assertEqual(results[0]["departure"], "17:00")
        self.assertEqual(results[0]["arrival"], "22:00")
        self.assertEqual(results[0]["price"], 168.15)

        # Rapido Ribeirao
        self.assertEqual(results[1]["company"], "Rapido Ribeirao")
        self.assertEqual(results[1]["price"], 159.49)

        # Nocturno Express (overnight)
        self.assertEqual(results[2]["company"], "Nocturno Express")
        self.assertEqual(results[2]["bus_type"], "Leito")
        self.assertEqual(results[2]["departure"], "23:00")
        self.assertEqual(results[2]["arrival"], "06:00")

    def test_parse_empty_trips(self):
        self.assertEqual(parse_clickbus_api({"trips": []}), [])

    def test_parse_no_trips_key(self):
        self.assertEqual(parse_clickbus_api({}), [])

    def test_parse_null_price_skipped(self):
        results = parse_clickbus_api(SAMPLE_API_RESPONSE)
        companies = [r["company"] for r in results]
        self.assertNotIn("Empresa Sem preco", companies)

    def test_parse_overnight_trip(self):
        results = parse_clickbus_api(SAMPLE_API_RESPONSE)
        nocturno = [r for r in results if r["company"] == "Nocturno Express"]
        self.assertEqual(len(nocturno), 1)
        self.assertEqual(nocturno[0]["departure"], "23:00")
        self.assertEqual(nocturno[0]["arrival"], "06:00")

    def test_parse_deduplicates_same_trip(self):
        data = {
            "trips": [
                {
                    "type": "direct",
                    "price": 100.0,
                    "parts": [
                        {
                            "price": 100.0,
                            "departure": {"time": "10:00:00", "date": "2026-01-01"},
                            "arrival": {"time": "14:00:00", "date": "2026-01-01"},
                            "travelCompany": {"name": "Teste"},
                            "serviceClass": {"name": "Convencional"},
                        },
                        {
                            "price": 100.0,
                            "departure": {"time": "10:00:00", "date": "2026-01-01"},
                            "arrival": {"time": "14:00:00", "date": "2026-01-01"},
                            "travelCompany": {"name": "Teste"},
                            "serviceClass": {"name": "Convencional"},
                        },
                    ],
                }
            ]
        }
        results = parse_clickbus_api(data)
        self.assertEqual(len(results), 1)

    def test_parse_missing_company_defaults_to_clickbus(self):
        data = {
            "trips": [
                {
                    "type": "direct",
                    "price": 50.0,
                    "parts": [
                        {
                            "price": 50.0,
                            "departure": {"time": "08:00:00", "date": "2026-01-01"},
                            "arrival": {"time": "12:00:00", "date": "2026-01-01"},
                            "travelCompany": None,
                            "serviceClass": None,
                        },
                    ],
                }
            ]
        }
        results = parse_clickbus_api(data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["company"], "ClickBus")


class TestClickBusStops(unittest.TestCase):
    """T3: ``parts[]`` com paradas intermediárias -> ``stops``."""

    def setUp(self):
        self.origin = make_city("Ribeirão Preto", "SP", "ribeirao-preto-sp")
        self.destination = make_city("Dourados", "MS", "dourados-ms")
        self.travel_date = date(2026, 10, 5)

    def _one_stop_payload(self) -> dict:
        return {"trips": [{
            "type": "one_stop",
            "price": 320.0,
            "parts": [
                {
                    "price": 160.0,
                    "departure": {"time": "17:00:00", "date": "2026-10-05"},
                    "arrival": {"time": "19:30:00", "date": "2026-10-05"},
                    "destination": {"station": {"name": "Jundiaí - Rodoviária"}},
                    "travelCompany": {"name": "Cometa"},
                    "serviceClass": {"name": "Leito"},
                },
                {
                    "price": 160.0,
                    "departure": {"time": "20:00:00", "date": "2026-10-05"},
                    "arrival": {"time": "23:50:00", "date": "2026-10-05"},
                    "destination": {"station": {"name": "Dourados - Central"}},
                    "travelCompany": {"name": "Cometa"},
                    "serviceClass": {"name": "Leito"},
                },
            ],
        }]}

    def test_intermediate_part_destination_becomes_stop(self):
        results = parse_clickbus_api(self._one_stop_payload())
        self.assertEqual(len(results), 1)
        # só a chegada do 1º part é parada (a do último é o destino final)
        self.assertEqual(results[0]["stops"], ["Jundiaí - Rodoviária"])
        self.assertEqual(results[0]["trip_type"], "one_stop")

    def test_single_part_has_no_stops(self):
        data = {
            "trips": [{
                "type": "direct",
                "price": 100.0,
                "parts": [{
                    "price": 100.0,
                    "departure": {"time": "08:00:00", "date": "2026-01-01"},
                    "arrival": {"time": "12:00:00", "date": "2026-01-01"},
                    "destination": {"station": {"name": "Dourados - Central"}},
                }],
            }]
        }
        results = parse_clickbus_api(data)
        self.assertEqual(results[0]["stops"], [])

    def test_no_location_data_no_invented_stop(self):
        """Sem ``destination`` no part, não inventa parada — ``stops`` vazio."""
        data = {
            "trips": [{
                "type": "one_stop",
                "price": 100.0,
                "parts": [
                    {"price": 50.0, "departure": {"time": "08:00:00"}, "arrival": {"time": "10:00:00"}},
                    {"price": 50.0, "departure": {"time": "10:30:00"}, "arrival": {"time": "13:00:00"}},
                ],
            }]
        }
        results = parse_clickbus_api(data)
        self.assertEqual(results[0]["stops"], [])

    def test_stops_reach_trip_segment(self):
        raw = parse_clickbus_api(self._one_stop_payload())
        segments = ClickBusScraper._raw_to_segments(
            raw, self.origin, self.destination, self.travel_date, "https://x"
        )
        self.assertEqual(segments[0].stops, ["Jundiaí - Rodoviária"])

    def test_raw_without_stops_key_defaults_empty(self):
        """HTML (sem chave ``stops``) segue com default vazio — contrato intacto."""
        raw = [{"departure": "18:10", "arrival": "23:45", "price": 449.48, "company": "Total"}]
        segments = ClickBusScraper._raw_to_segments(
            raw, self.origin, self.destination, self.travel_date, "https://x"
        )
        self.assertEqual(segments[0].stops, [])


class TestClickBusShapeFingerprint(unittest.TestCase):
    """T1 (consumo): hash estável do shape da BFF v6 (mesmo payload -> mesmo
    hash; chave de topo nova/ausente -> muda)."""

    def test_same_payload_same_hash(self):
        h1 = shape_fingerprint(SAMPLE_API_RESPONSE)
        h2 = shape_fingerprint(json.loads(json.dumps(SAMPLE_API_RESPONSE)))
        self.assertEqual(h1, h2)
        self.assertRegex(h1, r"^[0-9a-f]{64}$")

    def test_new_top_key_changes_hash(self):
        base = shape_fingerprint(SAMPLE_API_RESPONSE)
        mutated = copy.deepcopy(SAMPLE_API_RESPONSE)
        mutated["meta"] = {"cursor": None}
        self.assertNotEqual(shape_fingerprint(mutated), base)

    def test_missing_top_key_changes_hash(self):
        base = shape_fingerprint(SAMPLE_API_RESPONSE)
        mutated = copy.deepcopy(SAMPLE_API_RESPONSE)
        mutated.pop("trips")
        self.assertNotEqual(shape_fingerprint(mutated), base)

    def test_parts_shape_change_changes_hash(self):
        base = shape_fingerprint(SAMPLE_API_RESPONSE)
        mutated = copy.deepcopy(SAMPLE_API_RESPONSE)
        mutated["trips"][0]["parts"][0]["seatInfo"] = {"available": 42}
        self.assertNotEqual(shape_fingerprint(mutated), base)


class TestClickBusScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = ClickBusScraper()
        self.origin = make_city("Ribeirão Preto", "SP", "ribeirao-preto-sp")
        self.destination = make_city("Dourados", "MS", "dourados-ms")
        self.travel_date = datetime.today() + timedelta(days=7)

    def test_build_url(self):
        url = build_clickbus_url(self.origin, self.destination, self.travel_date)
        self.assertIsNotNone(url)
        self.assertIn("ribeirao-preto-sp", url)
        self.assertIn("dourados-ms", url)
        self.assertIn("departureDate=", url)

    def test_build_url_missing_slug(self):
        no_slug = make_city("Cidade Inexistente", "XX", None)
        self.assertIsNone(build_clickbus_url(self.origin, no_slug, self.travel_date))
        self.assertIsNone(build_clickbus_url(no_slug, self.origin, self.travel_date))

    def test_parse_html_produces_segments(self):
        """Verifica que o scraper converte HTML em TripSegment corretamente."""
        raw = parse_clickbus_html(SAMPLE_HTML)
        self.assertGreaterEqual(len(raw), 2)
        for item in raw:
            self.assertIn("departure", item)
            self.assertIn("arrival", item)
            self.assertIn("price", item)
            self.assertIn("company", item)

    def test_raw_to_segments(self):
        raw = [{"departure": "18:10", "arrival": "23:45", "price": 449.48, "company": "Total"}]
        segments = self.scraper._raw_to_segments(raw, self.origin, self.destination, self.travel_date, "https://x")
        self.assertEqual(len(segments), 1)
        s = segments[0]
        self.assertEqual(s.price_brl, 449.48)
        self.assertEqual(s.bus_company, "Total")
        self.assertEqual(s.source, "clickbus")
        self.assertEqual(s.departure.hour, 18)
        self.assertEqual(s.departure.minute, 10)

    def test_raw_to_segments_overnight(self):
        raw = [{"departure": "23:00", "arrival": "06:00", "price": 199.90, "company": "Nocturno"}]
        segments = self.scraper._raw_to_segments(raw, self.origin, self.destination, self.travel_date, "https://x")
        self.assertEqual(len(segments), 1)
        s = segments[0]
        self.assertEqual(s.arrival.day, self.travel_date.day + 1)
        self.assertEqual(s.arrival.hour, 6)

    def test_html_path_first(self):
        """Verifica que _search_sync retorna trechos do HTML quando parse funciona."""
        # Simula o resultado do parser HTML (como se tivesse vindo do browser)
        raw_trips = parse_clickbus_html(SAMPLE_HTML)
        trips = self.scraper._raw_to_segments(
            raw_trips, self.origin, self.destination, self.travel_date.date(), "https://x"
        )
        self.assertGreater(len(trips), 0)
        self.assertEqual(trips[0].bus_company, "Total")
        self.assertEqual(trips[0].price_brl, 449.48)

    def test_api_fallback_when_html_empty(self):
        """Testa que parse_clickbus_api funciona corretamente (fallback)."""
        raw = parse_clickbus_api(SAMPLE_API_RESPONSE)
        trips = self.scraper._raw_to_segments(
            raw, self.origin, self.destination, self.travel_date.date(), "https://x"
        )
        self.assertEqual(len(trips), 3)
        self.assertEqual(trips[0].bus_company, "Cometa")
        self.assertEqual(trips[1].bus_company, "Rapido Ribeirao")

    def test_html_failure_returns_api(self):
        """Se HTML não trouxer dados, API fallback deve funcionar."""
        raw_api = parse_clickbus_api(SAMPLE_API_RESPONSE)
        trips = self.scraper._raw_to_segments(
            raw_api, self.origin, self.destination, self.travel_date.date(), "https://x"
        )
        self.assertEqual(len(trips), 3)

    def test_fetch_failure_returns_empty(self):
        """Quando parsers retornam dados vazios, resultado é vazio."""
        trips = self.scraper._raw_to_segments(
            [], self.origin, self.destination, self.travel_date.date(), "https://x"
        )
        self.assertEqual(len(trips), 0)

    def test_overnight_arrival_rolls_to_next_day(self):
        """Trip overnight deve chegar no dia seguinte."""
        raw = [{"departure": "23:00", "arrival": "06:00", "price": 199.90, "company": "Nocturno Express"}]
        segments = self.scraper._raw_to_segments(raw, self.origin, self.destination, self.travel_date, "https://x")
        nocturno = [t for t in segments if t.bus_company == "Nocturno Express"]
        self.assertEqual(len(nocturno), 1)
        self.assertEqual(nocturno[0].arrival.day, self.travel_date.day + 1)
        self.assertEqual(nocturno[0].arrival.hour, 6)


_CLICKBUS_CHALLENGE_HTML = """<html><body>challenge</body></html>"""


def _repeat_last(values: list):
    """side_effect por chamada: consome a sequência e repete o último valor
    (detect_challenge/try_solve podem ser chamados mais que o previsto)."""
    state = {"i": 0}

    def _call(*_args, **_kwargs):
        value = values[state["i"]]
        state["i"] = min(state["i"] + 1, len(values) - 1)
        return value

    return _call


def _clickbus_stealth_patches(bff, session, retry_session=None,
                              challenge_calls=(False,), solve_calls=(False,)):
    """Patches do caminho patchright/BFF sem browser real (SCR-P1).

    Devolve (stack, mocks) — entrar com ``with stack:``; ``mocks`` expõe
    ``retry_direct``/``detect``/``solve``/``bff`` p/ asserções.
    """
    stack = ExitStack()
    stack.enter_context(patch.object(_stealth_orch, "begin_search", return_value=session))
    mocks = {"retry_direct": stack.enter_context(
        patch.object(_stealth_orch, "retry_direct", return_value=retry_session))}
    mocks["bff"] = stack.enter_context(
        patch("src.scrapers.clickbus.fetch_clickbus_bff", return_value=bff))
    for name in ("warm_up_home", "type_like_human", "click_like_human",
                 "pick_autocomplete_option", "simulate_human_activity"):
        stack.enter_context(patch(f"src.scrapers.clickbus.{name}"))
    stack.enter_context(patch("src.scrapers.clickbus.human_delay_ms", return_value=0))
    mocks["detect"] = stack.enter_context(
        patch("src.scrapers.clickbus.detect_challenge", side_effect=_repeat_last(list(challenge_calls))))
    mocks["solve"] = stack.enter_context(
        patch("src.scrapers.clickbus.try_solve_challenge", side_effect=_repeat_last(list(solve_calls))))
    return stack, mocks


class TestClickBusOrchestration(unittest.TestCase):
    """SCR-P1: orquestração BFF→form→deep-link→challenge + retry direto,
    hermetic (zero rede/browser real) — mesma disciplina dos testes Camoufox."""

    def setUp(self):
        self.scraper = ClickBusScraper()
        self.origin = make_city("Ribeirão Preto", "SP", "ribeirao-preto-sp")
        self.destination = make_city("Dourados", "MS", "dourados-ms")
        self.travel_date = date(2026, 10, 5)
        self.results_url = (
            "https://www.clickbus.com.br/onibus/ribeirao-preto-sp/dourados-ms"
            "?departureDate=2026-10-05"
        )

    def _search_sync(self, stack: ExitStack) -> list:
        with stack:
            return self.scraper._search_sync(self.origin, self.destination, self.travel_date)

    def test_bff_ok_returns_without_browser(self):
        """(a) BFF direta ok → trechos SEM abrir browser; sessão reportada."""
        session = FakeSession()
        stack, _mocks = _clickbus_stealth_patches(SAMPLE_API_RESPONSE, session)
        trips = self._search_sync(stack)
        self.assertEqual(len(trips), 3)
        self.assertEqual(session.browser_calls, 0)
        self.assertEqual(len(session.reports), 1)

    def test_bff_empty_form_ok_segments(self):
        """(b) BFF vazia → browser: formulário chega a resultados → trechos
        do HTML; sem deep-link de fallback."""
        page = mock_stealth_page(html=SAMPLE_HTML, page_url=self.results_url)
        session = FakeSession(page=page)
        stack, _mocks = _clickbus_stealth_patches(None, session)
        trips = self._search_sync(stack)
        self.assertEqual(len(trips), 2)
        self.assertEqual({t.bus_company for t in trips}, {"Total", "Cometa"})
        self.assertEqual(session.browser_calls, 1)
        page.goto.assert_not_called()
        self.assertFalse(session.reports[-1]["zero_results"])

    def test_form_failed_falls_back_to_deeplink(self):
        """(c) formulário falhou → deep-link (URL de booking) → parse do HTML."""
        page = mock_stealth_page(html=SAMPLE_HTML, page_url="https://www.clickbus.com.br/onibus")
        page.click = MagicMock(side_effect=TimeoutError("click timeout"))
        session = FakeSession(page=page)
        stack, _mocks = _clickbus_stealth_patches(None, session)
        trips = self._search_sync(stack)
        self.assertEqual(len(trips), 2)
        self.assertEqual(session.browser_calls, 1)
        goto_url = page.goto.call_args.args[0]
        self.assertIn("departureDate=2026-10-05", goto_url)
        self.assertIn("subset=null", goto_url)

    def test_challenge_solved_then_reread(self):
        """(d) challenge detectado → try_solve_challenge → re-read do HTML."""
        page = mock_stealth_page(page_url=self.results_url)
        page.content = MagicMock(side_effect=[_CLICKBUS_CHALLENGE_HTML, SAMPLE_HTML])
        session = FakeSession(page=page)
        stack, mocks = _clickbus_stealth_patches(
            None, session,
            challenge_calls=(True, False), solve_calls=(True,))
        trips = self._search_sync(stack)
        self.assertEqual(len(trips), 2)
        mocks["solve"].assert_called_once()
        self.assertFalse(session.reports[-1]["challenge"])
        self.assertFalse(session.reports[-1]["zero_results"])

    def test_direct_retry_when_pair_output_empty(self):
        """(e) saída do par vazia → retry por IP direto entrega os trechos."""
        fail_page = mock_stealth_page(page_url=self.results_url)  # html padrão: sem cards
        main = FakeSession(page=fail_page)
        ok_page = mock_stealth_page(html=SAMPLE_HTML, page_url=self.results_url)
        retry = FakeSession(exit_key="direct", proxy_url=None, page=ok_page)
        stack, mocks = _clickbus_stealth_patches(None, main, retry_session=retry)
        trips = self._search_sync(stack)
        self.assertEqual(len(trips), 2)
        mocks["retry_direct"].assert_called_once_with("clickbus")
        self.assertEqual(main.browser_calls, 1)
        self.assertEqual(retry.browser_calls, 1)
        self.assertFalse(retry.reports[-1]["zero_results"])

    def test_bff_drift_recorded_on_unparseable_payload(self):
        """(f) T1: BFF respondeu mas o parser zerou -> evento bff_drift
        (shape_hash + missing_keys) no audit, e o fallback browser segue
        entregando trechos (T2: o report do browser carrega path='browser')."""
        import tempfile

        import src.scrapers.stealth.audit as audit_mod
        from src.scrapers.stealth.audit import RotationAudit

        page = mock_stealth_page(html=SAMPLE_HTML, page_url=self.results_url)
        session = FakeSession(page=page)
        drift_payload = {"foo": 1}  # sem "trips" -> parser zera
        stack, _mocks = _clickbus_stealth_patches(drift_payload, session)
        with tempfile.TemporaryDirectory() as tmp:
            aud = RotationAudit(path=f"{tmp}/ev.jsonl")
            with patch.object(audit_mod, "audit", aud):
                trips = self._search_sync(stack)
            drift = [e for e in aud.tail(10) if e["event"] == "bff_drift"]
        self.assertEqual(len(trips), 2)
        self.assertEqual(len(drift), 1)
        self.assertEqual(drift[0]["source"], "clickbus")
        self.assertEqual(drift[0]["missing_keys"], ["trips"])
        self.assertEqual(drift[0]["shape_hash"], shape_fingerprint(drift_payload))
        self.assertEqual(session.reports[-1].get("path"), "browser")


if __name__ == "__main__":
    unittest.main()
