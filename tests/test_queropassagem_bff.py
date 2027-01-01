"""QueroPassagem BFF (GET /search/<JWT>) — hermetic, zero rede/browser.

Cobre o fluxo completo com a amostra real capturada na descoberta
(docs/recon_queropassagem.md; probe 2027-01, SP->Rio, 2027-01-02, BRL):

- ``parse_qpx_bff``: payload do /search -> trechos (price+tax, só partida no
  dia, dedupe, aditivos T3: terminal/amenities/seats_available);
- ``resolve_qpx_route``: lista de cidades mockada (match por
  nome_pesquisa, cache de processo + memo de "não existe");
- ``fetch_qpx_bff``: lista -> pagina de rota (JWT) -> /search, com falhas;
- orquestração em ``QueroPassagemScraper._search_sync``: BFF ok -> sem POST
  legado; BFF falhou -> POST legado (caminho atual intacto); BFF zerada ->
  evento bff_drift (T1) antes do fallback.
"""
import base64
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.core.models import City
from src.scrapers.queropassagem import QueroPassagemScraper
from src.scrapers.queropassagem_bff import (
    bff_missing_keys,
    fetch_qpx_bff,
    parse_qpx_bff,
    resolve_qpx_route,
    shape_fingerprint,
)
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch
from src.utils.booking_urls import build_queropassagem_url, get_booking_url
from tests.camoufox_mocks import FakeSession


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


def _fake_jwt(gds: int) -> str:
    """JWT sintético (header.payload.signature) com o payload da BFF qpx."""
    import base64 as b64

    def _enc(part: str) -> str:
        return b64.urlsafe_b64encode(part.encode()).decode().rstrip("=")

    payload = json.dumps({"gds": gds, "from": 1, "to": 55, "date": "2027-01-02"})
    return f"{_enc('eyJhbGciOiJIUzI1NiJ9')}.{_enc(payload)}.assinatura"


# Lista de cidades do site (trecho real de GET /js/cidades-busca/mgds_cidades_busca_org1.js):
# as entradas `tipo='cidade'` são as "TODOS" — o BFF resolve por nome_pesquisa
# e usa filhos[0].url (terminal principal; SP=Tietê, RJ=Novo Rio).
CITY_LIST = [
    {
        "id": "1",
        "nome_display": "São Paulo, SP - TODOS",
        "nome_pesquisa": "sao paulo, sp - todos",
        "url": "sao-paulo-sp",
        "tipo": "cidade",
        "filhos": [
            {"id": "1", "nome_pesquisa": "sao paulo, sp - rodoviaria do tiete",
             "url": "sao-paulo-tiete-sp", "tipo": "rodoviaria"},
            {"id": "898", "nome_pesquisa": "sao paulo, sp - barra funda",
             "url": "sao-paulo-barra-funda-sp", "tipo": "rodoviaria"},
        ],
    },
    {
        "id": "55",
        "nome_display": "Rio de Janeiro, RJ - TODOS",
        "nome_pesquisa": "rio de janeiro, rj - todos",
        "url": "rio-de-janeiro-rj",
        "tipo": "cidade",
        "filhos": [
            {"id": "55", "nome_pesquisa": "rio de janeiro, rj - novo rio",
             "url": "rio-de-janeiro-novo-rio-rj", "tipo": "rodoviaria"},
        ],
    },
    # cidade sem terminais cadastrados -> cai no proprio url
    {
        "id": "77",
        "nome_display": "Teresina, PI - TODOS",
        "nome_pesquisa": "teresina, pi - todos",
        "url": "teresina-todos-pi",
        "tipo": "cidade",
        "filhos": [],
    },
]


