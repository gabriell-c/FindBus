"""Tests for ClickBusScraper.

Cobre dois caminhos:
- parse_clickbus_html() (caminho primário)
- parse_clickbus_api() (fallback)
Fetch real via Camoufox com _fetch_html e _fetch_api_data mockados.
"""
import asyncio
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from src.core.models import City
from src.scrapers.clickbus import (
    ClickBusScraper,
    build_clickbus_url,
    parse_clickbus_api,
    parse_clickbus_html,
)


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


# HTML de amostra模拟 o DOM real do ClickBus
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
        # Horários do HTML já vêm em BRT (sem conversão)
        self.assertIn("18:10", deps)
        self.assertIn("06:00", deps)

    def test_parse_html_booking_urls(self):
        trips = parse_clickbus_html(SAMPLE_HTML)
        urls = [t.get("booking_url") for t in trips if t.get("booking_url")]
        self.assertGreaterEqual(len(urls), 1)
        self.assertTrue(all("/onibus/" in u for u in urls))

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


class TestClickBusScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = ClickBusScraper()
        self.origin = make_city("Ribeirão Preto", "SP", "ribeirao-preto-sp")
        self.destination = make_city("Dourados", "MS", "dourados-ms")
        self.travel_date = date.today() + timedelta(days=7)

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

    @patch('camoufox.async_api.AsyncCamoufox')
    def test_html_path_first(self, MockCamoufox):
        """Verifica que o scraper tenta HTML primeiro."""
        from unittest.mock import AsyncMock

        mock_page = AsyncMock()
        mock_page.content = AsyncMock(return_value=SAMPLE_HTML)
        mock_page.url = "https://www.clickbus.com.br/onibus/ribeirao-preto-sp/dourados-ms?departureDate=2026-10-03"
        mock_page.goto = AsyncMock()
        mock_page.wait_for_timeout = AsyncMock()
        mock_page.wait_for_selector = AsyncMock()

        mock_fox = AsyncMock()
        mock_fox.new_page = AsyncMock(return_value=mock_page)
        mock_fox.start = AsyncMock(return_value=mock_fox)
        mock_fox.close = AsyncMock()

        MockCamoufox.return_value = mock_fox

        loop = asyncio.new_event_loop()
        try:
            trips = loop.run_until_complete(
                self.scraper._search(self.origin, self.destination, self.travel_date)
            )
            # Deve retornar trechos do HTML
            self.assertGreater(len(trips), 0)
        finally:
            loop.close()

    @patch.object(ClickBusScraper, '_fetch_html')
    @patch.object(ClickBusScraper, '_fetch_api_data')
    def test_api_fallback_when_html_empty(self, mock_api, mock_html):
        """Se HTML retornar 0 trechos, fallback para API."""
        mock_html.return_value = "<html><body></body></html>"
        mock_api.return_value = SAMPLE_API_RESPONSE

        loop = asyncio.new_event_loop()
        try:
            trips = loop.run_until_complete(
                self.scraper._search(self.origin, self.destination, self.travel_date)
            )
            self.assertEqual(len(trips), 3)
            mock_html.assert_called_once()
            mock_api.assert_called_once()
        finally:
            loop.close()

    @patch.object(ClickBusScraper, '_fetch_html')
    @patch.object(ClickBusScraper, '_fetch_api_data')
    def test_html_failure_falls_back_to_api(self, mock_api, mock_html):
        """Se HTML falhar com exceção, vai direto para API."""
        mock_html.side_effect = RuntimeError("network error")
        mock_api.return_value = SAMPLE_API_RESPONSE

        loop = asyncio.new_event_loop()
        try:
            trips = loop.run_until_complete(
                self.scraper._search(self.origin, self.destination, self.travel_date)
            )
            self.assertEqual(len(trips), 3)
            mock_html.assert_called_once()
            mock_api.assert_called_once()
        finally:
            loop.close()

    def test_fetch_failure_returns_empty(self):
        """Quando ambas as fontes falham, retorna lista vazia."""
        async def fail_html(_url):
            raise RuntimeError("HTML falhou")

        async def fail_api(_url):
            raise RuntimeError("API falhou")

        with patch.object(self.scraper, "_fetch_html", fail_html):
            with patch.object(self.scraper, "_fetch_api_data", fail_api):
                loop = asyncio.new_event_loop()
                try:
                    trips = loop.run_until_complete(
                        self.scraper._search(self.origin, self.destination, self.travel_date)
                    )
                    self.assertEqual(len(trips), 0)
                finally:
                    loop.close()

    def test_overnight_arrival_rolls_to_next_day(self):
        """Trip overnight deve chegar no dia seguinte."""
        raw = [{"departure": "23:00", "arrival": "06:00", "price": 199.90, "company": "Nocturno Express"}]
        segments = self.scraper._raw_to_segments(raw, self.origin, self.destination, self.travel_date, "https://x")
        nocturno = [t for t in segments if t.bus_company == "Nocturno Express"]
        self.assertEqual(len(nocturno), 1)
        self.assertEqual(nocturno[0].arrival.day, self.travel_date.day + 1)
        self.assertEqual(nocturno[0].arrival.hour, 6)


if __name__ == "__main__":
    unittest.main()
