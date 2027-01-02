"""
Testes hermetic da BFF do DeOnibus (p10 / SearchBusTickets).

O front Next.js do DeOnibus busca serviços numa BFF pública (Plataforma10):
stops API (cidade -> id de stop) + POST /buses/SearchBusTickets. Os testes
cobrem: parser do payload amostra (dia normal, +1 dia, dedupe, inválidos),
fetch com HTTP mockado (zero rede) e a orquestração BFF 1ª -> browser
fallback no DeOnibusScraper (mesma disciplina de test_clickbus_scraper).
"""
import copy
import unittest
from datetime import date, datetime
from unittest.mock import MagicMock, patch

from src.core.models import City
from src.scrapers import deonibus_bff
from src.scrapers.deonibus import (
    DeOnibusScraper,
    build_deonibus_url,
)
from src.scrapers.deonibus_bff import (
    fetch_deonibus_bff,
    parse_deonibus_bff,
    resolve_deonibus_stop_id,
    shape_fingerprint,
)
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch
from tests.camoufox_mocks import FakeSession, mock_camoufox

# Payload amostra: serviços REAIS da BFF (captura 2027-01, SP -> RJ,
# 2027-01-08) + bordas sintéticas (preço 0, datas ausentes, duplicata).
# Datas .NET /Date(epoch-ms)/ → BRT-naive no parser.
SAMPLE_BFF = {
    "fechaSalidaSegunCultura": "2027-01-08T00:00:00.0000000",
    "nombrePadOrigenPresentacion": "São Paulo - SP",
    "nombrePadDestinoPresentacion": "Rio de Janeiro - RJ",
    "cercania": None,
    "otrasFechasBusqueda": [],
    "preciosDiarios": None,
    "combinaciones": None,
    "servicios": [
        {
            "promociones": None,
            "butacas": 7,
            "calidad": "Leito Cama",
            "idProveedorTransportista": 3283,
            "padOrigen": "Rodoviaria Tiete Sao Paulo",
            "padDestino": "Rio de Janeiro - Novo Rio",
            "idProveedor": 3283,
            "esInternacional": False,
            "datosRedireccion": {"esRedireccionable": False, "urlLogo": None, "nombreDelSitio": None},
            "fechaLlegadaSegunCultura": "08/1/2027 06:35",
            "fechaSalidaSegunCultura": "08/1/2027 00:05",
            "claveSolicitud": "01a2d1b0-df56-7a71-afa3-04aed5f6d1f8",
            "precio": 289.99,
            "precioAnteriorMayor": 0,
            "precioPorcentaje": 0,
            "estaTachado": False,
            "precioMoneda": "BRL",
            "seguro": 0.0,
            "indiceServicio": 3,
            "nombreProveedor": "Expresso do Sul",
            "nombreProveedorTransportista": "Expresso do Sul",
            "idGrupoEconomico": 0,
            "aceptaEticket": False,
            "compraHabilitada": True,
            "margemMinutosDeCompra": 30,
            "aceptaBPE": False,
            "duracionPresentacion": "06:30",
            "idBusP10": "624|100245|100240|2027-01-08T00:05:00|2027-01-08T06:35:00|3283|3283|c6858e578343a945a9148776880e2f26",
            "idServicioP10": "624|100245|100240|2027-01-08T00:05:00|2027-01-08T06:35:00|3283|3283|c6858e578343a945a9148776880e2f26|289.99|CAMA",
            "beneficios": [],
            "duracion": {"totalMinutes": 390, "totalHours": 6.5, "days": 0},
            "logo": None,
            "fechaSalida": "/Date(1799377500000)/",
            "fechaLlegada": "/Date(1799400900000)/",
        },
        {
            "promociones": None,
            "butacas": 2,
            "calidad": "Leito Cama",
            "idProveedorTransportista": 4250,
            "padOrigen": "Rodoviaria Tiete Sao Paulo",
            "padDestino": "Rio de Janeiro - Novo Rio",
            "idProveedor": 4250,
            "esInternacional": False,
            "fechaLlegadaSegunCultura": "09/1/2027 00:30",
            "fechaSalidaSegunCultura": "08/1/2027 18:00",
            "claveSolicitud": "01a2d1b0-df56-7a71-afa3-04aed5f6d1f8",
            "precio": 219.9,
            "precioAnteriorMayor": 0,
            "precioPorcentaje": 0,
            "estaTachado": False,
            "precioMoneda": "BRL",
            "seguro": 0.0,
            "indiceServicio": 12,
            "nombreProveedor": "Águia Branca",
            "nombreProveedorTransportista": "Águia Branca",
            "idGrupoEconomico": 0,
            "aceptaEticket": True,
            "compraHabilitada": True,
            "margemMinutosDeCompra": 30,
            "aceptaBPE": False,
            "duracionPresentacion": "06:30",
            "idBusP10": "624|100245|100240|2027-01-08T18:00:00|2027-01-09T00:30:00|4250|4250|aa1f",
            "idServicioP10": "624|100245|100240|2027-01-08T18:00:00|2027-01-09T00:30:00|4250|4250|aa1f|219.90|CAMA",
            "beneficios": [],
            "duracion": {"totalMinutes": 390, "totalHours": 6.5, "days": 1},
            "logo": None,
            "fechaSalida": "/Date(1799442000000)/",
            "fechaLlegada": "/Date(1799465400000)/",
        },
        {
            "promociones": None,
            "butacas": 41,
            "calidad": "Executivo",
            "idProveedorTransportista": 3317,
            "padOrigen": "Rodoviaria Tiete Sao Paulo",
            "padDestino": "Rio de Janeiro - Novo Rio",
            "idProveedor": 3317,
            "esInternacional": False,
            "fechaLlegadaSegunCultura": "08/1/2027 16:30",
            "fechaSalidaSegunCultura": "08/1/2027 10:00",
            "claveSolicitud": "01a2d1b0-df56-7a71-afa3-04aed5f6d1f8",
            "precio": 129.0,
            "precioAnteriorMayor": 0,
            "precioPorcentaje": 0,
            "estaTachado": False,
            "precioMoneda": "BRL",
            "seguro": 0.0,
            "indiceServicio": 7,
            "nombreProveedor": "Riodoce",
            "nombreProveedorTransportista": "Riodoce",
            "idGrupoEconomico": 0,
            "aceptaEticket": False,
            "compraHabilitada": True,
            "margemMinutosDeCompra": 30,
            "aceptaBPE": False,
            "duracionPresentacion": "06:30",
            "idBusP10": "624|100245|100240|2027-01-08T10:00:00|2027-01-08T16:30:00|3317|3317|bb2e",
            "idServicioP10": "624|100245|100240|2027-01-08T10:00:00|2027-01-08T16:30:00|3317|3317|bb2e|129.00|EJECUTIVO",
            "beneficios": [],
            "duracion": {"totalMinutes": 390, "totalHours": 6.5, "days": 0},
            "logo": None,
            "fechaSalida": "/Date(1799413200000)/",
            "fechaLlegada": "/Date(1799436600000)/",
        },
        # bordas sintéticas: preço 0 (pula), datas ausentes (pula), duplicata (dedupe)
        {
            "calidad": "Convencional",
            "precio": 0,
            "nombreProveedor": "Empresa Zero",
            "fechaSalida": "/Date(1799377500000)/",
            "fechaLlegada": "/Date(1799400900000)/",
        },
        {
            "calidad": "Leito",
            "precio": 150.0,
            "nombreProveedor": "Sem Data",
            "fechaSalida": None,
            "fechaLlegada": "/Date(1799400900000)/",
        },
        {
            "promociones": None,
            "butacas": 7,
            "calidad": "Leito Cama",
            "idProveedor": 3283,
            "precio": 289.99,
            "nombreProveedor": "Expresso do Sul",
            "compraHabilitada": True,
            "duracion": {"totalMinutes": 390},
            "fechaSalida": "/Date(1799377500000)/",
            "fechaLlegada": "/Date(1799400900000)/",
        },
    ],
}

