"""BusBud BFF (napi v3 do domínio-mae busbud.com) — hermetic, zero rede/browser.

Cobre o fluxo completo com a amostra real capturada no recon offline
(2027-01: bootstrap no shell do www + search/poll no host dedicado
``napi.busbud.com``, SP -> Rio, 2027-01-08, BRL — 284 trechos no poll;
amostra em ``data/debug_busbud_sample.json``, gitignored):

- ``parse_busbud_bff``: as DUAS formas do xid do domínio-mae (composta e
  sintética — ver docstring do módulo) + dedupe + enriquecimento;
- ``resolve_busbud_city_id``: sugestões do napi mockadas (nome + UF, cache
  de processo);
- ``fetch_busbud_bff``: bootstrap shell 404 + busca + poll no host
  dedicado, com e sem falha (incl. o 403 ``missing_validation`` do poll
  via www — o motivo do fork pro host dedicado);
- orquestração em ``BusBudScraper._search_sync``: BFF ok -> sem browser;
  BFF falhou -> Camoufox (mesmo padrão do Buson/ClickBus).
"""
import copy
import json
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from src.core.models import City
from src.scrapers.busbud import BusBudScraper
from src.scrapers.busbud_bff import (
    fetch_busbud_bff,
    parse_busbud_bff,
    resolve_busbud_city_id,
    shape_fingerprint,
)
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch
from src.scrapers.utils import napi_shared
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


# UUIDs REAIS do probe (sugestões do napi — idênticos aos do white-label
# Buson, confirma a mesma plataforma de geo-entities).
_SP_UUID = "375dd587-9001-acbd-84a4-683dedb98fb3"
_RJ_UUID = "375dd587-9001-acbd-84a4-683dedcdbc9a"

