"""Onda R1 — BFF generica de operadoras (``src/scrapers/operadora_bff.py``).

Hermetico (zero rede/browser): o ponto unico de rede e o ``_http`` do modulo
(padrao das BFFs da casa, ex. ``test_queropassagem_bff.py``). Os payloads
seguem os reprints do recon (docs/recon_expresso_do_sul.md, recon_
viacao_1001.md, recon_cometa.md, recon_guaira.md, recon_aguia_branca.md):

- jcatlm (Expresso do Sul / Viação 1001 / Cometa): auth 2 passos c/ TTL,
  lugares (dois shapes de envelope observados), getRoutes (diretos/noturnos/
  conexoes/fora-dia, preco c/ desconto, dedupe, deep-link c/ ids do servico);
- clickbus_whitelabel (Guaira/Danúbio Azul): v3/places aberto + BFF v6
  (departures flat c/ data de chegada +1, e o shape de marketplace parts[]);
- strapi_catalog (Águia Branca): snapshot de cobertura SEM horarios (CR-1) —
  ``fetch_operadora_bff`` devolve None honesta.

"1 test por operadora viavel" sai em ``TestPerOperadora`` (E2E fetch+parse
com a config REAL do yaml, so o HTTP e fake). Rede real, se existir, e
exclusiva p/ testes marcados ``integration`` (fora do gate rapido).
"""
import json
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.core.models import City
from src.scrapers import operadora_bff as ob
from src.scrapers.operadora_bff import (
    bff_missing_keys,
    catalog_route_slug,
    catalog_snapshot,
    fetch_catalog,
    fetch_operadora_bff,
    parse_operadora_bff,
    shape_fingerprint,
)


def make_city(name: str, state: str, slug_clickbus: str | None = None) -> City:
    return City(
        ibge_id="0",
        name=name,
        state=state,
        lat=-23.5,
        lon=-46.6,
        slug_clickbus=slug_clickbus,
    )