def _item(company: str, seat_class: str, dep: str, arr: str, price, tax,
          id_: str = "id", seats=None, from_name="São Paulo, SP - Rodoviária do Tietê",
          amenities=None) -> dict:
    return {
        "id": id_,
        "id_grp": id_[:8],
        "company": {"name": company, "logo": "https://x/logo.svg", "rating": "8,3"},
        "from": from_name,
        "to": "Rio de Janeiro, RJ - Novo Rio",
        "departure": dep,
        "arrival": arr,
        "travelDuration": " 6h 30m",
        "seatClass": seat_class,
        "price": price,
        "tax": tax,
        "insurance": 17.95,
        "availableSeats": seats,
        "withBPE": True,
        "cancellable": True,
        "recommended": False,
        "priority": 1,
        "source": 1,
        "MAO": 2,
        "lastSeats": False,
        "amenities": amenities or [
            {"icon": "airline_seat_legroom_extra", "type": "material", "title": "Apoio para o pé"},
            {"icon": "ac_unit", "type": "material", "title": "Ar-condicionado"},
            {"icon": "wc", "type": "material", "title": "Banheiro"},
        ],
        "connectionTag": False,
        "isConnection": False,
    }


# Payload real do GET /search/<jwt> (probe 2027-01-02 SP->Rio, encurtado:
# 4 classes da viagem 00:05 + chegada dia+1 + casos degenerados).
QPX_SEARCH_SAMPLE = {
    "itens": [
        _item("Expresso do Sul", "LEITO CAMA", "2027-01-02 00:05:00", "2027-01-02 06:35:00",
              199.99, 39.99, id_="26b38816c963dcca", seats=7),
        _item("Expresso do Sul", "SEMILEITO", "2027-01-02 00:05:00", "2027-01-02 06:35:00",
              163.49, 32.69, id_="22eedf61102909df", seats=16),
        _item("Águia Branca", "LEITO", "2027-01-02 00:05:00", "2027-01-02 06:35:00",
              189.91, 37.98, id_="8b9b20d155a14e34", seats=13),
        _item("Águia Branca", "LEITO INDIVIDUAL", "2027-01-02 00:05:00", "2027-01-02 06:35:00",
              199.90, 39.98, id_="39c606755168e9b0", seats=8),
        # noturno: partida no dia buscado, chegada +1 (comportamento válido)
        _item("Nova", "LEITO", "2027-01-02 23:59:00", "2027-01-03 05:59:00",
              169.00, 33.80, id_="73b6406268eddd45", seats=5),
        # duplicado do SEMILEITO (mesma chave) -> sai pelo dedupe
        _item("Expresso do Sul", "SEMILEITO", "2027-01-02 00:05:00", "2027-01-02 06:35:00",
              163.49, 32.69, id_="dup-dup-dup-dup", seats=16),
        # partida fora do dia buscado -> descartada
        _item("Nova", "SEMILEITO", "2027-01-03 05:00:00", "2027-01-03 12:00:00",
              99.90, 19.99, id_="outro-dia"),
        # preço inválido -> descartada
        _item("Nova", "SEMILEITO", "2027-01-02 05:00:00", "2027-01-02 12:00:00",
              0, 0, id_="preco-zero"),
        # horário malformado -> descartada sem estourar
        _item("Nova", "SEMILEITO", "amanha", "depois",
              99.90, 19.99, id_="data-bad"),
    ],
    "source": 1,
}


def _route_page_html(*jwts: str) -> bytes:
    attr = base64.b64encode(json.dumps(list(jwts)).encode()).decode()
    return (f'<div id="app" data-mainfo="xyz" '
            f'data-original-searches="{attr}"></div>').encode()


def _resp(status: int = 200, content: object = b"") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    if isinstance(content, (bytes, bytearray)):
        resp.content = bytes(content)
    else:
        resp.content = json.dumps(content).encode()
    return resp