# Poll real do napi v3 do domínio-mae encurtado (2 entradas reais + 1
# duplicado + 1 garbage; segmento composto real 45d62a9d + sintético real
# 6cc89d7b com operador real "Expresso do Sul").
BUSBU_NAPI_SAMPLE = {
    "id": "97ae999b61b59932fecb7c4fb0da2262915475657bd6aee3bd45c05e0a2ecfd2",
    "trips": [
        # 1) xid COMPOSTO (171/284 do probe): o segmento carrega
        # COMPANY:CLASS:DEP:ARR
        {
            "journey_id": "504ea6db80dc068ea8ce424d179b7e3484e0b3101d815615e62c435de2493848",
            "prices": [
                {
                    "prices": {"total": 17838, "currency": "BRL"},
                    "segment_ids": ["45d62a9d"],
                    "segment_xids": [
                        "AGUIA BRANCA:SEMI-LEITO:2027-01-08T00:40:00:2027-01-08T07:45:00"
                    ],
                }
            ],
        },
        # 2) duplicado (mesmo segmento + preço) -> sai pelo dedupe
        {
            "journey_id": "j-dup",
            "prices": [
                {
                    "prices": {"total": 17838, "currency": "BRL"},
                    "segment_ids": ["45d62a9d"],
                    "segment_xids": [
                        "AGUIA BRANCA:SEMI-LEITO:2027-01-08T00:40:00:2027-01-08T07:45:00"
                    ],
                }
            ],
        },
        # 3) xid SINTÉTICO (113/284 do probe): segment_xids 'segment_0_0' —
        # empresa/horários vêm do segmento + related.operators
        {
            "journey_id": "09f385ab6851f947c74cf7c9958ca173e0f83b59462ba49bec1d93afba2aa525",
            "prices": [
                {
                    "prices": {"total": 20264, "currency": "BRL"},
                    "segment_ids": ["6cc89d7b"],
                    "segment_xids": ["segment_0_0"],
                }
            ],
        },
        # 4) garbage: sem segment_ids / sem segmento no related -> descartado
        {
            "journey_id": "j-garbage",
            "prices": [
                {"prices": {"total": 1111}, "segment_ids": []},
            ],
        },
    ],
    "related": {
        "segments": {
            "45d62a9d": {
                "id": "45d62a9d",
                "xid": "AGUIA BRANCA:SEMI-LEITO:2027-01-08T00:40:00:2027-01-08T07:45:00",
                "class": {"xid": "SEMI-LEITO", "name": "Semi-Leito"},
                "vehicle": {
                    "type": "bus",
                    "available_seats": 20,
                    "amenities": ["ac", "power_outlets", "toilet", "wifi"],
                },
                # ``stops`` com 1 entrada p/ provar a extração (o probe vinha vazio)
                "stops": [{"name": "Sorocaba - Rodoviária"}],
                "operator_id": "0ea9cbf8-3fd9-405b-b006-3f404148ac06",
            },
            "6cc89d7b": {
                "id": "6cc89d7b",
                "xid": "segment_0_0",
                "class": {"xid": "SEMILTO. DD", "name": "SEMILTO. DD"},
                "vehicle": {"type": "bus", "available_seats": 35, "amenities": []},
                "operator_id": "e3e3f856-07dc-4aaa-bbfb-5ce6109be44c",
                "departure_time": {
                    "type": "international",
                    "timestamp": "2027-01-08T00:05:00-03:00",
                    "timezone": "America/Sao_Paulo",
                    "estimated": False,
                },
                "arrival_time": {
                    "type": "international",
                    "timestamp": "2027-01-08T06:35:00-03:00",
                    "timezone": "America/Sao_Paulo",
                    "estimated": False,
                },
            },
        },
        "operators": [
            {
                "id": "e3e3f856-07dc-4aaa-bbfb-5ce6109be44c",
                "name": "Expresso do Sul",
                "xid": "EXPRESSO DO SUL",
            },
        ],
    },
    "metadata": {"complete": True, "interval": 2000, "links": {"poll": None}},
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
    # ponto de apoio (não cidade) mesmo nome -> não vale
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

# Cookies do bootstrap shell real (GUEST do probe).
BOOTSTRAP_COOKIES = {"S": "B3zK", "N": "GUEST_Ug3CnTzkRC6eKbAl_PRzJw", "H": "SPRgSrErQ-aG4iIB_lAz6w"}

SEARCH_CREATED = {
    "id": "97ae999b61b59932fecb7c4fb0da2262915475657bd6aee3bd45c05e0a2ecfd2",
    "metadata": {
        "links": {
            "poll": "/searches/97ae999b61b59932fecb7c4fb0da2262915475657bd6aee3bd45c05e0a2ecfd2/poll"
                   "?locale=pt-br&lang=pt&currency=BRL&include_sold_out=true&n=1"
        }
    },
}


def _napi_resp(status: int = 200, payload: object = None, cookies: dict | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.content = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else b""
    resp.cookies = cookies or {}
    return resp


class TestParseBusBudBff(unittest.TestCase):
    """As duas formas do xid (composta + sintética) do domínio-mae."""

    def setUp(self):
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def test_parse_sample_produces_segments(self):
        trips = parse_busbud_bff(BUSBU_NAPI_SAMPLE, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)  # composto + sintético; dup e garbage saem
        by_company = {t.bus_company: t for t in trips}
        self.assertEqual(by_company["AGUIA BRANCA"].price_brl, 178.38)
        self.assertEqual(by_company["AGUIA BRANCA"].departure.strftime("%H:%M"), "00:40")
        self.assertEqual(by_company["AGUIA BRANCA"].arrival.strftime("%H:%M"), "07:45")
        self.assertEqual(by_company["AGUIA BRANCA"].bus_type, "SEMI-LEITO")
        self.assertEqual(by_company["Expresso do Sul"].price_brl, 202.64)
        self.assertEqual(by_company["Expresso do Sul"].departure.strftime("%H:%M"), "00:05")
        self.assertEqual(by_company["Expresso do Sul"].arrival.strftime("%H:%M"), "06:35")
        self.assertEqual(by_company["Expresso do Sul"].bus_type, "SEMILTO. DD")
        for t in trips:
            self.assertEqual(t.source, "busbud")

    def test_synthetic_xid_reads_operator_and_segment_times(self):
        """xid 'segment_0_0' -> empresa de related.operators + horários do
        segmento (tz removida: 00:05/06:35 locais, mesmo dia da viagem)."""
        trips = parse_busbud_bff(BUSBU_NAPI_SAMPLE, self.origin, self.destination, self.travel_date)
        expresso = next(t for t in trips if t.bus_company == "Expresso do Sul")
        self.assertEqual(expresso.departure.strftime("%Y-%m-%d %H:%M"), "2027-01-08 00:05")
        self.assertIsNone(expresso.departure.tzinfo)  # horas locais BRT, naive
        self.assertEqual(expresso.amenities, [])

    def test_compound_segment_enriches_amenities_and_stops(self):
        trips = parse_busbud_bff(BUSBU_NAPI_SAMPLE, self.origin, self.destination, self.travel_date)
        aguia = next(t for t in trips if t.bus_company == "AGUIA BRANCA")
        self.assertEqual(aguia.amenities, ["ac", "power_outlets", "toilet", "wifi"])
        self.assertEqual(aguia.stops, ["Sorocaba - Rodoviária"])

    def test_garbage_entry_dropped_without_raising(self):
        trips = parse_busbud_bff(BUSBU_NAPI_SAMPLE, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)
        self.assertNotIn(11.11, [t.price_brl for t in trips])

    def test_empty_and_garbage_payloads(self):
        self.assertEqual(parse_busbud_bff({}, self.origin, self.destination, self.travel_date), [])
        self.assertEqual(
            parse_busbud_bff({"trips": []}, self.origin, self.destination, self.travel_date), []
        )
        sample = {"trips": [{"prices": [{"prices": {"total": 100}, "segment_ids": ["nao-existe"]}]}]}
        self.assertEqual(parse_busbud_bff(sample, self.origin, self.destination, self.travel_date), [])

    def test_shape_fingerprint_stable(self):
        """T1 (consumo): a sentinela de drift do Buson vale p/ o shape
        idêntico do domínio-mae."""
        h1 = shape_fingerprint(BUSBU_NAPI_SAMPLE)
        h2 = shape_fingerprint(copy.deepcopy(BUSBU_NAPI_SAMPLE))
        self.assertEqual(h1, h2)
        self.assertRegex(h1, r"^[0-9a-f]{64}$")


class TestResolveBusBudCityId(unittest.TestCase):
    """geo_entity_id por nome + UF (HTTP mockado + cache de processo)."""

    def setUp(self):
        import src.scrapers.busbud_bff as mod

        mod._CITY_ID_CACHE.clear()
        self.sp = make_city("São Paulo", "SP")

    def _route(self, payloads: dict[str, object]) -> MagicMock:
        def _http(method, url, **_kw):
            for key, payload in payloads.items():
                if key in url:
                    return _napi_resp(200, payload)
            return _napi_resp(200, {"suggestions": []})

        return patch("src.scrapers.busbud_bff._http", side_effect=_http)

    def test_resolves_sp(self):
        with self._route({"/flex/suggestions": SUGGESTIONS_SP}):
            self.assertEqual(resolve_busbud_city_id(self.sp), _SP_UUID)

    def test_resolves_rj(self):
        with self._route({"/flex/suggestions": SUGGESTIONS_RJ}):
            self.assertEqual(resolve_busbud_city_id(make_city("Rio de Janeiro", "RJ")), _RJ_UUID)

    def test_unknown_name_returns_none_and_caches(self):
        with self._route({}) as http:
            self.assertIsNone(resolve_busbud_city_id(make_city("Cidade Fantasma", "SP")))
            self.assertIsNone(resolve_busbud_city_id(make_city("Cidade Fantasma", "SP")))
            self.assertEqual(http.call_count, 1)  # 2ª chamada só no cache

    def test_http_failure_returns_none(self):
        with patch("src.scrapers.busbud_bff._http",
                   return_value=_napi_resp(503)) as http:
            self.assertIsNone(resolve_busbud_city_id(self.sp))
        http.assert_called_once()

    def test_hits_dedicated_napi_host(self):
        """As sugestões saem do host dedicado (não do www) — fork do Buson."""
        with self._route({"/flex/suggestions": SUGGESTIONS_SP}) as http:
            resolve_busbud_city_id(self.sp)
        url = http.call_args.args[1]
        self.assertIn("napi.busbud.com", url)


class TestFetchBusBudBff(unittest.TestCase):
    """Fluxo bootstrap (www) -> resolve (napi) -> POST /searches -> poll
    (napi) — HTTP mockado."""

    def setUp(self):
        import src.scrapers.busbud_bff as mod

        mod._CITY_ID_CACHE.clear()
        mod._GUEST_SESSION = napi_shared.GuestSessionCache()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def _route(self, *, bootstrap=BOOTSTRAP_COOKIES, bootstrap_status: int = 404,
               search_payload: object = SEARCH_CREATED, search_status: int = 201,
               poll_payload: object = None, poll_status: int = 200,
               sp_suggestions: object = SUGGESTIONS_SP,
               rj_suggestions: object = SUGGESTIONS_RJ) -> tuple[MagicMock, list]:
        calls: list[str] = []

        def _http(method, url, **kw):
            calls.append(url)
            if url.startswith("https://www.busbud.com"):
                return _napi_resp(bootstrap_status if bootstrap else 403,
                                  payload=None, cookies=bootstrap or {})
            if "/flex/suggestions" in url:
                q = (kw.get("params") or {}).get("q", "")
                return _napi_resp(200, sp_suggestions if "paulo" in q.lower() else rj_suggestions)
            if url.endswith("/searches"):
                return _napi_resp(search_status, search_payload)
            if "/poll" in url:
                return _napi_resp(poll_status, poll_payload)
            return _napi_resp(404)

        mock = MagicMock(side_effect=_http)
        return mock, calls

    def test_full_flow_returns_poll_payload(self):
        poll = {**BUSBU_NAPI_SAMPLE, "metadata": {"complete": True, "links": {"poll": None}}}
        mock, _ = self._route(poll_payload=poll)
        with patch("src.scrapers.busbud_bff._http", mock):
            data = fetch_busbud_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNotNone(data)
        self.assertEqual(len(data["trips"]), 4)
        trips = parse_busbud_bff(data, self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)
        self.assertTrue(all(t.source == "busbud" for t in trips))

    def test_bootstrap_shell_404_with_token_is_valid(self):
        """Diferença do Buson: o bootstrap é o shell de fallback (404) — o
        que vale é o cookie N, não o status."""
        mock, _ = self._route(bootstrap_status=404)
        with patch("src.scrapers.busbud_bff._http", mock):
            fetch_busbud_bff(self.origin, self.destination, self.travel_date)
        self.assertTrue(any("/pt/privacy" in c for c in [m.args[1] for m in mock.call_args_list]))

    def test_bootstrap_blocked_returns_none(self):
        mock, calls = self._route(bootstrap=None)  # 403 challenge, sem cookies
        with patch("src.scrapers.busbud_bff._http", mock):
            self.assertIsNone(fetch_busbud_bff(self.origin, self.destination, self.travel_date))
        self.assertEqual(len(calls), 1)  # só o bootstrap

    def test_sends_token_on_search_and_poll(self):
        mock, _ = self._route()
        with patch("src.scrapers.busbud_bff._http", mock):
            self.assertIsNone(fetch_busbud_bff(self.origin, self.destination, self.travel_date))
        post_calls = [c for c in mock.call_args_list if c.args[1].endswith("/searches")]
        poll_calls = [c for c in mock.call_args_list if "/poll" in c.args[1]]
        self.assertEqual(len(post_calls), 1)
        self.assertEqual(len(poll_calls), 1)
        self.assertEqual(post_calls[0].kwargs["headers"].get("x-busbud-token"), BOOTSTRAP_COOKIES["N"])
        self.assertEqual(post_calls[0].kwargs["cookies"], BOOTSTRAP_COOKIES)
        self.assertIn("napi.busbud.com", post_calls[0].args[1])
        self.assertIn("napi.busbud.com", poll_calls[0].args[1])

    def test_search_http_error_returns_none(self):
        mock, calls = self._route(search_status=400)
        with patch("src.scrapers.busbud_bff._http", mock):
            self.assertIsNone(fetch_busbud_bff(self.origin, self.destination, self.travel_date))
        self.assertTrue(any("napi.busbud.com/searches" in c for c in calls))
        self.assertFalse(any("poll" in c for c in calls))

    def test_poll_403_missing_validation_returns_none(self):
        """O 403 que motivou o host dedicado (via www o poll dava
        missing_validation) — aqui, no dedicado, 409/403 encerra p/ browser."""
        mock, _ = self._route(poll_status=403, poll_payload={"error": "missing_validation"})
        with patch("src.scrapers.busbud_bff._http", mock):
            self.assertIsNone(fetch_busbud_bff(self.origin, self.destination, self.travel_date))

    def test_poll_complete_without_trips_returns_none(self):
        empty = {"trips": [], "metadata": {"complete": True, "links": {"poll": None}}}
        mock, _ = self._route(poll_payload=empty)
        with patch("src.scrapers.busbud_bff._http", mock):
            self.assertIsNone(fetch_busbud_bff(self.origin, self.destination, self.travel_date))

    def test_missing_city_skips_search(self):
        mock, calls = self._route(rj_suggestions={"suggestions": []})
        with patch("src.scrapers.busbud_bff._http", mock):
            self.assertIsNone(fetch_busbud_bff(self.origin, self.destination, self.travel_date))
        self.assertFalse(any("napi.busbud.com/searches" in c for c in calls))


class _FakeTime:
    """Relógio fake (time.time/time.sleep) p/ testar teto wall-clock e TTL
    hermeticamente (mesmo padrão do test_buson_bff)."""

    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start
        self.start = start
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s


def _incomplete_busbud_poll() -> dict:
    """poll do domínio-mae que NUNCA termina — força o loop até o teto."""
    return {
        "trips": [],
        "metadata": {"complete": False, "interval": 10_000,
                     "links": {"poll": "/searches/x/poll"}},
    }


class TestPollWallClockCap(unittest.TestCase):
    """Teto wall-clock do loop de poll do napi no domínio-mae (~30s)."""

    def setUp(self):
        import src.scrapers.busbud_bff as mod

        mod._CITY_ID_CACHE.clear()
        mod._GUEST_SESSION = napi_shared.GuestSessionCache()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def _incomplete_http(self, calls: list) -> MagicMock:
        def _http(method, url, **kw):
            calls.append(url)
            if url.startswith("https://www.busbud.com"):
                return _napi_resp(404, None, cookies=BOOTSTRAP_COOKIES)
            if "/flex/suggestions" in url:
                q = (kw.get("params") or {}).get("q", "")
                return _napi_resp(200, SUGGESTIONS_SP if "paulo" in q.lower() else SUGGESTIONS_RJ)
            if url.endswith("/searches"):
                return _napi_resp(201, SEARCH_CREATED)
            if "/poll" in url:
                return _napi_resp(200, _incomplete_busbud_poll())
            return _napi_resp(404)

        return MagicMock(side_effect=_http)

    def test_poll_loop_stops_at_wall_clock_cap(self):
        clock = _FakeTime()
        calls: list[str] = []
        mock = self._incomplete_http(calls)
        with patch("src.scrapers.busbud_bff._http", mock), \
             patch("src.scrapers.busbud_bff.time", clock), \
             patch("src.scrapers.utils.napi_shared.time", clock):
            data = fetch_busbud_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNone(data, "poll incompleto até o teto -> None (browser)")
        poll_calls = [c for c in calls if "/poll" in c]
        self.assertLessEqual(len(poll_calls), 4)
        self.assertGreater(len(poll_calls), 1)
        self.assertLess(clock.now - clock.start, 40)  # ~30s, não ~200s


class TestGuestSessionTtl(unittest.TestCase):
    """Bootstrap guest c/ TTL no domínio-mae: re-bootstrap só quando vencido
    ou 401/404 (reusa o cookie N dentro da janela)."""

    def setUp(self):
        import src.scrapers.busbud_bff as mod

        mod._CITY_ID_CACHE.clear()
        mod._GUEST_SESSION = napi_shared.GuestSessionCache()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def _ok_http(self, calls: list) -> MagicMock:
        def _http(method, url, **kw):
            calls.append(url)
            if url.startswith("https://www.busbud.com"):
                return _napi_resp(404, None, cookies=BOOTSTRAP_COOKIES)
            if "/flex/suggestions" in url:
                q = (kw.get("params") or {}).get("q", "")
                return _napi_resp(200, SUGGESTIONS_SP if "paulo" in q.lower() else SUGGESTIONS_RJ)
            if url.endswith("/searches"):
                return _napi_resp(201, SEARCH_CREATED)
            if "/poll" in url:
                return _napi_resp(200,
                                  {**BUSBU_NAPI_SAMPLE, "metadata": {"complete": True, "links": {"poll": None}}})
            return _napi_resp(404)

        return MagicMock(side_effect=_http)

    def test_bootstrap_reused_within_ttl(self):
        clock = _FakeTime()
        calls: list[str] = []
        mock = self._ok_http(calls)
        with patch("src.scrapers.busbud_bff._http", mock), \
             patch("src.scrapers.busbud_bff.time", clock), \
             patch("src.scrapers.utils.napi_shared.time", clock):
            fetch_busbud_bff(self.origin, self.destination, self.travel_date)
            fetch_busbud_bff(self.origin, self.destination, self.travel_date)
        bootstraps = [c for c in calls if c.startswith("https://www.busbud.com")]
        self.assertEqual(len(bootstraps), 1, "2ª busca reusa a sessão em cache")


class TestBusBudOrchestration(unittest.TestCase):
    """_search_sync: BFF 1º -> browser só quando a BFF não entrega trechos
    (mesmo contrato de teste do Buson/ClickBus)."""

    def setUp(self):
        self.scraper = BusBudScraper()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)
        import src.scrapers.busbud_bff as mod

        mod._CITY_ID_CACHE.clear()

    def _trigger_napi_response(self, page, payload: dict) -> None:
        """Simula a captura do browser: page.on('response') dispara o
        callback com a resposta do poll do host dedicado (o XHR cross-origin
        que a página www faz)."""
        fake_resp = MagicMock()
        fake_resp.url = "https://napi.busbud.com/searches/abc123/poll?format=related"
        fake_resp.status = 200
        fake_resp.json = MagicMock(return_value=payload)

        def _on(event, callback):
            if event == "response":
                callback(fake_resp)

        page.on = MagicMock(side_effect=_on)

    def test_bff_ok_returns_without_browser(self):
        session = FakeSession()
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.busbud.fetch_busbud_bff", return_value=BUSBU_NAPI_SAMPLE) as bff, \
             patch("src.scrapers.busbud.Camoufox") as camoufox:
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)
        self.assertTrue(all(t.source == "busbud" for t in trips))
        self.assertEqual(bff.call_count, 1)
        camoufox.assert_not_called()
        self.assertEqual(len(session.reports), 1)
        self.assertFalse(session.reports[0].get("zero_results", False))

    def test_bff_failure_falls_back_to_browser(self):
        session = FakeSession()
        fox, browser, context, page = mock_camoufox()
        self._trigger_napi_response(page, BUSBU_NAPI_SAMPLE)
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.busbud.fetch_busbud_bff", return_value=None) as bff, \
             patch("src.scrapers.busbud.Camoufox", return_value=fox) as camoufox, \
             patch("src.scrapers.busbud.human_delay_ms", return_value=0), \
             patch("src.scrapers.busbud.detect_challenge", return_value=False), \
             patch("src.scrapers.busbud.try_solve_challenge", return_value=False):
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)
        self.assertTrue(all(t.source == "busbud" for t in trips))
        self.assertEqual(bff.call_count, 1)
        camoufox.assert_called_once()

    def test_bff_data_but_unparseable_falls_back_to_browser(self):
        """BFF respondeu mas o parse deu zero -> browser assume (padrão ClickBus)."""
        session = FakeSession()
        fox, browser, context, page = mock_camoufox()
        self._trigger_napi_response(page, BUSBU_NAPI_SAMPLE)
        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.busbud.fetch_busbud_bff", return_value={"trips": []}), \
             patch("src.scrapers.busbud.Camoufox", return_value=fox), \
             patch("src.scrapers.busbud.human_delay_ms", return_value=0), \
             patch("src.scrapers.busbud.detect_challenge", return_value=False), \
             patch("src.scrapers.busbud.try_solve_challenge", return_value=False):
            trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(len(trips), 2)
        self.assertEqual(trips[0].source, "busbud")

    def test_bff_gets_session_proxies(self):
        session = FakeSession()
        captured: dict = {}

        def _fake_fetch(origin, destination, travel_date, passengers=1, proxies=None):
            captured["proxies"] = proxies
            return BUSBU_NAPI_SAMPLE

        with patch.object(_stealth_orch, "begin_search", return_value=session), \
             patch.object(_stealth_orch, "retry_direct", return_value=None), \
             patch("src.scrapers.busbud.fetch_busbud_bff", side_effect=_fake_fetch), \
             patch("src.scrapers.busbud.Camoufox"):
            self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        self.assertEqual(captured["proxies"], session.proxies)

    def test_bff_drift_recorded_on_unparseable_payload(self):
        """T1: o napi respondeu mas o parse deu zero -> evento bff_drift no
        audit; o browser assume e reporta path='browser' (T2)."""
        import tempfile

        import src.scrapers.stealth.audit as audit_mod
        from src.scrapers.stealth.audit import RotationAudit

        session = FakeSession()
        fox, browser, context, page = mock_camoufox()
        self._trigger_napi_response(page, BUSBU_NAPI_SAMPLE)
        drift_payload = {"foo": 1}  # sem "trips" -> parser zera
        with tempfile.TemporaryDirectory() as tmp:
            aud = RotationAudit(path=f"{tmp}/ev.jsonl")
            with patch.object(_stealth_orch, "begin_search", return_value=session), \
                 patch.object(_stealth_orch, "retry_direct", return_value=None), \
                 patch("src.scrapers.busbud.fetch_busbud_bff", return_value=drift_payload), \
                 patch("src.scrapers.busbud.Camoufox", return_value=fox), \
                 patch("src.scrapers.busbud.human_delay_ms", return_value=0), \
                 patch("src.scrapers.busbud.detect_challenge", return_value=False), \
                 patch("src.scrapers.busbud.try_solve_challenge", return_value=False), \
                 patch.object(audit_mod, "audit", aud):
                trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
            drift = [e for e in aud.tail(10) if e["event"] == "bff_drift"]
        self.assertEqual(len(trips), 2)
        self.assertEqual(len(drift), 1)
        self.assertEqual(drift[0]["source"], "busbud")
        self.assertEqual(drift[0]["missing_keys"], ["trips"])
        self.assertEqual(session.reports[-1].get("path"), "browser")


if __name__ == "__main__":
    unittest.main()