def _resp(status: int = 200, content: object = b"", headers: dict | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.content = content if isinstance(content, (bytes, bytearray)) else json.dumps(content).encode()
    resp.cookies = {}
    return resp


# ── fixtures (reprints encurtados dos dumps do recon) ─────────────────────


# Catálogo jcatlm — shape do dump da Cometa (``result.placesList``; "Todos"
# = nível cidade, id negativo, group 1) + shape do Expresso do Sul
# (``result`` lista direta). As duas formas valem (o parser aceita ambas).
JCATLM_ORIGINS = [
    {"id": -1, "city": "São Paulo (Todos)", "state": "SP",
     "address": "São Paulo, State of São Paulo, Brazil",
     "group": 1, "typeOfBoarding": "Localidade de Grupo"},
    {"id": 18697, "city": "São Paulo (Rod. Tietê)", "state": "SP",
     "group": 0, "typeOfBoarding": "Terminal Rodoviário"},
    {"id": 5410, "city": "Belo Horizonte - MG", "state": "MG",
     "group": 0, "typeOfBoarding": "Terminal Rodoviário"},
    {"id": 18977, "city": "Sorocaba", "state": "SP",
     "group": 0, "typeOfBoarding": "Terminal Rodoviário"},
]

JCATLM_DEST_BH = [
    {"id": -1, "city": "São Paulo (Todos)", "state": "SP",
     "group": 1, "typeOfBoarding": "Localidade de Grupo"},
    {"id": 18697, "city": "São Paulo (Rod. Tietê)", "state": "SP",
     "group": 0, "typeOfBoarding": "Terminal Rodoviário"},
    {"id": -81, "city": "Campinas - Todos", "state": "SP",
     "group": 1, "typeOfBoarding": "Localidade de Grupo"},
]


def _jcatlm_service(service_id: str, dep: str, arr: str, price, discount=None,
                   company="VIACAO COMETA S A", bus_class="SEMILEITO PREMIUM",
                   connection=None, seats=44, total=46, origin_desc="Belo Horizonte - Terminal Rodoviário") -> dict:
    return {
        "serviceId": service_id, "routeId": 1202, "brandId": 7, "group": "VIACA",
        "originId": 5410, "originDesc": origin_desc,
        "destinationId": -1, "destinationDesc": "São Paulo (Todos)",
        "lineDate": dep[:10] + "T00:00:00",
        "departureDate": dep, "arrivalDate": arr,
        "duration": {"hours": 9, "minutes": 30, "seconds": 0},
        "freeSeats": seats, "totalSeats": total,
        "price": price, "priceWithDiscount": discount,
        "discountValue": None, "class": bus_class, "company": company, "companyId": 7,
        "connection": connection, "sell": False, "bpe": False, "km": 595.1,
        "tokens": ["sig.eyJzZWF0IjoxfQ"],
    }


# Sonda viva do recon (BH->SP 09/01/2027, 22 servicos reais) + casos
# degenerados p/ o parser (conexao, fora do dia, preco invalido, noturno).
JCATLM_ROUTES = {
    "success": True,
    "result": {
        "origin": {"id": 5410, "city": "BELO HORIZONTE (RODOVIARIA) - MG", "state": "MG"},
        "destination": {"id": -1, "city": "SÃO PAULO - TODOS", "state": "SP"},
        "date": "2027-01-09T00:00:00",
        "schoolPass": {"isEligible": False, "gratuityType": 17},
        "lowestPrice": 179.99,
        "servicesList": [
            _jcatlm_service("71086", "2027-01-09T06:00:00", "2027-01-09T15:30:00",
                           199.99, discount=179.99,
                           origin_desc="Belo Horizonte - Terminal Rodoviário"),
            _jcatlm_service("71090", "2027-01-09T19:30:00", "2027-01-10T08:00:00",
                           489.99, bus_class="CAMA", seats=8, total=8),
            # conexao (escala) — fora do 1º recorte (removeConnections do front)
            _jcatlm_service("71100", "2027-01-09T07:00:00", "2027-01-09T20:00:00",
                           159.99, connection={"connectionId": 1}),
            # partida fora do dia buscado (guard T4)
            _jcatlm_service("71101", "2027-01-10T06:00:00", "2027-01-10T15:30:00", 179.99),
            # preco invalido
            _jcatlm_service("71102", "2027-01-09T08:00:00", "2027-01-09T17:00:00", 0),
        ],
    },
}

WL_DEPARTURES_PAYLOAD = {"trips": {"departures": [
    {
        "type": "direct", "price": 46.45, "discountedPrice": 46.45,
        "availableSeats": 37, "totalSeats": 42,
        "departure": {"schedule": {"date": "2027-01-11", "time": "07:50:00"},
                      "place": {"id": 2505, "name": "Campinas, SP", "slug": "campinas-sp",
                                 "terminal": "Campinas - Rodoviária"}},
        "arrival": {"schedule": {"date": "2027-01-11", "time": "09:00:00"},
                    "place": {"id": 5001, "name": "Araras, SP", "slug": "araras-sp", "terminal": ""}},
        "serviceClass": {"id": 56806, "name": "CONVENCIONAL"},
        "travelCompany": {"id": 87, "name": "Danubio Azul", "slug": "danubio-azul"},
        "options": {"busFeatures": {"airConditioning": True, "wifi": True, "bathroom": False}},
    },
    # noturno: chegada com data +1 (a data real, não inference)
    {
        "type": "direct", "price": 99.9, "discountedPrice": None,
        "availableSeats": 12, "totalSeats": 42,
        "departure": {"schedule": {"date": "2027-01-11", "time": "23:30:00"},
                      "place": {"id": 2505, "name": "Campinas, SP", "slug": "campinas-sp"}},
        "arrival": {"schedule": {"date": "2027-01-12", "time": "06:15:00"},
                    "place": {"id": 7565, "name": "Guaira, SP", "slug": "guaira-sp"}},
        "serviceClass": {"id": 56900, "name": "SEMILEITO"},
        "travelCompany": {"id": 87, "name": "Danubio Azul", "slug": "danubio-azul"},
    },
]}}

# Shape de marketplace (parts[] — parse_clickbus_api da casa; datas fora do
# raw, então o critério é data buscada + guard arr<=dep).
WL_MARKETPLACE_PAYLOAD = {"trips": [
    {"type": "direct", "price": 120.5, "discountedPrice": None, "parts": [
        {"travelCompany": {"name": "Danubio Azul"}, "serviceClass": {"name": "CONVENCIONAL"},
         "departure": {"time": "23:40"}, "arrival": {"time": "08:50"}},
    ]},
]}

AGU_CATALOG = {
    "data": [
        {"id": 57573, "slug": "/vitoria-es/rio-de-janeiro-rj", "menor_preco": "119.89",
         "duracao": "8h40min", "distancia": "420 km",
         "nome_origem": "Vitoria", "nome_destino": "Rio De Janeiro",
         "origem": {"id": 1330, "slug": "vitoria-es", "nome": "Vitoria"},
         "destino": {"id": 1381, "slug": "rio-de-janeiro-rj", "nome": "Rio De Janeiro"}},
    ],
    "meta": {"pagination": {"total": 1}},
}


class _JcatlmHttpRouter:
    """Mock do ``_http`` cobrindo a cadeia jcatlm completa (auth → oauth →
    places → getRoutes). Configura-se por caso (status/payload do getRoutes,
    shape do places). ``routes_statuses`` (lista) esgota por chamada —
    p/ simular 'primeiro getRoutes 401 (token vencido), retry 200'."""

    def __init__(self, routes_payload: object = JCATLM_ROUTES, routes_status: int = 200,
                 dest_shape: str = "list", oauth_status: int = 201,
                 routes_statuses: list[int] | None = None):
        self.routes_payload = routes_payload
        self.routes_status = routes_status
        self.routes_statuses = list(routes_statuses) if routes_statuses is not None else []
        self.dest_shape = dest_shape
        self.oauth_status = oauth_status
        self.calls: list[tuple[str, str]] = []
        self.token_calls = 0

    def __call__(self, method, url, **kw):
        self.calls.append((method, url))
        if "jcr:content.authorization.json" in url:
            return _resp(200, {"success": True, "result": {"authorizationId": "AUTH-BLOB"}})
        if "oauth/v3/login" in url:
            self.token_calls += 1
            return _resp(self.oauth_status, {"access_token": f"tok-{self.token_calls}",
                                              "token_type": "access_token", "expires_in": 3600})
        if "place/v1/searchOrigin" in url:
            return _resp(200, {"success": True, "result": JCATLM_ORIGINS})
        if "place/v1/searchDestination" in url:
            # dois shapes observados no recon (lista direta × placesList)
            body = {"success": True, "result": JCATLM_DEST_BH} \
                if self.dest_shape == "list" else {"success": True, "result": {"placesList": JCATLM_DEST_BH}}
            return _resp(200, body)
        if "route/v1/getRoutes" in url:
            status = self.routes_statuses.pop(0) if self.routes_statuses else self.routes_status
            return _resp(status, self.routes_payload)
        return _resp(404)


def _reset_caches() -> None:
    ob.reset_operadora_caches()


class BaseOperadoraTest(unittest.TestCase):
    """Isolamento de caches + disco antes/despois de cada teste."""

    def setUp(self):
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self._file_patch = patch.object(
            ob, "_JCATLM_PLACES_CACHE_FILE", Path(self._tmp.name) / "places.json")
        self._file_patch.start()
        _reset_caches()

    def tearDown(self):
        _reset_caches()
        self._file_patch.stop()
        self._tmp.cleanup()

    def _cities(self) -> tuple[City, City]:
        return make_city("Belo Horizonte", "MG"), make_city("São Paulo", "SP")


# ── jcatlm: fetch ────────────────────────────────────────────────────────


class TestJcatlmFetch(BaseOperadoraTest):
    """Cadeia auth (TTL) + lugares + getRoutes (HTTP todo fake)."""

    def setUp(self):
        super().setUp()
        self.origin, self.destination = self._cities()
        self.day = date(2027, 1, 9)
        self.router = _JcatlmHttpRouter()

    def test_full_flow_returns_getroutes_payload(self):
        with patch.object(ob, "_http", self.router):
            data = fetch_operadora_bff("expresso_do_sul", self.origin, self.destination, self.day)
        self.assertIsNotNone(data)
        self.assertEqual(len(data["result"]["servicesList"]), 5)
        # 1 bootstrap de token p/ 2 buscas de lugares (cache de processo)
        self.assertEqual(self.router.token_calls, 1)

    def test_second_fetch_reuses_token(self):
        with patch.object(ob, "_http", self.router):
            fetch_operadora_bff("expresso_do_sul", self.origin, self.destination, self.day)
            data = fetch_operadora_bff("viacao_1001", self.origin, self.destination, self.day)
        # company 4 e 2 = tokens separados (cache por company_id)
        self.assertEqual(self.router.token_calls, 2)
        self.assertIsNotNone(data)

    def test_business_400_returns_none_honest_empty(self):
        """400 'Trecho não disponível' = rota fora da malha — None (vazio
        honesto p/ o caller), NUNCA bff_drift (a BFF não 'respondeu errado')."""
        self.router = _JcatlmHttpRouter(routes_status=400,
                                        routes_payload={"message": "Trecho não disponível"})
        with patch.object(ob, "_http", self.router):
            self.assertIsNone(fetch_operadora_bff("cometa", self.origin, self.destination, self.day))

    def test_token_401_rebootstraps_once(self):
        """getRoutes 401 com token em mãos = token inválido/vencido:
        re-bootstrap (padrão napi_shared) + retry UMA vez; o resto segue
        com a sessão nova."""
        router = _JcatlmHttpRouter(routes_statuses=[401, 200])
        with patch.object(ob, "_http", router):
            data = fetch_operadora_bff("cometa", self.origin, self.destination, self.day)
        self.assertIsNotNone(data)
        self.assertEqual(router.token_calls, 2)  # bootstrap + re-bootstrap forçado

    def test_oauth_401_returns_none(self):
        router = _JcatlmHttpRouter(oauth_status=401)
        with patch.object(ob, "_http", router):
            self.assertIsNone(fetch_operadora_bff("cometa", self.origin, self.destination, self.day))

    def test_shape_drift_returns_none(self):
        self.router = _JcatlmHttpRouter(routes_payload={"success": True, "result": {"foo": 1}})
        with patch.object(ob, "_http", self.router):
            self.assertIsNone(fetch_operadora_bff("cometa", self.origin, self.destination, self.day))

    def test_catalog_only_operadora_returns_none(self):
        """aguia_branca (segments: false): fetch_operadora_bff nunca busca
        trechos — o catálogo é via fetch_catalog (testes abaixo)."""
        vitoria, juiz = make_city("Vitória", "ES"), make_city("Juiz de Fora", "MG")
        with patch.object(ob, "_http", _JcatlmHttpRouter()) as http:
            self.assertIsNone(fetch_operadora_bff("aguia_branca", vitoria, juiz, self.day))
        self.assertEqual(http.calls, [])  # nem 1 request

    def test_unknown_slug_returns_none(self):
        vitoria, juiz = self._cities()
        self.assertIsNone(fetch_operadora_bff("inexistente", vitoria, juiz, self.day))


# ── jcatlm: parser ────────────────────────────────────────────────────────


class TestJcatlmParse(BaseOperadoraTest):
    """servicesList → TripSegment (guard de dia, conexões, desconto, dedupe)."""

    def setUp(self):
        super().setUp()
        self.origin, self.destination = self._cities()
        self.day = date(2027, 1, 9)

    def test_direct_and_overnight_kept_others_dropped(self):
        trips = parse_operadora_bff("cometa", JCATLM_ROUTES, self.origin, self.destination, self.day)
        self.assertEqual(len(trips), 2)  # conexão, fora-dia e preço 0 saem
        by_dep = {t.departure.strftime("%H:%M"): t for t in trips}
        self.assertEqual(by_dep["06:00"].arrival.strftime("%Y-%m-%d %H:%M"), "2027-01-09 15:30")
        self.assertEqual(by_dep["19:30"].arrival.strftime("%Y-%m-%d %H:%M"), "2027-01-10 08:00")  # noturno
        for t in trips:
            self.assertEqual(t.source, "cometa")
            self.assertEqual(t.bus_company, "VIACAO COMETA S A")

    def test_price_prefers_discount_keeps_original(self):
        trip = parse_operadora_bff("cometa", JCATLM_ROUTES, self.origin, self.destination, self.day)[0]
        self.assertEqual(trip.price_brl, 179.99)       # priceWithDiscount
        self.assertEqual(trip.original_price_brl, 199.99)  # price cheio (aditivo T3)
        self.assertEqual(trip.bus_type, "SEMILEITO PREMIUM")
        self.assertEqual(trip.seats_available, 44)
        self.assertEqual(trip.terminal, "Belo Horizonte - Terminal Rodoviário")

    def test_booking_url_uses_service_place_ids(self):
        """Deep-link com os ids REAIS do serviço (originId/destinationId do
        payload) + data_ida em DDMMYYYY (bundle: getPromotionParam)."""
        trips = parse_operadora_bff("cometa", JCATLM_ROUTES, self.origin, self.destination, self.day)
        url = trips[0].booking_url
        self.assertEqual(url, "https://www.viacaocometa.com.br/disponibilidade"
                               "?origem_id=5410&destino_id=-1&data_ida=09012027&num_psgr=1")

    def test_empty_and_garbage(self):
        self.assertEqual(parse_operadora_bff("cometa", {}, self.origin, self.destination, self.day), [])
        self.assertEqual(parse_operadora_bff("cometa", {"result": {}}, self.origin, self.destination, self.day), [])
        garbage = {"result": {"servicesList": [None, 42, {"departureDate": "x"}]}}
        self.assertEqual(parse_operadora_bff("cometa", garbage, self.origin, self.destination, self.day), [])


# ── jcatlm: resolução de lugares ──────────────────────────────────────────


class TestJcatlmPlaces(BaseOperadoraTest):
    """resolve_jcatlm_place: nome+UF, 'Todos' > terminal, memo 'não existe',
    disk cache TTL (arquivo em tmp)."""

    def setUp(self):
        super().setUp()
        self.router = _JcatlmHttpRouter()

    def test_prefers_city_level_todos(self):
        sp = make_city("São Paulo", "SP")
        with patch.object(ob, "_http", self.router):
            self.assertEqual(ob.resolve_jcatlm_place("cometa", sp, "destination",
                                                     origin_id=5410), -1)  # "São Paulo (Todos)"

    def test_terminal_match_when_no_todos(self):
        sorocaba = make_city("Sorocaba", "SP")
        with patch.object(ob, "_http", self.router):
            self.assertEqual(ob.resolve_jcatlm_place("cometa", sorocaba, "origin"), 18977)

    def test_unknown_city_memoizes_none(self):
        """'Não existe' no catálogo é memoizado (padrão _CITY_ID_CACHE do
        FlixBus) — a 2ª chamada não volta p/ rede."""
        fantasma = make_city("Cidade Fantasma", "SP")
        with patch.object(ob, "_http", self.router) as patched:
            self.assertIsNone(ob.resolve_jcatlm_place("cometa", fantasma, "origin"))
            first_pass = sum(1 for c in patched.calls if "searchOrigin" in c[1])
            self.assertIsNone(ob.resolve_jcatlm_place("cometa", fantasma, "origin"))
            second_pass = sum(1 for c in patched.calls if "searchOrigin" in c[1])
        self.assertEqual(second_pass, first_pass)
        self.assertGreaterEqual(first_pass, 1)

    def test_dest_shape_variants(self):
        """O envelope de destinations varia entre sondas (lista × placesList)
        — os dois resolves (form de 'result' direto e .placesList)."""
        campinas = make_city("Campinas", "SP")
        router = _JcatlmHttpRouter(dest_shape="placesList")
        with patch.object(ob, "_http", router):
            self.assertEqual(ob.resolve_jcatlm_place("cometa", campinas, "destination",
                                                     origin_id=5410), -81)


# ── clickbus_whitelabel (guaira) ─────────────────────────────────────────


def _wl_router(places_calls: list | None = None, wl_payload: object = WL_DEPARTURES_PAYLOAD,
               v6_status: int = 200) -> MagicMock:
    """Mock do ``_http`` p/ o white-label (v3/places aberto + BFF v6).

    ``places_calls`` (lista) acumula os params de v3/places p/ as asserts
    de zero-rede/memoização."""
    def _http(method, url, **kw):
        if "v3/places" in url:
            params = kw.get("params") or {}
            if places_calls is not None:
                places_calls.append(params)
            if "Campinas" in params.get("name", ""):
                return _resp(200, [{"id": 2505, "name": "Campinas, SP",
                                    "slug": "campinas-sp", "state": "SP"}])
            if "Araras" in params.get("name", ""):
                return _resp(200, [{"id": 5001, "name": "Araras, SP",
                                    "slug": "araras-sp", "state": "SP"}])
            return _resp(200, [])
        if "v6/trips" in url:
            if v6_status != 200:
                return _resp(v6_status, b"")
            return _resp(200, wl_payload)
        return _resp(404)

    return MagicMock(side_effect=_http)


class TestWlFetchAndParse(BaseOperadoraTest):
    """v3/places (aberto) + BFF v6 (departures flat / parts[]) → trechos."""

    def setUp(self):
        super().setUp()
        self.origin = make_city("Campinas", "SP")
        self.destination = make_city("Araras", "SP")
        self.day = date(2027, 1, 11)
        self.places_calls: list[dict] = []

    def _router(self, **kw) -> MagicMock:
        return _wl_router(self.places_calls, **kw)

    def test_fetch_returns_departures_payload(self):
        with patch.object(ob, "_http", self._router()) as http:
            data = fetch_operadora_bff("guaira", self.origin, self.destination, self.day)
        self.assertIsNotNone(data)
        self.assertEqual(len(data["trips"]["departures"]), 2)
        # referer do white-label (o gate MFE lê origin/referer)
        v6_calls = [c for c in http.call_args_list if "v6/trips" in c.args[1]]
        headers = v6_calls[0].kwargs["headers"]
        self.assertEqual(headers["origin"], "https://danubio-braganca.clickbus.com.br")

    def test_204_gate_returns_none_browser_fallback(self):
        with patch.object(ob, "_http", self._router(v6_status=204)):
            self.assertIsNone(fetch_operadora_bff("guaira", self.origin, self.destination, self.day))

    def test_slug_fast_path_zero_network(self):
        """City com slug_clickbus preenchido não bate em v3/places."""
        origin = make_city("Campinas", "SP", slug_clickbus="campinas-sp")
        dest = make_city("Araras", "SP", slug_clickbus="araras-sp")
        with patch.object(ob, "_http", self._router()):
            data = fetch_operadora_bff("guaira", origin, dest, self.day)
        self.assertIsNotNone(data)
        self.assertEqual(self.places_calls, [])  # zero rede p/ slugs conhecidos

    def test_unknown_city_memoizes(self):
        fantasma = make_city("Cidade Fantasma", "SP")
        with patch.object(ob, "_http", self._router()) as http:
            self.assertIsNone(ob.resolve_wl_slug("guaira", fantasma))
            self.assertIsNone(ob.resolve_wl_slug("guaira", fantasma))
        self.assertEqual(len([c for c in http.call_args_list if "v3/places" in c.args[1]]), 1)

    def test_parse_departures_flat(self):
        with patch.object(ob, "_http", self._router()):
            data = fetch_operadora_bff("guaira", self.origin, self.destination, self.day)
            trips = parse_operadora_bff("guaira", data, self.origin, self.destination, self.day)
        self.assertEqual(len(trips), 2)
        diurna = trips[0]
        self.assertEqual(diurna.departure.strftime("%Y-%m-%d %H:%M"), "2027-01-11 07:50")
        self.assertEqual(diurna.arrival.strftime("%Y-%m-%d %H:%M"), "2027-01-11 09:00")
        self.assertEqual(diurna.price_brl, 46.45)
        self.assertEqual(diurna.bus_company, "Danubio Azul")
        self.assertEqual(diurna.bus_type, "CONVENCIONAL")
        self.assertEqual(diurna.seats_available, 37)
        self.assertEqual(diurna.terminal, "Campinas - Rodoviária")
        self.assertEqual(diurna.amenities, ["airConditioning", "wifi"])
        self.assertEqual(diurna.source, "guaira")
        self.assertEqual(diurna.booking_url,
                         "https://danubio-braganca.clickbus.com.br/onibus/"
                         "campinas-sp/araras-sp?departureDate=2027-01-11")
        noturno = trips[1]
        self.assertEqual(noturno.departure.strftime("%Y-%m-%d %H:%M"), "2027-01-11 23:30")
        self.assertEqual(noturno.arrival.strftime("%Y-%m-%d %H:%M"), "2027-01-12 06:15")  # data real do schedule
        self.assertIsNone(noturno.original_price_brl)  # sem desconto no payload

    def test_parse_marketplace_parts_shape(self):
        """Shape de marketplace (parts[]) cai no parse_clickbus_api da casa —
        data buscada + guard arr<=dep (+1 dia noturno)."""
        trips = parse_operadora_bff("guaira", WL_MARKETPLACE_PAYLOAD,
                                    self.origin, self.destination, self.day)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].departure.strftime("%H:%M"), "23:40")
        self.assertEqual(trips[0].arrival.strftime("%Y-%m-%d %H:%M"), "2027-01-12 08:50")
        self.assertEqual(trips[0].price_brl, 120.5)
        self.assertEqual(trips[0].source, "guaira")