EMPTY_SERVICES_BFF = dict(SAMPLE_BFF, servicios=[])

# stops API (amostra real: SP/RJ com agregador "TODAS", Curitiba sem)
SAMPLE_STOPS_SP = {"items": [
    {"id": 100245, "text": "São Paulo - SP (TODAS - BRASIL)", "nameSeo": "São-Paulo-SP", "isAgrupador": 1, "latitude": None, "longitude": None},
    {"id": 7325, "text": "Rodoviaria Tiete Sao Paulo (Sao Paulo - San Pablo - BRASIL)", "nameSeo": "Rodoviaria-Tiete-Sao-Paulo", "isAgrupador": 0, "latitude": "-23.5168913", "longitude": "-46.624804"},
]}
SAMPLE_STOPS_RJ = {"items": [
    {"id": 100240, "text": "Rio de Janeiro - RJ (TODAS - BRASIL)", "nameSeo": "Rio-de-Janeiro-RJ", "isAgrupador": 1, "latitude": None, "longitude": None},
    {"id": 2364, "text": "Rio de Janeiro - Novo Rio (Rio de Janeiro - Rio de Janeiro - BRASIL)", "nameSeo": "Rio-de-Janeiro-Novo-Rio", "isAgrupador": 0, "latitude": "-22.898699", "longitude": "-43.2094408"},
]}
SAMPLE_STOPS_CURITIBA = {"items": [
    {"id": 2362, "text": "Curitiba (Parana - Curitiba - BRASIL)", "nameSeo": "Curitiba", "isAgrupador": 0, "latitude": "-25.4270864", "longitude": "-49.2651859"},
]}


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