class TestParseQpxBff(unittest.TestCase):
    """Parser do JSON /search (fixture real encurtada)."""

    def setUp(self):
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 2)

    def test_parse_sample_produces_segments(self):
        trips = parse_qpx_bff(QPX_SEARCH_SAMPLE, self.origin, self.destination, self.travel_date)
        # 4 classes + noturno; duplicado, outro-dia, preço 0 e data-bad saem
        self.assertEqual(len(trips), 5)
        by_company = {t.bus_company: t for t in trips if t.bus_company == "Expresso do Sul"}
        semileito = by_company["Expresso do Sul"]
        self.assertEqual(len(by_company), 1)  # dedupe deixou 1 SEMILEITO
        self.assertEqual(semileito.price_brl, 196.18)  # price + tax
        for t in trips:
            self.assertEqual(t.source, "queropassagem")
            self.assertIsNotNone(t.booking_url)

    def test_overnight_arrival_kept(self):
        """Partida 23:59 do dia buscado com chegada 05:59 (+1 dia) é trecho válido."""
        trips = parse_qpx_bff(QPX_SEARCH_SAMPLE, self.origin, self.destination, self.travel_date)
        noturno = next(t for t in trips if t.bus_company == "Nova")
        self.assertEqual(noturno.departure.strftime("%Y-%m-%d %H:%M"), "2027-01-02 23:59")
        self.assertEqual(noturno.arrival.strftime("%Y-%m-%d %H:%M"), "2027-01-03 05:59")
        self.assertIsNone(noturno.departure.tzinfo)  # BRT-naive (pipeline)

    def test_prices_are_price_plus_tax(self):
        """O seguro (insurance) é add-on opcional e NÃO entra no preço do grafo."""
        trips = parse_qpx_bff(QPX_SEARCH_SAMPLE, self.origin, self.destination, self.travel_date)
        leito = next(t for t in trips if t.bus_type == "LEITO CAMA")
        self.assertEqual(leito.price_brl, 239.98)  # 199.99 + 39.99
        self.assertNotEqual(leito.price_brl, round(199.99 + 39.99 + 17.95, 2))

    def test_additive_fields(self):
        """T3: terminal/amenities/seats_available vêm do payload (aditivos)."""
        trips = parse_qpx_bff(QPX_SEARCH_SAMPLE, self.origin, self.destination, self.travel_date)
        leito = next(t for t in trips if t.bus_type == "LEITO CAMA")
        self.assertEqual(leito.terminal, "São Paulo, SP - Rodoviária do Tietê")
        self.assertEqual(leito.amenities, ["Apoio para o pé", "Ar-condicionado", "Banheiro"])
        self.assertEqual(leito.seats_available, 7)
        # item sem availableSeats -> None (não inventa)
        no_seats = parse_qpx_bff(
            {"itens": [_item("X", "CONVENCIONAL", "2027-01-02 05:00:00",
                             "2027-01-02 12:00:00", 50.0, 10.0, seats=None)]},
            self.origin, self.destination, self.travel_date,
        )[0]
        self.assertIsNone(no_seats.seats_available)

    def test_booking_url_uses_route_deep_link(self):
        trips = parse_qpx_bff(QPX_SEARCH_SAMPLE, self.origin, self.destination, self.travel_date)
        url = trips[0].booking_url
        self.assertEqual(url, build_queropassagem_url(self.origin, self.destination, self.travel_date))
        self.assertIn("/onibus/", url)
        self.assertIn("?ida=02-01-2027", url)

    def test_empty_and_garbage_payloads(self):
        self.assertEqual(parse_qpx_bff({}, self.origin, self.destination, self.travel_date), [])
        self.assertEqual(
            parse_qpx_bff({"itens": []}, self.origin, self.destination, self.travel_date), [])
        garbage = {"itens": [None, 42, "x", {"departure": None}]}
        self.assertEqual(parse_qpx_bff(garbage, self.origin, self.destination, self.travel_date), [])