# ── strapi_catalog (aguia_branca — cobertura SEM trechos, CR-1) ──────────


class TestAguiaCatalog(BaseOperadoraTest):
    """fetch_catalog/catalog_snapshot: snapshot honesto (menor_preco/duração/
    distância por rota; total=0 = ausência legítima; NUNCA horário)."""

    def setUp(self):
        super().setUp()
        self.origin = make_city("Vitória", "ES")
        self.destination = make_city("Rio de Janeiro", "RJ")

    def test_route_slug_pattern(self):
        self.assertEqual(catalog_route_slug(self.origin, self.destination),
                         "/vitoria-es/rio-de-janeiro-rj")

    def test_fetch_returns_payload_and_zero_is_honest(self):
        def _http(method, url, **kw):
            params = kw.get("params") or {}
            self.assertEqual(params.get("filters[slug]"), "/vitoria-es/rio-de-janeiro-rj")
            if "vitoria" in params["filters[slug]"]:
                return _resp(200, AGU_CATALOG)
            return _resp(200, {"data": [], "meta": {"pagination": {"total": 0}}})

        with patch.object(ob, "_http", _http):
            data = fetch_catalog("aguia_branca", self.origin, self.destination)
        self.assertEqual(data["meta"]["pagination"]["total"], 1)
        snapshot = catalog_snapshot("aguia_branca", data)
        self.assertEqual(len(snapshot), 1)
        row = snapshot[0]
        self.assertEqual(row["menor_preco"], 119.89)   # string "119.89" -> float
        self.assertEqual(row["duracao"], "8h40min")
        self.assertEqual(row["distancia"], "420 km")
        # CR-1: snapshot NUNCA carrega horário/data — não fabrica trecho
        self.assertNotIn("departure", row)
        self.assertNotIn("arrival", row)

    def test_total_zero_is_route_absent_not_failure(self):
        zero = {"data": [], "meta": {"pagination": {"total": 0}}}
        with patch.object(ob, "_http", MagicMock(side_effect=lambda *a, **k: _resp(200, zero))):
            data = fetch_catalog("aguia_branca", self.origin,
                                 make_city("Juiz de Fora", "MG"))
        self.assertEqual(data, zero)  # payload devolvido (ausência legítima), não None

    def test_menor_preco_null_stays_none(self):
        rows = catalog_snapshot("aguia_branca",
                                {"data": [{"slug": "/x/y", "menor_preco": None,
                                           "duracao": None, "distancia": None}]})
        self.assertIsNone(rows[0]["menor_preco"])


