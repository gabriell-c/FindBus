"""
Tests for QueroPassagemScraper.
QueroPassagem usa BFF direta 1ª + POST HTML legado de fallback (T15). Nestes
testes o caminho legado é exercitado: a chamada bloqueante roda em thread
pool e o pacing vem do orquestrador — nos testes, o orquestrador real
(rede/pacing) e a BFF (GET /search/<JWT>, ver test_queropassagem_bff.py)
são desativados.
"""
import asyncio
import unittest
from unittest.mock import patch
from datetime import date, datetime
from src.core.models import City
from src.scrapers.queropassagem import QueroPassagemScraper
from src.scrapers.stealth.orchestrator import orchestrator as _stealth_orch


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
        aliases=[],
    )


class _FakeSession:
    """Sessão sem rede: saída direta, report no-op."""
    exit_key = "direct"
    proxy_url = None
    identity = None

    @property
    def proxies(self):
        return None

    def report(self, **kwargs):
        pass


def _patch_orchestrator():
    """Desativa o orquestrador real (rede/pacing) e a BFF (T15: o caminho
    legado é o que estes testes exercitam — BFF None força o POST HTML)."""
    return [
        patch.object(_stealth_orch, "begin_search", return_value=_FakeSession()),
        patch.object(_stealth_orch, "retry_direct", return_value=None),
        patch("src.scrapers.queropassagem.fetch_qpx_bff", return_value=None),
    ]


def _run_async(coro):
    """Helper para rodar coroutine em testes síncronos."""
    return asyncio.run(coro)


class TestQueroPassagemScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = QueroPassagemScraper()
        self.origin = make_city("São Paulo", "SP")
        self.destination = make_city("Rio de Janeiro", "RJ")
        self.travel_date = date.today()

    @patch('urllib.request.urlopen')
    def test_http_error_returns_empty(self, mock_urlopen):
        """Test that HTTP errors return empty trips."""
        from urllib.error import HTTPError
        mock_urlopen.side_effect = HTTPError(None, 404, "Not Found", None, None)

        patches = _patch_orchestrator()
        for p in patches:
            p.start()
        try:
            travel_dt = datetime.combine(self.travel_date, datetime.min.time())
            trips = _run_async(self.scraper._search(self.origin, self.destination, travel_dt))
        finally:
            for p in reversed(patches):
                p.stop()
        self.assertEqual(len(trips), 0)
        mock_urlopen.assert_called_once()

    @patch('urllib.request.urlopen')
    def test_connection_error_returns_empty(self, mock_urlopen):
        """Test that connection errors return empty trips."""
        mock_urlopen.side_effect = Exception("Connection refused")

        patches = _patch_orchestrator()
        for p in patches:
            p.start()
        try:
            travel_dt = datetime.combine(self.travel_date, datetime.min.time())
            trips = _run_async(self.scraper._search(self.origin, self.destination, travel_dt))
        finally:
            for p in reversed(patches):
                p.stop()
        self.assertEqual(len(trips), 0)
        mock_urlopen.assert_called_once()

    def test_parser_without_times_returns_empty(self):
        """P08: a lista server-rendered traz só DATA (dl-partida) e preço —
        sem horários de saída/chegada NÃO se fabrica trecho: retorna []."""
        card_html = (
            '<div class="trechos dlBuscaPassagemPadrao" '
            'dl-origem="São Paulo" dl-destino="Rio de Janeiro" '
            'dl-partida="30/09/2026">'
            '<span class="preco">180,50</span>'
            '</div>'
        )
        trips = self.scraper._parse_results(card_html, self.origin, self.destination, self.travel_date)
        self.assertEqual(trips, [], "fonte sem horários não pode gerar trechos fabricados")

    def test_parser_cards_for_other_route_ignored(self):
        """Cards de outras rotas não interferem no resultado (vazio)."""
        card_html = (
            '<div class="trechos dlBuscaPassagemPadrao" '
            'dl-origem="Curitiba" dl-destino="Florianópolis" '
            'dl-partida="30/09/2026">'
            '<span class="preco">90,00</span>'
            '</div>'
        )
        trips = self.scraper._parse_results(card_html, self.origin, self.destination, self.travel_date)
        self.assertEqual(trips, [])


if __name__ == "__main__":
    unittest.main()