class TestResolveQpxRoute(unittest.TestCase):
    """Slugs da rota via a lista de cidades do site (HTTP mockado)."""

    def setUp(self):
        import src.scrapers.queropassagem_bff as mod

        self.mod = mod
        self._tmp = tempfile.TemporaryDirectory()
        # isola o cache de disco (o teste NUNCA toca data/qpx_cidades_cache.json real)
        self._cache_patch = patch.object(
            mod, "_CITY_LIST_CACHE_FILE",
            Path(self._tmp.name) / "cidades_cache.json",
        )
        self._cache_patch.start()
        mod._CITY_LIST = None
        mod._QUERY_INDEX = None
        mod._QUERY_MISS.clear()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")

    def tearDown(self):
        self._cache_patch.stop()
        self._tmp.cleanup()

    def _mock_http(self) -> MagicMock:
        def _http(method, url, **_kw):
            if "cidades-busca" in url:
                return _resp(200, CITY_LIST)
            return _resp(404)

        mock = MagicMock(side_effect=_http)
        return mock

    def test_resolves_terminal_slugs(self):
        """filhos[0].url é o padrão verificado vivo (Tietê/Novo Rio)."""
        with patch("src.scrapers.queropassagem_bff._http", self._mock_http()):
            self.assertEqual(resolve_qpx_route(self.origin, self.destination),
                             ("sao-paulo-tiete-sp", "rio-de-janeiro-novo-rio-rj"))

    def test_city_without_terminals_uses_city_slug(self):
        teresina = make_city("Teresina", "PI")
        with patch("src.scrapers.queropassagem_bff._http", self._mock_http()):
            self.assertEqual(resolve_qpx_route(teresina, teresina),
                             ("teresina-todos-pi", "teresina-todos-pi"))

    def test_unknown_city_returns_none_and_memoizes(self):
        fantasma = make_city("Cidade Fantasma", "SP")
        with patch("src.scrapers.queropassagem_bff._http", self._mock_http()) as http:
            self.assertIsNone(resolve_qpx_route(fantasma, self.destination))
            self.assertIsNone(resolve_qpx_route(fantasma, self.destination))
        self.assertEqual(http.call_count, 1)  # 2ª chamada não volta p/ rede

    def test_list_unavailable_returns_none(self):
        with patch("src.scrapers.queropassagem_bff._http",
                   return_value=_resp(503)) as http:
            self.assertIsNone(resolve_qpx_route(self.origin, self.destination))
        http.assert_called_once()


class TestFetchQpxBff(unittest.TestCase):
    """Fluxo lista -> pagina de rota (JWT) -> /search (HTTP mockado)."""

    def setUp(self):
        import src.scrapers.queropassagem_bff as mod

        mod._CITY_LIST = CITY_LIST
        mod._QUERY_INDEX = None
        mod._QUERY_MISS.clear()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date(2027, 1, 2)

    def _mock_http(self, *, route_html: bytes = _route_page_html(_fake_jwt(3), _fake_jwt(1)),
                   route_status: int = 200, search_payload: object = QPX_SEARCH_SAMPLE,
                   search_status: int = 200) -> MagicMock:
        def _http(method, url, **kw):
            if "cidades-busca" in url:
                return _resp(200, CITY_LIST)
            if "/onibus/" in url:
                self.assertEqual((kw.get("params") or {}).get("ida"), "02-01-2027")
                return _resp(route_status, route_html)
            if "/search/" in url:
                return _resp(search_status, search_payload)
            return _resp(404)

        return MagicMock(side_effect=_http)

    def test_full_flow_returns_search_payload(self):
        with patch("src.scrapers.queropassagem_bff._http", self._mock_http()) as http:
            data = fetch_qpx_bff(self.origin, self.destination, self.travel_date)
        self.assertIsNotNone(data)
        self.assertEqual(len(data["itens"]), 9)
        # /search usa o JWT de MENOR gds (1 = busca direta, sem conexões)
        search_calls = [c for c in http.call_args_list if "/search/" in c.args[1]]
        self.assertEqual(len(search_calls), 1)
        jwt_used = search_calls[0].args[1].rsplit("/search/", 1)[1]
        seg = jwt_used.split(".")[1]
        payload = base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4)).decode()
        self.assertEqual(json.loads(payload)["gds"], 1)

    def test_no_searches_attribute_returns_none(self):
        html = b'<div data-mainfo="xyz"></div>'
        with patch("src.scrapers.queropassagem_bff._http", self._mock_http(route_html=html)):
            self.assertIsNone(fetch_qpx_bff(self.origin, self.destination, self.travel_date))

    def test_route_page_http_error_returns_none(self):
        with patch("src.scrapers.queropassagem_bff._http", self._mock_http(route_status=404)):
            self.assertIsNone(fetch_qpx_bff(self.origin, self.destination, self.travel_date))

    def test_search_http_error_returns_none(self):
        with patch("src.scrapers.queropassagem_bff._http", self._mock_http(search_status=404)):
            self.assertIsNone(fetch_qpx_bff(self.origin, self.destination, self.travel_date))

    def test_empty_itens_still_returns_payload(self):
        """itens vazios é zero LEGÍTIMO do dia (não é falha) — o drift fica
        no orquestrador (BFF respondeu, parser zerou), não aqui."""
        empty = {"itens": [], "source": 1}
        with patch("src.scrapers.queropassagem_bff._http", self._mock_http(search_payload=empty)):
            data = fetch_qpx_bff(self.origin, self.destination, self.travel_date)
        self.assertEqual(data, empty)

    def test_search_payload_without_itens_returns_none(self):
        with patch("src.scrapers.queropassagem_bff._http",
                   self._mock_http(search_payload={"foo": 1})):
            self.assertIsNone(fetch_qpx_bff(self.origin, self.destination, self.travel_date))

    def test_unknown_city_skips_all_http(self):
        import src.scrapers.queropassagem_bff as mod

        mod._QUERY_MISS.clear()
        mod._QUERY_INDEX = None
        self.destination = make_city("Cidade Fantasma", "RJ")
        with patch("src.scrapers.queropassagem_bff._http", self._mock_http()) as http:
            self.assertIsNone(fetch_qpx_bff(self.origin, self.destination, self.travel_date))
        self.assertFalse(any("/onibus/" in c.args[1] for c in http.call_args_list))