# ── sentinelas T1/O18 por plataforma ─────────────────────────────────────


class TestOperadoraFingerprint(BaseOperadoraTest):
    """shape_fingerprint/bff_missing_keys por slug (fábrica O18, dispatch
    pela plataforma da config)."""

    def test_same_payload_same_hash(self):
        import copy

        payload = json.loads(json.dumps(JCATLM_ROUTES))
        h1 = shape_fingerprint("cometa", payload)
        h2 = shape_fingerprint("cometa", copy.deepcopy(payload))
        self.assertEqual(h1, h2)
        self.assertRegex(h1, r"^[0-9a-f]{64}$")

    def test_service_shape_change_changes_hash(self):
        import copy

        mutated = copy.deepcopy(JCATLM_ROUTES)
        mutated["result"]["servicesList"][0]["newPricing"] = {"x": 1}
        self.assertNotEqual(shape_fingerprint("cometa", mutated),
                            shape_fingerprint("cometa", JCATLM_ROUTES))

    def test_missing_keys_per_platform(self):
        self.assertEqual(bff_missing_keys("cometa", JCATLM_ROUTES), [])
        self.assertEqual(bff_missing_keys("cometa", {"foo": 1}), ["success", "result"])
        self.assertEqual(bff_missing_keys("guaira", WL_DEPARTURES_PAYLOAD), [])
        self.assertEqual(bff_missing_keys("guaira", {"foo": 1}), ["trips"])
        self.assertEqual(bff_missing_keys("aguia_branca", AGU_CATALOG), [])
        self.assertEqual(bff_missing_keys("aguia_branca", {"foo": 1}), ["data"])