class FakeResp:
    def __init__(self, status_code: int = 200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeRequests:
    """Papel de ``curl_cffi.requests``: get(stops)/post(busca) sem rede.

    ``stops`` é um mapa ``term → payload`` — a resposta segue a cidade do
    ``term`` da URL (o caller resolve origem e destino com a mesma API).
    """

    def __init__(self, stops: dict, search: dict | None, search_status: int = 200):
        self.stops = stops
        self.search = search
        self.search_status = search_status
        self.get_urls: list[str] = []
        self.post_urls: list[str] = []
        self.last_post: dict | None = None

    def get(self, url: str, **kwargs) -> FakeResp:
        from urllib.parse import parse_qs, urlparse
        self.get_urls.append(url)
        term = parse_qs(urlparse(url).query)["term"][0]
        return FakeResp(200, self.stops.get(term, {"items": []}))

    def post(self, url: str, **kwargs) -> FakeResp:
        import json as _json
        self.post_urls.append(url)
        self.last_post = _json.loads(kwargs.get("data") or "{}")
        return FakeResp(self.search_status, self.search)


class TestParseDeOnibusBff(unittest.TestCase):
    """Parser do payload amostra (sem rede)."""

    def setUp(self):
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def test_parse_same_day_service(self):
        trips = parse_deonibus_bff(SAMPLE_BFF, self.origin, self.destination, self.travel_date)
        sul = [t for t in trips if t.bus_company == "Expresso do Sul"]
        self.assertEqual(len(sul), 1, "duplicata deve sair no dedupe")
        t = sul[0]
        self.assertEqual(t.departure, datetime(2027, 1, 8, 0, 5))
        self.assertEqual(t.arrival, datetime(2027, 1, 8, 6, 35))
        self.assertEqual(t.price_brl, 289.99)
        self.assertEqual(t.bus_type, "Leito Cama")
        self.assertEqual(t.source, "deonibus")
        self.assertIn("deonibus.com/passagens-de-onibus", t.booking_url)
        self.assertNotIn("clickbus.com.br", t.booking_url)

    def test_parse_next_day_arrival(self):
        trips = parse_deonibus_bff(SAMPLE_BFF, self.origin, self.destination, self.travel_date)
        aguia = [t for t in trips if t.bus_company == "Águia Branca"]
        self.assertEqual(len(aguia), 1)
        t = aguia[0]
        self.assertEqual(t.departure, datetime(2027, 1, 8, 18, 0))
        self.assertEqual(t.arrival, datetime(2027, 1, 9, 0, 30), "chegada no +1 dia")
        self.assertEqual(t.price_brl, 219.90)

    def test_parse_skips_invalid_and_dedupe(self):
        trips = parse_deonibus_bff(SAMPLE_BFF, self.origin, self.destination, self.travel_date)
        companies = [t.bus_company for t in trips]
        self.assertNotIn("Empresa Zero", companies, "preço 0 é pulado")
        self.assertNotIn("Sem Data", companies, "datas ausentes são puladas")
        self.assertEqual(len(trips), 3, "2 serviços reais + dedupe da duplicata")

    def test_parse_empty_services(self):
        trips = parse_deonibus_bff(EMPTY_SERVICES_BFF, self.origin, self.destination, self.travel_date)
        self.assertEqual(trips, [])

    def test_parse_default_booking_url(self):
        """Sem booking_url explícito, o parser usa a URL de busca DeOnibus."""
        trips = parse_deonibus_bff(SAMPLE_BFF, self.origin, self.destination, self.travel_date)
        expected = build_deonibus_url(self.origin, self.destination, self.travel_date)
        self.assertTrue(all(t.booking_url == expected for t in trips))


class TestParseDeOnibusBffAdditiveFields(unittest.TestCase):
    """T3: campos aditivos (terminal/original_price_brl/seats_available/amenities)."""

    def setUp(self):
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def test_terminal_and_seats_from_payload(self):
        trips = parse_deonibus_bff(SAMPLE_BFF, self.origin, self.destination, self.travel_date)
        sul = next(t for t in trips if t.bus_company == "Expresso do Sul")
        self.assertEqual(sul.terminal, "Rodoviaria Tiete Sao Paulo")
        self.assertEqual(sul.seats_available, 7)
        # 0/ausente não é desconto: None, não inventa
        self.assertIsNone(sul.original_price_brl)

    def test_amenities_from_beneficios_and_eticket(self):
        trips = parse_deonibus_bff(SAMPLE_BFF, self.origin, self.destination, self.travel_date)
        aguia = next(t for t in trips if t.bus_company == "Águia Branca")
        self.assertEqual(aguia.amenities, ["E-ticket"])  # aceitaEticket=True, beneficios=[]
        riodoce = next(t for t in trips if t.bus_company == "Riodoce")
        self.assertEqual(riodoce.amenities, [])  # aceitaEticket=False

    def test_original_price_when_previous_is_bigger(self):
        data = copy.deepcopy(SAMPLE_BFF)
        data["servicios"][0]["precioAnteriorMayor"] = 359.90
        trips = parse_deonibus_bff(data, self.origin, self.destination, self.travel_date)
        sul = next(t for t in trips if t.bus_company == "Expresso do Sul")
        self.assertEqual(sul.original_price_brl, 359.90)

    def test_original_price_none_when_previous_smaller(self):
        data = copy.deepcopy(SAMPLE_BFF)
        data["servicios"][0]["precioAnteriorMayor"] = 10.0  # menor que o preço atual
        trips = parse_deonibus_bff(data, self.origin, self.destination, self.travel_date)
        sul = next(t for t in trips if t.bus_company == "Expresso do Sul")
        self.assertIsNone(sul.original_price_brl)


class TestDeOnibusShapeFingerprint(unittest.TestCase):
    """T1 (consumo): hash estável do shape da BFF p10."""

    def test_same_payload_same_hash(self):
        h1 = shape_fingerprint(SAMPLE_BFF)
        h2 = shape_fingerprint(copy.deepcopy(SAMPLE_BFF))
        self.assertEqual(h1, h2)
        self.assertRegex(h1, r"^[0-9a-f]{64}$")

    def test_new_top_key_changes_hash(self):
        base = shape_fingerprint(SAMPLE_BFF)
        mutated = copy.deepcopy(SAMPLE_BFF)
        mutated["promoGlobal"] = True
        self.assertNotEqual(shape_fingerprint(mutated), base)

    def test_missing_top_key_changes_hash(self):
        base = shape_fingerprint(SAMPLE_BFF)
        mutated = copy.deepcopy(SAMPLE_BFF)
        del mutated["otrasFechasBusqueda"]
        self.assertNotEqual(shape_fingerprint(mutated), base)

    def test_service_shape_change_changes_hash(self):
        base = shape_fingerprint(SAMPLE_BFF)
        mutated = copy.deepcopy(SAMPLE_BFF)
        mutated["servicios"][0]["novaFeature"] = 1
        self.assertNotEqual(shape_fingerprint(mutated), base)


class TestFetchDeOnibusBff(unittest.TestCase):
    """Fetch com HTTP mockado — zero rede, zero browser."""

    def setUp(self):
        # cache de processo dos stops p10 (item: padrão _CITY_ID_CACHE do
        # FlixBus) — limpa p/ hermeticidade entre testes
        deonibus_bff._STOP_ID_CACHE.clear()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 8)

    def test_fetch_returns_payload_and_maps_stops(self):
        fake = FakeRequests(
            stops={"São Paulo": SAMPLE_STOPS_SP, "Rio de Janeiro": SAMPLE_STOPS_RJ},
            search=SAMPLE_BFF)
        with patch.object(deonibus_bff, "requests", fake):
            data = fetch_deonibus_bff(self.origin, self.destination, self.travel_date,
                                      proxies={"http": "http://x", "https": "http://x"})
        self.assertIsNotNone(data)
        self.assertEqual(len(data["servicios"]), len(SAMPLE_BFF["servicios"]))
        self.assertEqual(len(fake.get_urls), 2, "stops resolvidos (origem + destino)")
        self.assertIn("/stops/stops/search?term=S%C3%A3o+Paulo", fake.get_urls[0], "quote_plus: + p/ espaço")
        self.assertIn("/buses/SearchBusTickets", fake.post_urls[0])
        body = fake.last_post
        self.assertEqual(body["IdPadOrigen"], 100245)
        self.assertEqual(body["IdPadDestino"], 100240, "agregador TODAS do RJ")
        self.assertEqual(body["OrigenEsAgrupador"], 1, "TODAS = agregador")
        self.assertEqual(body["DestinoEsAgrupador"], 1, "TODAS = agregador")
        self.assertEqual(body["IdPais"], 4)
        self.assertEqual(body["IdPv"], 16805)
        self.assertEqual(body["FechaIda"], "2027-01-08")
        self.assertEqual(body["Adultos"], 1)
        self.assertIsNone(body["FechaVuelta"])

    def test_fetch_accepts_datetime_travel_date(self):
        fake = FakeRequests(
            stops={"São Paulo": SAMPLE_STOPS_SP, "Rio de Janeiro": SAMPLE_STOPS_RJ},
            search=SAMPLE_BFF)
        with patch.object(deonibus_bff, "requests", fake):
            fetch_deonibus_bff(self.origin, self.destination,
                               datetime(2027, 1, 8, 12, 0))
        self.assertEqual(fake.last_post["FechaIda"], "2027-01-08")

    def test_fetch_no_aggregator_uses_first_stop(self):
        fake = FakeRequests(
            stops={"São Paulo": SAMPLE_STOPS_SP, "Curitiba": SAMPLE_STOPS_CURITIBA},
            search=SAMPLE_BFF)
        with patch.object(deonibus_bff, "requests", fake):
            data = fetch_deonibus_bff(self.origin, make_city("Curitiba", "PR"), self.travel_date)
        self.assertIsNotNone(data)
        self.assertEqual(fake.last_post["IdPadDestino"], 2362, "1ª parada c/ o nome (ranking)")
        self.assertEqual(fake.last_post["DestinoEsAgrupador"], 0)

    def test_fetch_none_when_city_has_no_stop(self):
        fake = FakeRequests(
            stops={"São Paulo": SAMPLE_STOPS_SP, "Rio de Janeiro": {"items": []}},
            search=SAMPLE_BFF)
        with patch.object(deonibus_bff, "requests", fake):
            self.assertIsNone(fetch_deonibus_bff(self.origin, self.destination, self.travel_date))
        self.assertEqual(fake.post_urls, [], "sem stop, não faz o POST")

    def test_fetch_none_when_search_http_error(self):
        fake = FakeRequests(
            stops={"São Paulo": SAMPLE_STOPS_SP, "Rio de Janeiro": SAMPLE_STOPS_RJ},
            search={"error": "bad"}, search_status=400)
        with patch.object(deonibus_bff, "requests", fake):
            self.assertIsNone(fetch_deonibus_bff(self.origin, self.destination, self.travel_date))

    def test_fetch_none_when_search_has_no_services(self):
        fake = FakeRequests(
            stops={"São Paulo": SAMPLE_STOPS_SP, "Rio de Janeiro": SAMPLE_STOPS_RJ},
            search=EMPTY_SERVICES_BFF)
        with patch.object(deonibus_bff, "requests", fake):
            self.assertIsNone(fetch_deonibus_bff(self.origin, self.destination, self.travel_date))

    def test_resolve_stop_id_prefers_aggregator(self):
        fake = FakeRequests(stops={"São Paulo": SAMPLE_STOPS_SP}, search=SAMPLE_BFF)
        with patch.object(deonibus_bff, "requests", fake):
            result = resolve_deonibus_stop_id(self.origin)
        self.assertEqual(result, (100245, 1))

    def test_resolve_stop_id_none_on_http_error(self):
        with patch.object(deonibus_bff, "requests",
                          MagicMock(get=MagicMock(side_effect=ConnectionError("sem rede")))):
            self.assertIsNone(resolve_deonibus_stop_id(self.origin))

    def test_resolve_stop_id_second_call_hits_process_cache(self):
        """Item 6: cache de processo dos stops p10 (padrão _CITY_ID_CACHE do
        FlixBus) — a 2ª chamada da MESMA cidade não sai p/ a rede."""
        fake = FakeRequests(stops={"São Paulo": SAMPLE_STOPS_SP}, search=SAMPLE_BFF)
        with patch.object(deonibus_bff, "requests", fake):
            first = resolve_deonibus_stop_id(self.origin)
            second = resolve_deonibus_stop_id(self.origin)
        self.assertEqual(first, second)
        self.assertEqual(len(fake.get_urls), 1, "2ª chamada só no cache")

    def test_stop_id_not_found_is_memoized(self):
        """'não existe' é memoizado (idêntico ao padrão do FlixBus): a 2ª
        chamada também não sai p/ a rede."""
        fake = FakeRequests(stops={"Cidade Fantasma": {"items": []}}, search=SAMPLE_BFF)
        fantasma = make_city("Cidade Fantasma", "SP")
        with patch.object(deonibus_bff, "requests", fake):
            self.assertIsNone(resolve_deonibus_stop_id(fantasma))
            self.assertIsNone(resolve_deonibus_stop_id(fantasma))
        self.assertEqual(len(fake.get_urls), 1)

    def test_stop_id_network_failure_not_memoized(self):
        """Falha de rede NUNCA envenena o cache — a próxima chamada tenta de
        novo na rede (só 'achou' e 'não existe' ficam memoizados)."""
        failing = MagicMock(get=MagicMock(side_effect=ConnectionError("sem rede")))
        with patch.object(deonibus_bff, "requests", failing):
            self.assertIsNone(resolve_deonibus_stop_id(self.origin))
        fake = FakeRequests(stops={"São Paulo": SAMPLE_STOPS_SP}, search=SAMPLE_BFF)
        with patch.object(deonibus_bff, "requests", fake):
            self.assertEqual(resolve_deonibus_stop_id(self.origin), (100245, 1))
        self.assertEqual(len(fake.get_urls), 1, "re-tentou na rede")


