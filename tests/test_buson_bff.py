"""Buson BFF (napi v3 da BusBud) — hermetic, zero rede/browser.

Cobre o fluxo completo com a amostra real capturada na descoberta offline
(2027-01: POST /napi/searches + poll, SP -> Rio, 2027-01-08, BRL):

- ``parse_buson_bff``: payload do poll -> trechos (preço aninhado v3 +
  legado plano, dedupe);
- ``resolve_buson_city_id``: sugestões do napi mockadas (nome + UF, cache
  de processo);
- ``fetch_buson_bff``: bootstrap guest + busca + poll, com e sem falha;
- orquestração em ``BusonScraper._search_sync``: BFF ok -> sem browser;
  BFF falhou -> Camoufox (caminho atual intacto).
"""
import copy
import json
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from src.core.models import City
from src.scrapers.buson import BusonScraper
from src.scrapers.buson_bff import (
    fetch_buson_bff,
    parse_buson_bff,
    resolve_buson_city_id,
    shape_fingerprint,
)
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch
from src.scrapers.utils import napi_shared
from src.scrapers.utils.bff_limits import BFF_HTTP_TIMEOUT_S
from tests.camoufox_mocks import FakeSession, mock_camoufox


def make_city(name: str, state: str) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        lat=-23.5,
        lon=-46.6,
        slug_clickbus=None,
        slug_buser=None,
        slug_flixbus=None,
        slug_deonibus=None,
        slug_buson=None,
    )


_SP_UUID = "375dd587-9001-acbd-84a4-683dedb98fb3"
_RJ_UUID = "375dd587-9001-acbd-84a4-683dedcdbc9a"

# Poll real do napi v3 (descoberta 2027-01) encurtado: 1 trecho v3 aninhado +
# 1 duplicado (dedupe) + 1 com xid inválido + 1 com preço plano legado (v2).
BUSON_NAPI_SAMPLE = {
    "id": "388ecfc4e09f5382ff41af809183040a859b69a5e6b8f4d25e6d770dcddf4092",
    "trips": [
        {
            "journey_id": "j1",
            "prices": [
                {
                    "prices": {"total": 17838, "currency": "BRL"},
                    "segment_ids": ["seg1"],
                    "segment_xids": [
                        "AGUIA BRANCA:SEMI-LEITO:2027-01-08T00:40:00:2027-01-08T07:45:00"
                    ],
                }
            ],
        },
        # duplicado do primeiro (mesmo xid + preço) -> sai pelo dedupe
        {
            "journey_id": "j2",
            "prices": [
                {
                    "prices": {"total": 17838, "currency": "BRL"},
                    "segment_xids": [
                        "AGUIA BRANCA:SEMI-LEITO:2027-01-08T00:40:00:2027-01-08T07:45:00"
                    ],
                }
            ],
        },
        # xid que não bate no regex -> descartado sem estourar
        {
            "journey_id": "j3",
            "prices": [
                {
                    "prices": {"total": 9900},
                    "segment_xids": ["x-invalido"],
                }
            ],
        },
        # formato plano legado (v2): total direto no preço
        {
            "journey_id": "j4",
            "prices": [
                {
                    "total": 8990,
                    "segment_xids": [
                        "ExpressoPenha:Convencional:2027-01-08T08:00:00:2027-01-09T03:30:00"
                    ],
                }
            ],
        },
    ],
    "related": {
        # segmento real (shape do poll napi v3, ver data/debug_buson_search_v3_poll.json);
        # ``stops`` com 1 entrada p/ provar a extração (a amostra real vinha vazia)
        "segments": {
            "3274313": {
                "id": "3274313",
                "xid": "AGUIA BRANCA:SEMI-LEITO:2027-01-08T00:40:00:2027-01-08T07:45:00",
                "ticket_types": ["eticket"],
                "class": {"xid": "SEMI-LEITO", "name": "Semi-Leito"},
                "vehicle": {
                    "type": "bus",
                    "available_seats": 20,
                    "amenities": ["ac", "power_outlets", "toilet", "wifi"],
                },
                "stops": [{"name": "Sorocaba - Rodoviária"}],
            }
        },
        "operators": [],
    },
    "metadata": {"complete": True, "interval": 2000, "links": {"poll": None}},
}

# Trecho v2 (a forma que o fluxo browser captura hoje) — p/ o fallback
LEGACY_NAPI_V2 = {
    "trips": [
        {
            "prices": [
                {
                    "total": 12499,
                    "segment_xids": [
                        "AGUIA BRANCA:SEMI-LEITO:2027-01-08T22:40:00:2027-01-09T05:10:00"
                    ],
                }
            ],
        }
    ]
}