# ── 1 teste por operadora viável (E2E fetch+parse c/ a config REAL do yaml) ─


class TestPerOperadora(BaseOperadoraTest):
    """Cada operadora do ``operadoras:`` (yaml real) roda o E2E BFF fake:
    fetch_operadora_bff → parse_operadora_bff → Trechos com source = slug."""

    def _run_jcatlm(self, slug: str) -> list:
        origin, destination = self._cities()
        router = _JcatlmHttpRouter()
        with patch.object(ob, "_http", router):
            data = fetch_operadora_bff(slug, origin, destination, date(2027, 1, 9))
            assert data is not None, f"{slug}: BFF jcatlm devolveu None no E2E fake"
            return parse_operadora_bff(slug, data, origin, destination, date(2027, 1, 9))

    def test_op_expresso_do_sul(self):
        """Expresso do Sul (company 4): tronco JCA — trechos da marca-irmã
        (Catarinense) sao esperados (a plataforma agrega a frota do grupo;
        a cia do servico sai no payload, nao a do site)."""
        trips = self._run_jcatlm("expresso_do_sul")
        self.assertEqual(len(trips), 2)
        for t in trips:
            self.assertEqual(t.source, "expresso_do_sul")
            self.assertTrue(t.booking_url.startswith("https://www.expressodosul.com.br/resultado-de-busca"))
        self.assertEqual(trips[0].bus_company, "VIACAO COMETA S A")

    def test_op_viacao_1001(self):
        """Viação 1001 (company 2): deep-link /disponibilidade da skin."""
        trips = self._run_jcatlm("viacao_1001")
        self.assertEqual(len(trips), 2)
        for t in trips:
            self.assertEqual(t.source, "viacao_1001")
            self.assertTrue(t.booking_url.startswith("https://www.autoviacao1001.com.br/disponibilidade"))

    def test_op_cometa(self):
        """Cometa (company 7): deep-link /disponibilidade + classe/preço do
        serviço reais (a marca opera a própria frota na sonda do recon)."""
        trips = self._run_jcatlm("cometa")
        self.assertEqual(len(trips), 2)
        for t in trips:
            self.assertEqual(t.source, "cometa")
            self.assertTrue(t.booking_url.startswith("https://www.viacaocometa.com.br/disponibilidade"))

    def test_op_guaira(self):
        """Guaira (Danúbio Azul, clientId 10810): BFF v6 (departures flat) —
        trecho curto do corredor SP (recon: Campinas→Araras, prova viva)."""
        origin, destination = make_city("Campinas", "SP"), make_city("Araras", "SP")
        with patch.object(ob, "_http", _wl_router()):
            data = fetch_operadora_bff("guaira", origin, destination, date(2027, 1, 11))
            self.assertIsNotNone(data)
            trips = parse_operadora_bff("guaira", data, origin, destination, date(2027, 1, 11))
        self.assertEqual(len(trips), 2)
        for t in trips:
            self.assertEqual(t.source, "guaira")
            self.assertEqual(t.bus_company, "Danubio Azul")
            self.assertTrue(t.booking_url.startswith("https://danubio-braganca.clickbus.com.br/onibus"))

    def test_op_aguia_branca(self):
        """Águia Branca: operadora de cobertura — BFF de trechos inexistente
        (None, ZERO request — CR-1) + catálogo funcional (snapshot p/ escala)."""
        vitoria, juiz = make_city("Vitória", "ES"), make_city("Juiz de Fora", "MG")
        day = date(2027, 1, 9)
        http = MagicMock(side_effect=lambda method, url, **kw: _resp(200, AGU_CATALOG))
        with patch.object(ob, "_http", http):
            self.assertIsNone(fetch_operadora_bff("aguia_branca", vitoria, juiz, day))
            self.assertEqual(http.call_count, 0)  # sem busca de trechos (CR-1)
            payload = fetch_catalog("aguia_branca", make_city("Vitória", "ES"),
                                    make_city("Rio de Janeiro", "RJ"))
            self.assertIsNotNone(payload)
        self.assertEqual(http.call_count, 1)  # só o fetch do catálogo bateu em rede
        snapshot = catalog_snapshot("aguia_branca", payload)
        self.assertEqual(snapshot[0]["menor_preco"], 119.89)


if __name__ == "__main__":
    unittest.main()