class TestQpxBffOrchestration(unittest.TestCase):
    """_search_sync: BFF 1ª -> POST legado só quando a BFF não entrega trechos."""

    def setUp(self):
        self.scraper = QueroPassagemScraper()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = datetime(2027, 1, 2, 0, 0)
        import src.scrapers.queropassagem_bff as mod

        mod._CITY_LIST = CITY_LIST
        mod._QUERY_INDEX = None
        mod._QUERY_MISS.clear()

    def _start_common(self, session: FakeSession) -> tuple:
        """Desativa orquestrador (rede/pacing) + captura o mock do urlopen.

        A sessão é de saída DIRETA (proxy_url=None): com proxy, o POST legado
        usaria ``build_opener`` (outro alvo) e vazaria p/ a rede real.
        Devolve (sessão, mock_urlopen, handles de parar).
        """
        session = FakeSession(identity=None, exit_key="direct", proxy_url=None)
        p_retry = patch.object(_stealth_orch, "retry_direct", return_value=None)
        p_urlopen = patch("urllib.request.urlopen")
        urlopen_mock = p_urlopen.start()
        p_retry.start()
        handles = (p_retry, p_urlopen)
        return session, urlopen_mock, handles

    def test_bff_ok_returns_without_legacy_post(self):
        """BFF ok -> trechos SEM o POST HTML legado; sessão reportada p/ 'bff'."""
        session = FakeSession()
        session, urlopen, handles = self._start_common(session)
        try:
            with patch.object(_stealth_orch, "begin_search", return_value=session), \
                 patch("src.scrapers.queropassagem.fetch_qpx_bff",
                       return_value=QPX_SEARCH_SAMPLE) as bff:
                trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        finally:
            for p in reversed(handles):
                p.stop()
        self.assertEqual(len(trips), 5)
        self.assertEqual(bff.call_count, 1)
        urlopen.assert_not_called()  # o POST HTML legado nem foi tentado
        self.assertEqual(len(session.reports), 1)
        self.assertEqual(session.reports[0].get("path"), "bff")
        self.assertFalse(session.reports[0].get("zero_results", False))

    def test_bff_failure_falls_back_to_legacy_post(self):
        """BFF None -> POST legado (caminho atual) assume; falha HTTP -> []."""
        session = FakeSession()
        from urllib.error import HTTPError

        session, urlopen, handles = self._start_common(session)
        urlopen.side_effect = HTTPError(None, 404, "Not Found", None, None)
        try:
            with patch.object(_stealth_orch, "begin_search", return_value=session), \
                 patch("src.scrapers.queropassagem.fetch_qpx_bff", return_value=None) as bff:
                trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
        finally:
            for p in reversed(handles):
                p.stop()
        self.assertEqual(trips, [])
        self.assertEqual(bff.call_count, 1)
        urlopen.assert_called_once()
        self.assertTrue(session.reports[-1].get("zero_results"))

    def test_bff_data_but_unparseable_records_drift(self):
        """T1: /search respondeu mas o parse deu zero -> evento bff_drift no
        audit (shape_hash + missing_keys) antes do fallback legado."""
        import src.scrapers.stealth.audit as audit_mod
        from src.scrapers.stealth.audit import RotationAudit

        session = FakeSession()
        drift_payload = {"foo": 1}  # sem "itens" -> parser zera
        session, urlopen, handles = self._start_common(session)
        urlopen.side_effect = Exception("connection refused")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                aud = RotationAudit(path=f"{tmp}/ev.jsonl")
                with patch.object(_stealth_orch, "begin_search", return_value=session), \
                     patch("src.scrapers.queropassagem.fetch_qpx_bff", return_value=drift_payload), \
                     patch.object(audit_mod, "audit", aud):
                    trips = self.scraper._search_sync(self.origin, self.destination, self.travel_date)
                drift = [e for e in aud.tail(10) if e["event"] == "bff_drift"]
        finally:
            for p in reversed(handles):
                p.stop()
        self.assertEqual(trips, [])
        self.assertEqual(len(drift), 1)
        self.assertEqual(drift[0]["source"], "queropassagem")
        self.assertEqual(drift[0]["missing_keys"], ["itens"])
        self.assertEqual(drift[0]["shape_hash"], shape_fingerprint(drift_payload))
        self.assertEqual(session.reports[-1].get("path"), "browser")