SUGGESTIONS_SP = {"suggestions": [
    {
        "geo_entity_id": _SP_UUID,
        "place_type": "city",
        "label": "São Paulo",
        "city_name": "São Paulo",
        "geohash": "6gyf4c",
        "hierarchy_info": {
            "country": {"code": "BR", "name": "Brasil"},
            "region": {"code": None, "name": "São Paulo"},
        },
        "full_name": "São Paulo, São Paulo, Brasil",
    },
    {
        "geo_entity_id": "00000000-aaaa-bbbb-cccc-000000000001",
        "place_type": "city",
        "label": "São Paulo dos Missões",
        "hierarchy_info": {
            "country": {"code": "BR"},
            "region": {"name": "Rio Grande do Sul"},
        },
    },
    # ponto de apoio (nãocidade) mesmo nome -> não vale
    {
        "geo_entity_id": "00000000-aaaa-bbbb-cccc-000000000002",
        "place_type": "point-of-interest",
        "label": "São Paulo",
        "hierarchy_info": {"country": {"code": "BR"}, "region": {"name": "São Paulo"}},
    },
]}

SUGGESTIONS_RJ = {"suggestions": [
    {
        "geo_entity_id": _RJ_UUID,
        "place_type": "city",
        "label": "Rio de Janeiro",
        "city_name": "Rio de Janeiro",
        "geohash": "75cm8y",
        "hierarchy_info": {
            "country": {"code": "BR", "name": "Brasil"},
            "region": {"code": None, "name": "Rio de Janeiro"},
        },
    },
]}

SUGGESTIONS_TIAJUBA = {"suggestions": [
    # mesma cidade em dois UFs (código de barras do UF decide)
    {
        "geo_entity_id": "00000000-aaaa-bbbb-cccc-000000000003",
        "place_type": "city",
        "label": "Tiajuiba",
        "city_name": "Tiajuiba",
        "hierarchy_info": {"country": {"code": "BR"}, "region": {"name": "Bahia"}},
    },
    {
        "geo_entity_id": "00000000-aaaa-bbbb-cccc-000000000004",
        "place_type": "city",
        "label": "Tiajuiba",
        "city_name": "Tiajuiba",
        "hierarchy_info": {"country": {"code": "BR"}, "region": {"name": "Minas Gerais"}},
    },
]}

COOKIES = {"S": "tcnp", "N": "GUEST_bmFk9YDQnmLEe5QMlB4Yw", "H": "QKNt_ZcZSuy"}


