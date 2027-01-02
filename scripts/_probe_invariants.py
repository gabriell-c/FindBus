"""Probe de invariantes (property-style) sobre parsers/builders, sem rede.

Não é teste permanente — serve à esteira de full-teste. Invariantes:
1. Builders de URL nunca produzem slug sem UF (clickbus/buser).
2. Parser DeOnibus com HTML malformado/parcial nunca quebra (retorna []).
3. Trecho válido: duração >= 0; chegada +1 dia propagada.
4. Booking URL do DeOnibus aponta sempre para deonibus.com (atribuição).
"""
import sys
from datetime import date, datetime
from pathlib import Path

# O installável do projeto (editable pth) expõe o CONTEÚDO de src/ —
# ``import src`` só resolve se a raiz do repo estiver no sys.path; rodar o
# probe como ``python scripts/_probe_invariants.py`` deixa sys.path[0] = scripts/.
# Mesmo padrão defensivo de tests/e2e_seed_cache.py.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.models import City, TripSegment
# Item 17: FONTE UNICA — o builder do clickbus é o do próprio scraper
# (``?departureDate=`` + slug_clickbus, a URL que ele navega); as cópias
# divergentes que viviam em src/utils/booking_urls.py foram removidas.
from src.scrapers.clickbus import build_clickbus_url
from src.scrapers.deonibus import build_deonibus_url, parse_deonibus_html
from src.utils.booking_urls import build_buser_url

o = City(name="A", state="MS", latitude=0, longitude=0,
         slug_clickbus="a-ms", slug_buser="a-ms")
d = City(name="B", state="SP", latitude=0, longitude=0,
         slug_clickbus="b-sp", slug_buser="b-sp")

# 1) builders: slugs SEMPRE com UF (é o UF que salva — sem UF a ClickBus
#    redireciona pra home; ?departureDate= é o parâmetro real do scraper)
assert build_clickbus_url(o, d, date(2026, 12, 29)) == \
    "https://www.clickbus.com.br/onibus/a-ms/b-sp?departureDate=2026-12-29"
assert build_buser_url(o, d, date(2026, 12, 29)) == \
    "https://www.buser.com.br/onibus/a-ms/b-sp?data=2026-12-29"

# 2) parser deonibus: entradas adversas não quebram
for bad in ["", "<html></html>",
            "<li data-gtm-travel-price='abc'></li>",
            '<li itemprop="x"><span itemprop="arrivalTime">garbage</span></li>',
            '<li data-gtm-travel-price="10.00" data-gtm-travel-date="notadate"></li>']:
    assert parse_deonibus_html(bad, o, d, date(2026, 12, 29)) == []

# 3) HTML válido mínimo: preço/empresa/chegada +1 dia
good = ('<li itemtype="https://schema.org/BusTrip" data-gtm-travel-price="100.00" '
        'data-gtm-travel-date="2026-12-29T20:00:00-03:00" data-gtm-travel-brand="X">'
        '<span itemprop="arrivalTime">14:45+1</span></li>')
ts = parse_deonibus_html(good, o, d, date(2026, 12, 29))
assert len(ts) == 1 and ts[0].price_brl == 100.0 and ts[0].source == "deonibus"
assert ts[0].arrival.date() == date(2026, 12, 30)
assert ts[0].duration_minutes >= 0

# 4) atribuição: booking_url do trecho deonibus aponta p/ deonibus.com
assert build_deonibus_url(o, d, date(2026, 12, 29)) == \
    "https://deonibus.com/passagens-de-onibus/a-ms-todos-para-b-sp-todos"

print("TODAS AS INVARIANTES OK (5 checks)")