class TestQpxShapeFingerprint(unittest.TestCase):
    """T1 (consumo): hash estável do shape do /search."""

    def setUp(self):
        self.payload = json.loads(json.dumps(QPX_SEARCH_SAMPLE))  # cópia

    def test_same_payload_same_hash(self):
        import copy

        h1 = shape_fingerprint(self.payload)
        h2 = shape_fingerprint(copy.deepcopy(self.payload))
        self.assertEqual(h1, h2)
        self.assertRegex(h1, r"^[0-9a-f]{64}$")

    def test_new_top_key_changes_hash(self):
        import copy

        mutated = copy.deepcopy(self.payload)
        mutated["cursor"] = None
        self.assertNotEqual(shape_fingerprint(mutated), shape_fingerprint(self.payload))

    def test_item_shape_change_changes_hash(self):
        import copy

        mutated = copy.deepcopy(self.payload)
        mutated["itens"][0]["new_pricing"] = {"x": 1}
        self.assertNotEqual(shape_fingerprint(mutated), shape_fingerprint(self.payload))

    def test_missing_keys(self):
        self.assertEqual(bff_missing_keys(QPX_SEARCH_SAMPLE), [])
        self.assertEqual(bff_missing_keys({"foo": 1}), ["itens"])
        self.assertEqual(bff_missing_keys(None), ["itens"])


class TestQpxBookingUrl(unittest.TestCase):
    """Deep-link GET real da página de rota (T15)."""

    def setUp(self):
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")

    def test_build_url_format(self):
        url = build_queropassagem_url(self.origin, self.destination, date(2027, 1, 2))
        self.assertEqual(url,
                         "https://www.queropassagem.com.br/onibus/"
                         "sao-paulo-sp-para-rio-de-janeiro-rj?ida=02-01-2027")

    def test_get_booking_url_wired(self):
        url = get_booking_url("queropassagem", self.origin, self.destination,
                              datetime(2027, 1, 2))
        self.assertEqual(url, build_queropassagem_url(self.origin, self.destination, date(2027, 1, 2)))

    def test_slug_override_wins(self):
        self.origin = self.origin.model_copy(update={"slug_queropassagem": "sao-paulo-tiete-sp"})
        url = build_queropassagem_url(self.origin, self.destination, "02/01/2027")
        self.assertIn("/onibus/sao-paulo-tiete-sp-para-rio-de-janeiro-rj?ida=02-01-2027", url)


if __name__ == "__main__":
    unittest.main()