def _napi_resp(status: int = 200, payload: object = None, cookies: dict | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.content = json.dumps(payload).encode("utf-8") if payload is not None else b""
    resp.cookies = cookies or {}
    return resp


SEARCH_CREATED = {
    "id": "388ecfc4e09f5382ff41af809183040a859b69a5e6b8f4d25e6d770dcddf4092",
    "metadata": {
        "links": {
            "poll": "/searches/388ecfc4e09f5382ff41af809183040a859b69a5e6b8f4d25e6d770dcddf4092/poll"
                    "?locale=pt-br&lang=pt&currency=BRL&include_sold_out=true&n=1"
        }
    },
}


class TestParseBusonBff(unittest.TestCase):
    """Parser do poll do napi v3 (fixture real encurtada)."""

    def setUp(self):
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def test_parse_sample_produces_segments(self):
        trips = parse_buson_bff(BUSON_NAPI_SAMPLE, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)  # v3 + legado; duplicado e xid inválido saem
        by_price = sorted(trips, key=lambda t: t.price_brl)
        self.assertEqual(by_price[0].price_brl, 89.90)
        self.assertEqual(by_price[0].bus_company, "ExpressoPenha")
        self.assertEqual(by_price[0].bus_type, "Convencional")
        self.assertEqual(by_price[1].price_brl, 178.38)
        self.assertEqual(by_price[1].bus_company, "AGUIA BRANCA")
        for t in trips:
            self.assertEqual(t.source, "buson")

    def test_overnight_arrival_adjusted_to_travel_date(self):
        """O xid legado 08:00 -> 03:30 (+1 dia) cai no dia da viagem + 1."""
        trips = parse_buson_bff(BUSON_NAPI_SAMPLE, self.origin, self.destination, self.travel_date)
        legacy = next(t for t in trips if t.price_brl == 89.90)
        self.assertEqual(legacy.departure.strftime("%Y-%m-%d %H:%M"), "2027-01-08 08:00")
        self.assertEqual(legacy.arrival.strftime("%Y-%m-%d %H:%M"), "2027-01-09 03:30")
        self.assertIsNone(legacy.departure.tzinfo)

    def test_empty_and_garbage_payloads(self):
        self.assertEqual(parse_buson_bff({}, self.origin, self.destination, self.travel_date), [])
        self.assertEqual(
            parse_buson_bff({"trips": []}, self.origin, self.destination, self.travel_date), []
        )
        sample = {
            "trips": [
                {"prices": [{"segment_xids": ["A:B:2027-01-08T01:00:00:2027-01-08T02:00:00"]}]},
                {"prices": [{"prices": {}, "segment_xids": [
                    "A:B:2027-01-08T01:00:00:2027-01-08T02:00:00"]}]},
            ]
        }
        self.assertEqual(parse_buson_bff(sample, self.origin, self.destination, self.travel_date), [])


class TestBusonAdditiveFields(unittest.TestCase):
    """T3: amenities/stops do ``related.segments`` (xid -> segmento)."""

    def setUp(self):
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def test_amenities_and_stops_from_related_segment(self):
        trips = parse_buson_bff(BUSON_NAPI_SAMPLE, self.origin, self.destination, self.travel_date)
        aguia = next(t for t in trips if t.bus_company == "AGUIA BRANCA")
        # códigos da BusBud (tradução p/ UI é camada de renderização)
        self.assertEqual(aguia.amenities, ["ac", "power_outlets", "toilet", "wifi"])
        self.assertEqual(aguia.stops, ["Sorocaba - Rodoviária"])

    def test_xid_without_related_segment_stays_empty(self):
        """ExpressoPenha (xid sem segmento no related) não herda amenities."""
        trips = parse_buson_bff(BUSON_NAPI_SAMPLE, self.origin, self.destination, self.travel_date)
        penha = next(t for t in trips if t.bus_company == "ExpressoPenha")
        self.assertEqual(penha.amenities, [])
        self.assertEqual(penha.stops, [])

    def test_legacy_v2_shape_has_defaults(self):
        """Shape legado v2 (fluxo browser) não tem ``related`` -> defaults vazios."""
        trips = parse_buson_bff(LEGACY_NAPI_V2, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].amenities, [])
        self.assertEqual(trips[0].stops, [])


class TestBusonShapeFingerprint(unittest.TestCase):
    """T1 (consumo): hash estável do shape do poll napi."""

    def test_same_payload_same_hash(self):
        h1 = shape_fingerprint(BUSON_NAPI_SAMPLE)
        h2 = shape_fingerprint(copy.deepcopy(BUSON_NAPI_SAMPLE))
        self.assertEqual(h1, h2)
        self.assertRegex(h1, r"^[0-9a-f]{64}$")

    def test_new_top_key_changes_hash(self):
        base = shape_fingerprint(BUSON_NAPI_SAMPLE)
        mutated = copy.deepcopy(BUSON_NAPI_SAMPLE)
        mutated["cursor"] = None
        self.assertNotEqual(shape_fingerprint(mutated), base)

    def test_missing_top_key_changes_hash(self):
        base = shape_fingerprint(BUSON_NAPI_SAMPLE)
        mutated = copy.deepcopy(BUSON_NAPI_SAMPLE)
        del mutated["id"]
        self.assertNotEqual(shape_fingerprint(mutated), base)

    def test_trip_shape_change_changes_hash(self):
        base = shape_fingerprint(BUSON_NAPI_SAMPLE)
        mutated = copy.deepcopy(BUSON_NAPI_SAMPLE)
        mutated["trips"][0]["prices"][0]["new_pricing"] = {"x": 1}
        self.assertNotEqual(shape_fingerprint(mutated), base)