class TestDeOnibusBffOrchestration(unittest.TestCase):
    """BFF 1ª → browser fallback no DeOnibusScraper (hermetic, sem rede).

    Mesma disciplina de TestClickBusOrchestration: orquestrador e BFF
    mockados; browser via mock_camoufox (ou AssertionError se aberto à toa).
    """

    def setUp(self):
        self.scraper = DeOnibusScraper()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Curitiba", "PR")
        self.travel_date = date(2027, 1, 8)
        self.url = build_deonibus_url(self.origin, self.destination, self.travel_date)

    def _search_sync_with(self, stack) -> list:
        with stack:
            return self.scraper._search_sync(self.origin, self.destination, self.travel_date)

    def test_bff_ok_returns_without_browser(self):
        """BFF ok → trechos SEM abrir browser; sessão reportada 1x."""
        session = FakeSession()
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch.object(_stealth_orch, "begin_search", return_value=session))
        stack.enter_context(patch.object(_stealth_orch, "retry_direct", return_value=None))
        stack.enter_context(patch("src.scrapers.deonibus.fetch_deonibus_bff", return_value=SAMPLE_BFF))
        stack.enter_context(patch("src.scrapers.deonibus.Camoufox",
                                 side_effect=AssertionError("BFF ok não abre browser")))
        trips = self._search_sync_with(stack)
        self.assertEqual(len(trips), 3)
        self.assertEqual(trips[0].source, "deonibus")
        self.assertEqual(session.browser_calls, 0)
        self.assertEqual(len(session.reports), 1)

    def test_bff_failure_falls_back_to_browser(self):
        """BFF None → caminho Camoufox (fluxo atual intacto)."""
        session = FakeSession()
        fox, browser, context, page = mock_camoufox(
            page_html="<li tabindex='0' itemtype='https://schema.org/BusTrip'"
            " data-gtm-travel-price='343.97' data-gtm-travel-date='2027-01-08T18:30:00-03:00'"
            " data-gtm-travel-brand='Princesa do Paraná' data-gtm-travel-variant='SemiLeito'>"
            "<span itemprop='arrivalTime'>08:35<span>+1</span></span></li>")
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch.object(_stealth_orch, "begin_search", return_value=session))
        stack.enter_context(patch.object(_stealth_orch, "retry_direct", return_value=None))
        stack.enter_context(patch("src.scrapers.deonibus.fetch_deonibus_bff", return_value=None))
        stack.enter_context(patch("src.scrapers.deonibus.Camoufox", return_value=fox))
        stack.enter_context(patch("src.scrapers.deonibus.detect_challenge", return_value=False))
        stack.enter_context(patch("src.scrapers.deonibus.human_delay_ms", return_value=0))
        trips = self._search_sync_with(stack)
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].bus_company, "Princesa do Paraná")
        self.assertEqual(trips[0].price_brl, 343.97)
        self.assertEqual(browser.new_context.call_count, 1)
        self.assertEqual(len(session.reports), 1)

    def test_bff_empty_services_falls_back_to_browser(self):
        """BFF respondeu mas 0 segmentos válidos → browser (não engole vazio)."""
        session = FakeSession()
        fox, browser, context, page = mock_camoufox(page_html="<html><body>ok</body></html>")
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch.object(_stealth_orch, "begin_search", return_value=session))
        stack.enter_context(patch.object(_stealth_orch, "retry_direct", return_value=None))
        stack.enter_context(patch("src.scrapers.deonibus.fetch_deonibus_bff", return_value=EMPTY_SERVICES_BFF))
        stack.enter_context(patch("src.scrapers.deonibus.Camoufox", return_value=fox))
        stack.enter_context(patch("src.scrapers.deonibus.detect_challenge", return_value=False))
        stack.enter_context(patch("src.scrapers.deonibus.human_delay_ms", return_value=0))
        trips = self._search_sync_with(stack)
        self.assertEqual(trips, [])
        self.assertEqual(browser.new_context.call_count, 1)

    def test_bff_gets_session_proxies(self):
        """A saída do par (proxy) é repassada à BFF — mesma coerência do ClickBus."""
        session = FakeSession()
        captured: dict = {}

        def _fake_fetch(origin, destination, travel_date, proxies=None, passengers=1):
            captured["proxies"] = proxies
            return None

        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch.object(_stealth_orch, "begin_search", return_value=session))
        stack.enter_context(patch.object(_stealth_orch, "retry_direct", return_value=None))
        stack.enter_context(patch("src.scrapers.deonibus.fetch_deonibus_bff", side_effect=_fake_fetch))
        fox, browser, context, page = mock_camoufox(page_html="<html></html>")
        stack.enter_context(patch("src.scrapers.deonibus.Camoufox", return_value=fox))
        stack.enter_context(patch("src.scrapers.deonibus.detect_challenge", return_value=False))
        stack.enter_context(patch("src.scrapers.deonibus.human_delay_ms", return_value=0))
        self._search_sync_with(stack)
        self.assertEqual(captured["proxies"], session.proxies)

    def test_bff_drift_recorded_on_unparseable_payload(self):
        """T1: BFF respondeu mas 0 segmentos -> evento bff_drift no audit
        (shape_hash + missing_keys); o fallback browser segue (e reporta
        path='browser' — T2)."""
        import tempfile

        import src.scrapers.stealth.audit as audit_mod
        from src.scrapers.stealth.audit import RotationAudit

        session = FakeSession()
        fox, browser, context, page = mock_camoufox(page_html="<html><body>ok</body></html>")
        drift_payload = {"foo": 1}  # sem "servicios" -> parser zera
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch.object(_stealth_orch, "begin_search", return_value=session))
        stack.enter_context(patch.object(_stealth_orch, "retry_direct", return_value=None))
        stack.enter_context(patch("src.scrapers.deonibus.fetch_deonibus_bff", return_value=drift_payload))
        stack.enter_context(patch("src.scrapers.deonibus.Camoufox", return_value=fox))
        stack.enter_context(patch("src.scrapers.deonibus.detect_challenge", return_value=False))
        stack.enter_context(patch("src.scrapers.deonibus.human_delay_ms", return_value=0))
        with tempfile.TemporaryDirectory() as tmp:
            aud = RotationAudit(path=f"{tmp}/ev.jsonl")
            stack.enter_context(patch.object(audit_mod, "audit", aud))
            trips = self._search_sync_with(stack)
            drift = [e for e in aud.tail(10) if e["event"] == "bff_drift"]
        self.assertEqual(trips, [])
        self.assertEqual(len(drift), 1)
        self.assertEqual(drift[0]["source"], "deonibus")
        self.assertEqual(drift[0]["missing_keys"], ["servicios"])
        self.assertEqual(drift[0]["shape_hash"], shape_fingerprint(drift_payload))
        self.assertEqual(session.reports[-1].get("path"), "browser")


if __name__ == "__main__":
    unittest.main()