class TestResolveBusonCityId(unittest.TestCase):
    """geo_entity_id por nome + UF (HTTP mockado + cache de processo)."""

    def setUp(self):
        import src.scrapers.buson_bff as mod

        mod._CITY_ID_CACHE.clear()
        self.sp = make_city("São Paulo", "SP")

    def _route(self, payloads: dict[str, object]) -> MagicMock:
        def _http(method, url, **_kw):
            for key, payload in payloads.items():
                if key in url:
                    return _napi_resp(200, payload)
            return _napi_resp(200, {"suggestions": []})

        return patch("src.scrapers.buson_bff._http", side_effect=_http)

    def test_resolves_sp(self):
        with self._route({"/points-of-interest": SUGGESTIONS_SP}):
            self.assertEqual(resolve_buson_city_id(self.sp), _SP_UUID)

    def test_unknown_name_returns_none_and_caches(self):
        with self._route({}) as http:
            self.assertIsNone(resolve_buson_city_id(make_city("Cidade Fantasma", "SP")))
            self.assertIsNone(resolve_buson_city_id(make_city("Cidade Fantasma", "SP")))
            self.assertEqual(http.call_count, 1)  # 2ª chamada só no cache

    def test_http_failure_returns_none(self):
        with patch("src.scrapers.buson_bff._http",
                   return_value=_napi_resp(503)) as http:
            self.assertIsNone(resolve_buson_city_id(self.sp))
        http.assert_called_once()

    def test_picks_right_uf_on_same_name(self):
        with self._route({"/points-of-interest": SUGGESTIONS_TIAJUBA}):
            self.assertEqual(resolve_buson_city_id(make_city("Tiajuiba", "MG")),
                            "00000000-aaaa-bbbb-cccc-000000000004")
            self.assertEqual(resolve_buson_city_id(make_city("Tiajuiba", "BA")),
                            "00000000-aaaa-bbbb-cccc-000000000003")


class TestFetchBusonBff(unittest.TestCase):
    """Fluxo bootstrap -> resolve -> POST /searches -> poll (HTTP mockado)."""

    def setUp(self):
        import src.scrapers.buson_bff as mod

        mod._CITY_ID_CACHE.clear()
        mod._GUEST_SESSION = napi_shared.GuestSessionCache()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def _route(self, *, bootstrap=COOKIES, search_payload: object = SEARCH_CREATED,
               search_status: int = 201, poll_payload: object = None,
               poll_status: int = 200, sp_suggestions: object = SUGGESTIONS_SP,
               rj_suggestions: object = SUGGESTIONS_RJ) -> MagicMock:
        calls: list[str] = []

        def _http(method, url, **kw):
            calls.append(url)
            if url.endswith("/termos"):
                return _napi_resp(200 if bootstrap else None, cookies=bootstrap)
            if "/points-of-interest" in url:
                q = (kw.get("params") or {}).get("q", "")
                return _napi_resp(200, sp_suggestions if "paulo" in q.lower() else rj_suggestions)
            if url.endswith("/napi/searches"):
                return _napi_resp(search_status, search_payload)
            if "/poll" in url:
                return _napi_resp(poll_status, poll_payload)
            return _napi_resp(404)

        mock = MagicMock(side_effect=_http)
        return mock, calls

    def test_full_flow_returns_poll_payload(self):
        poll = {**BUSON_NAPI_SAMPLE, "metadata": {"complete": True, "links": {"poll": None}}}
        mock, _ = self._route(poll_payload=poll)
        with patch("src.scrapers.buson_bff._http", mock):
            data = fetch_buson_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNotNone(data)
        self.assertEqual(len(data["trips"]), 4)
        self.assertEqual(parse_buson_bff(data, self.origin, self.destination,
                                         self.travel_date).__len__(), 2)

    def test_sends_token_and_cookies_on_search(self):
        mock, _ = self._route()
        with patch("src.scrapers.buson_bff._http", mock):
            self.assertIsNone(fetch_buson_bff(self.origin, self.destination, self.travel_date))
        post_calls = [c for c in mock.call_args_list if c.args[1].endswith("/napi/searches")]
        self.assertEqual(len(post_calls), 1)
        post_kwargs = post_calls[0].kwargs
        self.assertEqual(post_kwargs["headers"].get("x-busbud-token"), COOKIES["N"])
        self.assertEqual(post_kwargs["cookies"], COOKIES)

    def test_bootstrap_blocked_returns_none(self):
        mock, calls = self._route(bootstrap=None)  # 200 sem cookies => None
        with patch("src.scrapers.buson_bff._http", mock):
            self.assertIsNone(fetch_buson_bff(self.origin, self.destination, self.travel_date))
        self.assertEqual(len(calls), 1)  # só o bootstrap

    def test_search_http_error_returns_none(self):
        mock, calls = self._route(search_status=400)
        with patch("src.scrapers.buson_bff._http", mock):
            self.assertIsNone(fetch_buson_bff(self.origin, self.destination, self.travel_date))
        self.assertTrue(any("napi/searches" in c for c in calls))
        self.assertFalse(any("poll" in c for c in calls))

    def test_poll_expired_returns_none(self):
        mock, _ = self._route(poll_status=409)
        with patch("src.scrapers.buson_bff._http", mock):
            self.assertIsNone(fetch_buson_bff(self.origin, self.destination, self.travel_date))

    def test_poll_complete_without_trips_returns_none(self):
        empty = {"trips": [], "metadata": {"complete": True, "links": {"poll": None}}}
        mock, _ = self._route(poll_payload=empty)
        with patch("src.scrapers.buson_bff._http", mock):
            self.assertIsNone(fetch_buson_bff(self.origin, self.destination, self.travel_date))

    def test_missing_city_skips_search(self):
        mock, calls = self._route(rj_suggestions={"suggestions": []})
        with patch("src.scrapers.buson_bff._http", mock):
            self.assertIsNone(fetch_buson_bff(self.origin, self.destination, self.travel_date))
        self.assertFalse(any("napi/searches" in c for c in calls))


class _FakeTime:
    """Relógio fake (time.time/time.sleep) p/ testar tetos wall-clock e TTL
    hermeticamente — o mesmo padrão dos testes das BFFs (mockável)."""

    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start
        self.start = start
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s


class TestPollWallClockCap(unittest.TestCase):
    """Teto wall-clock do loop de poll do napi (~30s) — o pior caso antes
    chegava a ~200s; com o teto, estourou devolve None (mesmo resultado de
    timeout de sempre: o caller cai no browser)."""

    def setUp(self):
        import src.scrapers.buson_bff as mod

        mod._CITY_ID_CACHE.clear()
        mod._GUEST_SESSION = napi_shared.GuestSessionCache()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def _incomplete_poll(self) -> dict:
        """poll que NUNCA termina (sem trechos, incompleto, com elo p/
        continuar) — força o loop a rodar até o teto wall-clock."""
        return {
            "trips": [],
            "metadata": {
                "complete": False,
                "interval": 10_000,  # 10s p/ iteração (clampa em 10)
                "links": {"poll": "/searches/x/poll"},
            },
        }

    def test_poll_loop_stops_at_wall_clock_cap(self):
        clock = _FakeTime()
        calls: list[str] = []

        def _http(method, url, **kw):
            calls.append(url)
            if url.endswith("/termos"):
                return _napi_resp(200, None, cookies=COOKIES)
            if "/points-of-interest" in url:
                q = (kw.get("params") or {}).get("q", "")
                return _napi_resp(200, SUGGESTIONS_SP if "paulo" in q.lower() else SUGGESTIONS_RJ)
            if url.endswith("/napi/searches"):
                return _napi_resp(201, SEARCH_CREATED)
            if "/poll" in url:
                return _napi_resp(200, self._incomplete_poll())
            return _napi_resp(404)

        mock = MagicMock(side_effect=_http)
        with patch("src.scrapers.buson_bff._http", mock), \
             patch("src.scrapers.buson_bff.time", clock), \
             patch("src.scrapers.utils.napi_shared.time", clock):
            data = fetch_buson_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNone(data, "poll incompleto até o teto -> None (browser)")
        poll_calls = [c for c in calls if "/poll" in c]
        # ~30s de teto / 10s de intervalo = ~3 polls (NUNCA as 20 tentativas
        # antigas ~200s)
        self.assertLessEqual(len(poll_calls), 4)
        self.assertGreater(len(poll_calls), 1)
        # o relógio andou ~30s, não ~200s
        self.assertLess(clock.now - clock.start, 40)

    def test_poll_returns_trips_before_cap(self):
        """Se os trechos chegam ANTES do teto, o poll devolve o payload (não
        estoura à toa)."""
        clock = _FakeTime()
        done = {**BUSON_NAPI_SAMPLE, "metadata": {"complete": True, "links": {"poll": None}}}
        calls: list[str] = []

        def _http(method, url, **kw):
            calls.append(url)
            if url.endswith("/termos"):
                return _napi_resp(200, None, cookies=COOKIES)
            if "/points-of-interest" in url:
                q = (kw.get("params") or {}).get("q", "")
                return _napi_resp(200, SUGGESTIONS_SP if "paulo" in q.lower() else SUGGESTIONS_RJ)
            if url.endswith("/napi/searches"):
                return _napi_resp(201, SEARCH_CREATED)
            if "/poll" in url:
                return _napi_resp(200, done)
            return _napi_resp(404)

        mock = MagicMock(side_effect=_http)
        with patch("src.scrapers.buson_bff._http", mock), \
             patch("src.scrapers.buson_bff.time", clock), \
             patch("src.scrapers.utils.napi_shared.time", clock):
            data = fetch_buson_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNotNone(data)
        self.assertEqual(len([c for c in calls if "/poll" in c]), 1)


class TestGuestSessionTtl(unittest.TestCase):
    """Bootstrap guest c/ TTL (UTC-epoch): re-bootstrap só quando vencido ou
    401/404 — o cookie N (caro) não é re-emitido a cada busca."""

    def setUp(self):
        import src.scrapers.buson_bff as mod

        mod._CITY_ID_CACHE.clear()
        mod._GUEST_SESSION = napi_shared.GuestSessionCache()
        self.mod = mod
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def _route(self, *, search_status: int = 201) -> tuple:
        calls: list[str] = []

        def _http(method, url, **kw):
            calls.append(url)
            if url.endswith("/termos"):
                return _napi_resp(200, None, cookies=COOKIES)
            if "/points-of-interest" in url:
                q = (kw.get("params") or {}).get("q", "")
                return _napi_resp(200, SUGGESTIONS_SP if "paulo" in q.lower() else SUGGESTIONS_RJ)
            if url.endswith("/napi/searches"):
                return _napi_resp(search_status, SEARCH_CREATED if search_status in (200, 201) else None)
            if "/poll" in url:
                return _napi_resp(200, {**BUSON_NAPI_SAMPLE, "metadata": {"complete": True, "links": {"poll": None}}})
            return _napi_resp(404)

        mock = MagicMock(side_effect=_http)
        return mock, calls

    def test_bootstrap_reused_within_ttl(self):
        """2 buscas no mesmo host dentro do TTL -> 1 único bootstrap."""
        clock = _FakeTime()
        mock, calls = self._route()
        with patch("src.scrapers.buson_bff._http", mock), \
             patch("src.scrapers.buson_bff.time", clock), \
             patch("src.scrapers.utils.napi_shared.time", clock):
            fetch_buson_bff(self.origin, self.destination, self.travel_date)
            fetch_buson_bff(self.origin, self.destination, self.travel_date)
        bootstraps = [c for c in calls if c.endswith("/termos")]
        self.assertEqual(len(bootstraps), 1, "2ª busca reusa a sessão em cache")

    def test_bootstrap_refetched_after_ttl(self):
        clock = _FakeTime()
        mock, calls = self._route()
        with patch("src.scrapers.buson_bff._http", mock), \
             patch("src.scrapers.buson_bff.time", clock), \
             patch("src.scrapers.utils.napi_shared.time", clock):
            fetch_buson_bff(self.origin, self.destination, self.travel_date)
        # avança o relógio past o TTL (900s) -> re-bootstrap
        clock.now += napi_shared.NAPI_GUEST_TTL_S + 1
        with patch("src.scrapers.buson_bff._http", mock), \
             patch("src.scrapers.buson_bff.time", clock), \
             patch("src.scrapers.utils.napi_shared.time", clock):
            fetch_buson_bff(self.origin, self.destination, self.travel_date)
        bootstraps = [c for c in calls if c.endswith("/termos")]
        self.assertEqual(len(bootstraps), 2, "vencido o TTL, re-bootstrap")

    def test_401_invalidates_and_rebootstraps(self):
        """401 no /searches => token inválido: invalidate + re-bootstrap
        (forçado) + re-tenta UMA vez — mesma busca resolve com o token novo."""
        clock = _FakeTime()
        search_calls = {"n": 0}

        def _http(method, url, **kw):
            if url.endswith("/termos"):
                return _napi_resp(200, None, cookies=COOKIES)
            if "/points-of-interest" in url:
                q = (kw.get("params") or {}).get("q", "")
                return _napi_resp(200, SUGGESTIONS_SP if "paulo" in q.lower() else SUGGESTIONS_RJ)
            if url.endswith("/napi/searches"):
                search_calls["n"] += 1
                # 1º POST dá 401 (token "vencido"), o 2º (pós re-bootstrap) 201
                status = 401 if search_calls["n"] == 1 else 201
                return _napi_resp(status, SEARCH_CREATED if status == 201 else None)
            if "/poll" in url:
                return _napi_resp(200, {**BUSON_NAPI_SAMPLE, "metadata": {"complete": True, "links": {"poll": None}}})
            return _napi_resp(404)

        mock = MagicMock(side_effect=_http)
        with patch("src.scrapers.buson_bff._http", mock), \
             patch("src.scrapers.buson_bff.time", clock), \
             patch("src.scrapers.utils.napi_shared.time", clock):
            data = fetch_buson_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNotNone(data, "401 resolve com re-bootstrap + 1 retry")
        self.assertEqual(search_calls["n"], 2, "1 POST 401 + 1 POST 201 (re-bootstrap)")
        # o re-bootstrap forçado bate de novo no /termos
        self.assertEqual(len([c for c in mock.call_args_list if c.args[1].endswith("/termos")]), 2)


class TestNapiSharedCityCache(unittest.TestCase):
    """Cache de cidade COMPARTILHADA Buson<->BusBud (mesma plataforma
    white-label, MESMOS UUIDs nos dois hosts)."""

    def setUp(self):
        import src.scrapers.busbud_bff as bud
        import src.scrapers.buson_bff as buson

        self.bud = bud
        self.buson = buson
        buson._CITY_ID_CACHE.clear()

    def test_both_modules_reference_the_same_dict(self):
        self.assertIs(self.buson._CITY_ID_CACHE, self.bud._CITY_ID_CACHE)

    def test_buson_resolution_visible_to_busbud_without_network(self):
        def buson_http(method, url, **kw):
            if url.endswith("/termos"):
                return _napi_resp(200, None, cookies=COOKIES)
            if "/points-of-interest" in url:
                q = (kw.get("params") or {}).get("q", "")
                return _napi_resp(200, SUGGESTIONS_SP if "paulo" in q.lower() else SUGGESTIONS_RJ)
            return _napi_resp(404)

        sp = make_city("São Paulo", "SP")
        with patch("src.scrapers.buson_bff._http", MagicMock(side_effect=buson_http)):
            self.assertEqual(self.buson.resolve_buson_city_id(sp), _SP_UUID)
        # o BusBud, com o MESMO dict, casa sem tocar a rede
        with patch("src.scrapers.busbud_bff._http") as bud_http:
            self.assertEqual(self.bud.resolve_busbud_city_id(sp), _SP_UUID)
        bud_http.assert_not_called()


class TestBffHttpTimeoutCeiling(unittest.TestCase):
    """Item 1: o teto COMUM de timeout HTTP das BFFs (``bff_limits``) — a
    BFF nunca estoura o orçamento do ``safe_search``."""

    def test_ceiling_derived_from_safe_search_budget(self):
        import src.config as config

        budget = int(config.settings.scraping.timeout_seconds)
        # teto = orçamento - margem do pacer, clampado a [10, 45]
        expected = int(min(45, max(10, budget - 15)))
        self.assertEqual(BFF_HTTP_TIMEOUT_S, expected)
        self.assertLessEqual(BFF_HTTP_TIMEOUT_S, budget, "teto nunca acima do orçamento")

    def test_modules_default_to_the_shared_ceiling(self):
        import inspect

        import src.scrapers.blablacar_bff as blab
        import src.scrapers.buson_bff as buson
        import src.scrapers.busbud_bff as bud
        import src.scrapers.deonibus_bff as deon
        import src.scrapers.flixbus_bff as flix
        import src.scrapers.queropassagem_bff as qpx

        # assinatura default de timeout aponta pro teto comum
        self.assertEqual(
            inspect.signature(blab.fetch_blablacar_bff).parameters["timeout"].default,
            BFF_HTTP_TIMEOUT_S,
        )
        self.assertEqual(
            inspect.signature(buson._http).parameters["timeout"].default,
            BFF_HTTP_TIMEOUT_S,
        )
        self.assertEqual(
            inspect.signature(bud._http).parameters["timeout"].default,
            BFF_HTTP_TIMEOUT_S,
        )
        self.assertEqual(
            inspect.signature(flix._http_get).parameters["timeout"].default,
            BFF_HTTP_TIMEOUT_S,
        )
        self.assertEqual(
            inspect.signature(qpx._http).parameters["timeout"].default,
            BFF_HTTP_TIMEOUT_S,
        )
        # deonibus não tem parâmetro de timeout na assinatura — o valor vem
        # do teto comum dentro de _http_kwargs
        self.assertEqual(deon._http_kwargs(None)["timeout"], BFF_HTTP_TIMEOUT_S)


class TestBusonBffOrchestration(unittest.TestCase):
    """_search_sync: BFF 1º -> browser só quando a BFF não entrega trechos."""

    def setUp(self):
        self.scraper = BusonScraper()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)
        import src.scrapers.buson_bff as mod

        mod._CITY_ID_CACHE.clear()

    def _trigger_napi_response(self, page, payload: dict) -> None:
        """Simula a captura do browser: page.on('response') dispara o callback
        com a resposta do /napi/searches/ (mesma forma que _scrape_camoufox
        filtra)."""
        fake_resp = MagicMock()
        fake_resp.url = "https://www.buson.com.br/napi/searches/abc123"
        fake_resp.status = 200
        fake_resp.json = MagicMock(return_value=payload)

        def _on(event, callback):
            if event == "response":
                callback(fake_resp)

        page.on = MagicMock(side_effect=_on)

    def test_bff_ok_returns_without_browser(self):
        """BFF ok -> trechos SEM abrir browser; sessão reportada como sucesso."""
        session = FakeSession()
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.buson.fetch_buson_bff", return_value=BUSON_NAPI_SAMPLE) as bff, \
             patch("src.scrapers.buson.Camoufox") as camoufox:
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)
        self.assertEqual(bff.call_count, 1)
        camoufox.assert_not_called()
        self.assertEqual(len(session.reports), 1)
        self.assertFalse(session.reports[0].get("zero_results", False))

    def test_bff_failure_falls_back_to_browser(self):
        """BFF None -> Camoufox (caminho atual) captura a API e entrega trechos."""
        session = FakeSession()
        fox, browser, context, page = mock_camoufox()
        self._trigger_napi_response(page, LEGACY_NAPI_V2)
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.buson.fetch_buson_bff", return_value=None) as bff, \
             patch("src.scrapers.buson.Camoufox", return_value=fox) as camoufox, \
             patch("src.scrapers.buson.human_delay_ms", return_value=0), \
             patch("src.scrapers.buson.detect_challenge", return_value=False), \
             patch("src.scrapers.buson.try_solve_challenge", return_value=False):
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].price_brl, 124.99)
        self.assertEqual(bff.call_count, 1)
        camoufox.assert_called_once()

    def test_bff_data_but_unparseable_falls_back_to_browser(self):
        """BFF respondeu mas o parse deu zero -> browser assume (padrão ClickBus)."""
        session = FakeSession()
        fox, browser, context, page = mock_camoufox()
        self._trigger_napi_response(page, LEGACY_NAPI_V2)
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.buson.fetch_buson_bff", return_value={"trips": []}), \
             patch("src.scrapers.buson.Camoufox", return_value=fox), \
             patch("src.scrapers.buson.human_delay_ms", return_value=0), \
             patch("src.scrapers.buson.detect_challenge", return_value=False), \
             patch("src.scrapers.buson.try_solve_challenge", return_value=False):
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].source, "buson")

    def test_bff_gets_session_proxies(self):
        """A saída do par (proxy) é repassada à BFF — mesma coerência do ClickBus."""
        session = FakeSession()
        captured: dict = {}

        def _fake_fetch(origin, destination, travel_date, passengers=1, proxies=None):
            captured["proxies"] = proxies
            return BUSON_NAPI_SAMPLE

        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.buson.fetch_buson_bff", side_effect=_fake_fetch), \
             patch("src.scrapers.buson.Camoufox"):
            self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(captured["proxies"], session.proxies)

    def test_bff_drift_recorded_on_unparseable_payload(self):
        """T1: o napi respondeu mas o parse deu zero -> evento bff_drift no
        audit (shape_hash + missing_keys); o browser assume e reporta
        path='browser' (T2)."""
        import tempfile

        import src.scrapers.stealth.audit as audit_mod
        from src.scrapers.stealth.audit import RotationAudit

        session = FakeSession()
        fox, browser, context, page = mock_camoufox()
        self._trigger_napi_response(page, LEGACY_NAPI_V2)
        drift_payload = {"foo": 1}  # sem "trips" -> parser zera
        with tempfile.TemporaryDirectory() as tmp:
            aud = RotationAudit(path=f"{tmp}/ev.jsonl")
            with patch.object(_stealth_orch, "begin_search", return_value=session), \
                 patch.object(_stealth_orch, "retry_direct", return_value=None), \
                 patch("src.scrapers.buson.fetch_buson_bff", return_value=drift_payload), \
                 patch("src.scrapers.buson.Camoufox", return_value=fox), \
                 patch("src.scrapers.buson.human_delay_ms", return_value=0), \
                 patch("src.scrapers.buson.detect_challenge", return_value=False), \
                 patch("src.scrapers.buson.try_solve_challenge", return_value=False), \
                 patch.object(audit_mod, "audit", aud):
                trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
            drift = [e for e in aud.tail(10) if e["event"] == "bff_drift"]
        self.assertEqual(len(trips), 1)
        self.assertEqual(len(drift), 1)
        self.assertEqual(drift[0]["source"], "buson")
        self.assertEqual(drift[0]["missing_keys"], ["trips"])
        self.assertEqual(drift[0]["shape_hash"], shape_fingerprint(drift_payload))
        self.assertEqual(session.reports[-1].get("path"), "browser")


if __name__ == "__main__":
    unittest.main()
