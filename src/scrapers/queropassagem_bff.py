"""QueroPassagem BFF — o JSON que o front-end do site chama, sem browser.

Descoberta (2027-01, offline; ver ``docs/recon_queropassagem.md``): a página
de rota ``GET /onibus/<origem>-para-<destino>?ida=DD-MM-YYYY`` (SSR) emite
JWTs assinados (HS256, lado servidor — impossíveis de fabricar) no atributo
HTML ``data-original-searches`` (base64 de um array JSON). O payload de cada
token é ``{"gds":N,"from":<id>,"to":<id>,"date":"YYYY-MM-DD",...}``; o front
chama em seguida ``GET /search/<jwt>`` e recebe ``{"itens":[...],"source":N}``:

- ``itens[]`` com ``departure``/``arrival`` (BRT-naive,
  "YYYY-MM-DD HH:MM:SS"), ``company.name``, ``seatClass``
  (CONVENCIONAL/EXECUTIVO/SEMILEITO/LEITO...), ``price`` + ``tax``
  (obrigatório) + ``insurance`` (add-on opcional), ``availableSeats``,
  ``from``/``to`` (nome do terminal) e ``amenities[].title``;
- cidades: lista estática ``GET /js/cidades-busca/mgds_cidades_busca_org1.js``
  (~8.7k entradas, 1.9 MB) com ``nome_pesquisa`` ("sao paulo, sp - todos"),
  slug (``url``) e terminais (``filhos``).

Preço adotado no grafo: ``price + tax`` — os componentes obrigatórios da
passagem; o ``insurance`` (seguro básico, add-on ~R$ 18) fica de fora, senão
toda a comparação de mais-barato inflaria.

Zero dependência nova: curl_cffi (mesma lib das BFFs de ClickBus/Buson).
Quando a BFF falha ou zera, o caller usa o caminho legado do
``queropassagem.py`` (POST HTML — hoje só data+preço, sem horários).
"""
from __future__ import annotations

import base64
import json
import logging
import re
import time
import unicodedata
from datetime import date, datetime
from pathlib import Path

from curl_cffi import requests

from src.core.models import City, TripSegment
from src.scrapers.utils.bff_limits import BFF_HTTP_TIMEOUT_S
from src.scrapers.utils.fingerprint import (
    first_dict_sample,
    make_bff_missing_keys,
    make_shape_fingerprint,
)

log = logging.getLogger(__name__)

_BASE = "https://www.queropassagem.com.br"
# Lista estática de cidades/terminais do app (o bundle carrega o sufixo "1";
# a variante "_intern" é só p/ rotas internacionais). ~1.9 MB, muda por deploy.
_CITY_LIST_PATH = "/js/cidades-busca/mgds_cidades_busca_org1.js"
# Cache em disco (não é dado pessoal; o wipe não cobre, como malhas_cache).
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_CITY_LIST_CACHE_FILE = _PROJECT_ROOT / "data" / "qpx_cidades_cache.json"
_CITY_LIST_TTL_S = 30 * 86400  # 30 dias — a lista só muda quando o site muda

_BROWSER_HEADERS = {
    "Accept-Language": "pt-BR,pt;q=0.9",
    "Referer": f"{_BASE}/",
}

# caches de processo (limpos nos testes, padrão buson_bff)
_CITY_LIST: list[dict] | None = None
_QUERY_INDEX: dict[str, dict] | None = None   # "sao paulo, sp - todos" -> entrada
_QUERY_MISS: set[str] = set()                 # "não existe" memoizado


def _normalize(text: str) -> str:
    """'São Paulo' -> 'sao paulo' (NFD sem acentos, minúsculo, espaços colapsados)."""
    normalized = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", ascii_text.lower()).strip()


def _city_query(city: City) -> str:
    """Chave de busca na lista do site: ``sao paulo, sp - todos`` (formato
    do campo ``nome_pesquisa`` das entradas ``tipo='cidade'`` — tudo em
    minúsculo, UF sem acento)."""
    state = (city.state or "").strip().lower()
    return f"{_normalize(city.name)}, {state} - todos" if state else _normalize(city.name)


def _http(method: str, url: str, *, params: dict | None = None,
          headers: dict | None = None, proxies: dict[str, str] | None = None,
          timeout: int = BFF_HTTP_TIMEOUT_S):
    """Wrapper fino sobre o curl_cffi (fingerprint TLS do Chrome) — mesmo
    padrão das BFFs do ClickBus/Buson. Ponto único de rede p/ os testes.

    O default de ``timeout`` é o teto COMUM das BFFs (``bff_limits``),
    lido do orçamento do ``safe_search`` — nunca estoura a janela da
    tentativa."""
    kwargs: dict = {"impersonate": "chrome", "timeout": timeout}
    hdrs = {**_BROWSER_HEADERS, **(headers or {})}
    if params:
        kwargs["params"] = params
    if proxies:
        kwargs["proxies"] = proxies
    if hdrs:
        kwargs["headers"] = hdrs
    return requests.request(method, url, **kwargs)


def _load_city_list_disk() -> list[dict] | None:
    """Cache em disco da lista de cidades (TTL 30 dias; fora do TTL, None)."""
    try:
        raw = json.loads(_CITY_LIST_CACHE_FILE.read_text(encoding="utf-8"))
        if time.time() - float(raw.get("fetched_at", 0)) > _CITY_LIST_TTL_S:
            return None
        cities = raw.get("cities")
        return cities if isinstance(cities, list) else None
    except (OSError, ValueError, TypeError):
        return None


def _save_city_list_disk(cities: list[dict]) -> None:
    try:
        _CITY_LIST_CACHE_FILE.write_text(
            json.dumps({"fetched_at": time.time(), "cities": cities}),
            encoding="utf-8",
        )
    except OSError as e:
        log.debug(f"QueroPassagem BFF: não gravou cache de disco da lista ({e})")


def load_qpx_city_list(proxies: dict[str, str] | None = None) -> list[dict] | None:
    """Lista de cidades/terminais do site (estática, ~1.9 MB).

    Cache de processo + disco (TTL 30 dias); fora do TTL baixa de novo.
    Falha de download/devolve None (o caller cai no caminho legado — a
    lista só muda quando o site muda, então um re-tentar na próxima busca
    resolve).
    """
    global _CITY_LIST
    if _CITY_LIST is not None:
        return _CITY_LIST
    cities = _load_city_list_disk()
    if cities is not None:
        _CITY_LIST = cities
        return cities
    try:
        resp = _http("GET", f"{_BASE}{_CITY_LIST_PATH}",
                     headers={"Accept": "application/json"}, proxies=proxies)
    except Exception as e:
        log.warning(f"QueroPassagem BFF: lista de cidades falhou ({type(e).__name__}: {e})")
        cities = _load_city_list_disk()
        _CITY_LIST = cities
        return cities
    if resp.status_code != 200:
        log.warning(f"QueroPassagem BFF: lista de cidades HTTP {resp.status_code}")
        cities = _load_city_list_disk()
        _CITY_LIST = cities
        return cities
    try:
        cities = json.loads(resp.content)
    except ValueError:
        log.warning("QueroPassagem BFF: lista de cidades não-JSON")
        return None
    if not isinstance(cities, list) or not cities:
        log.warning("QueroPassagem BFF: lista de cidades vazia")
        return None
    _save_city_list_disk(cities)
    _CITY_LIST = cities
    return cities


def _city_slug(entry: dict) -> str | None:
    """Slug da rota p/ uma entrada ``tipo='cidade'``.

    Prefere ``filhos[0].url`` (o terminal principal — o padrão verificado
    vivo: SP=Tietê, RJ=Novo Rio; o "TODOS" da cidade tem o MESMO id do
    terminal principal, então a busca cobre a cidade inteira). Cidade sem
    terminal cadastrado cai no próprio ``url``.
    """
    filhos = entry.get("filhos") or []
    if filhos and isinstance(filhos[0], dict):
        slug = filhos[0].get("url")
        if slug:
            return str(slug)
    slug = entry.get("url")
    return str(slug) if slug else None


def resolve_qpx_route(origin: City, destination: City,
                      proxies: dict[str, str] | None = None) -> tuple[str, str] | None:
    """Resolve os slugs da rota (``from``, ``to``) na lista do site.

    Casa por ``nome_pesquisa`` (ex.: "sao paulo, sp - todos") — nome + UF,
    imune a sinônimos/alias. "Não existe" é memoizado no processo.
    """
    cities = load_qpx_city_list(proxies=proxies)
    if not cities:
        return None
    global _QUERY_INDEX
    if _QUERY_INDEX is None:
        _QUERY_INDEX = {
            str(e.get("nome_pesquisa")): e
            for e in cities
            if isinstance(e, dict) and e.get("tipo") == "cidade" and e.get("nome_pesquisa")
        }

    slugs: list[str | None] = []
    for city in (origin, destination):
        query = _city_query(city)
        if query in _QUERY_MISS:
            slugs.append(None)
            continue
        entry = _QUERY_INDEX.get(query)
        slug = _city_slug(entry) if entry else None
        if not slug:
            log.info(f"QueroPassagem BFF: cidade '{city.name}, {city.state}' fora da lista do site")
            _QUERY_MISS.add(query)
        slugs.append(slug)

    if None in slugs:
        return None
    return slugs[0], slugs[1]


def _decode_searches(b64_value: str) -> list[str]:
    """``data-original-searches`` (b64 de array JSON de JWTs) -> JWTs."""
    try:
        raw = base64.b64decode(b64_value + "=" * (-len(b64_value) % 4))
        arr = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as e:
        log.warning(f"QueroPassagem BFF: data-original-searches ilegível ({type(e).__name__})")
        return []
    return [t for t in arr if isinstance(t, str) and t.count(".") == 2]


def _pick_min_gds(jwts: list[str]) -> str | None:
    """Menor ``gds`` do payload do JWT (1 = sem conexões — busca direta).

    O front dispara todos os gds em abas separadas; o grafo FindBus monta as
    conexões sozinho, então a busca direta é o input correto. Payload ilegível
    em todos -> cai no primeiro token da lista (o app já envia em ordem).
    """
    best: tuple[int, str] | None = None
    for jwt in jwts:
        payload = jwt.split(".")[1]
        try:
            gds = int(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
                         .get("gds", 0))
        except (ValueError, IndexError, UnicodeDecodeError):
            continue
        if best is None or gds < best[0]:
            best = (gds, jwt)
    if best is not None:
        return best[1]
    return jwts[0] if jwts else None


def fetch_qpx_bff(
    origin: City,
    destination: City,
    travel_date: date | datetime,
    proxies: dict[str, str] | None = None,
) -> dict | None:
    """Busca direta na BFF do QueroPassagem (sem browser).

    Passo 1: ``GET /onibus/<slug1>-para-<slug2>?ida=DD-MM-YYYY`` (página SSR)
    -> JWT assinado do atributo ``data-original-searches``.
    Passo 2: ``GET /search/<jwt>`` -> ``{"itens": [...]}``.

    Retorna o JSON da busca quando o campo ``itens`` é uma lista (inclusive
    vazia — zero é dado legítimo do dia, não falha de transporte); None em
    qualquer falha — o caller cai no caminho legado do ``queropassagem.py``.
    """
    slugs = resolve_qpx_route(origin, destination, proxies=proxies)
    if slugs is None:
        return None
    slug_from, slug_to = slugs

    day = travel_date.date() if isinstance(travel_date, datetime) else travel_date
    route_url = f"{_BASE}/onibus/{slug_from}-para-{slug_to}"
    try:
        resp = _http("GET", route_url,
                     params={"ida": day.strftime("%d-%m-%Y")},
                     headers={"Accept": "text/html"}, proxies=proxies)
    except Exception as e:
        log.warning(f"QueroPassagem BFF: pagina de rota falhou ({type(e).__name__}: {e})")
        return None
    if resp.status_code != 200:
        log.warning(f"QueroPassagem BFF: pagina de rota HTTP {resp.status_code}")
        return None
    match = re.search(rb'data-original-searches="([^"]+)"', resp.content)
    if not match:
        log.info("QueroPassagem BFF: pagina de rota sem data-original-searches (layout mudou?)")
        return None
    jwt = _pick_min_gds(_decode_searches(match.group(1).decode("ascii", errors="ignore")))
    if not jwt:
        log.info("QueroPassagem BFF: nenhum JWT de busca na pagina de rota")
        return None

    try:
        search = _http("GET", f"{_BASE}/search/{jwt}",
                       headers={"Accept": "application/json"},
                       proxies=proxies)
    except Exception as e:
        log.warning(f"QueroPassagem BFF: /search falhou ({type(e).__name__}: {e})")
        return None
    if search.status_code != 200:
        log.warning(f"QueroPassagem BFF: /search HTTP {search.status_code}")
        return None
    try:
        data = json.loads(search.content)
    except ValueError:
        log.warning("QueroPassagem BFF: /search não-JSON")
        return None
    if not (isinstance(data, dict) and isinstance(data.get("itens"), list)):
        log.info("QueroPassagem BFF: /search sem 'itens' de lista (drift?)")
        return None
    return data


def parse_qpx_bff(
    data: dict,
    origin: City,
    destination: City,
    travel_date: date | datetime,
    booking_url: str | None = None,
) -> list[TripSegment]:
    """Extrai trechos do JSON ``GET /search/<jwt>``.

    ``price_brl = price + tax`` (componentes obrigatórios da passagem);
    ``insurance`` é add-on opcional e fica de fora. Trechos de OUTRO dia de
    partida (o ``/search`` pode trazer itens de datas vizinhas) e preços
    inválidos são descartados; duplicatas saem por (empresa, saída,
    chegada, preço, classe) — mesmo padrão das demais fontes.

    T3 (aditivo): dados já pagos pela BFF — ``terminal`` (``from`` do item,
    terminal de partida), ``amenities`` (``amenities[].title``) e
    ``seats_available`` (``availableSeats``).
    """
    if booking_url is None:
        from src.utils.booking_urls import build_queropassagem_url
        booking_url = build_queropassagem_url(origin, destination, travel_date)

    day = travel_date.date() if isinstance(travel_date, datetime) else travel_date
    trips: list[TripSegment] = []
    seen: set[tuple] = set()
    for item in data.get("itens") or []:
        if not isinstance(item, dict):
            continue
        try:
            dep = datetime.strptime(str(item.get("departure")), "%Y-%m-%d %H:%M:%S")
            arr = datetime.strptime(str(item.get("arrival")), "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            continue
        # só trechos que PARTIRAM no dia buscado (chegada pode ser +1 dia)
        if dep.date() != day or arr < dep:
            continue
        price = item.get("price")
        if not isinstance(price, (int, float)) or price <= 0:
            continue
        tax = item.get("tax")
        tax_brl = float(tax) if isinstance(tax, (int, float)) else 0.0
        price_brl = round(float(price) + tax_brl, 2)

        company = str((item.get("company") or {}).get("name") or "QueroPassagem").strip()
        bus_type = str(item.get("seatClass") or "").strip() or None
        # T3: aditivos (só quando o dado existe no payload)
        terminal = str(item.get("from") or "").strip() or None
        seats = item.get("availableSeats")
        seats_available = int(seats) if isinstance(seats, (int, float)) and seats >= 0 else None
        amenities: list[str] = []
        for am in item.get("amenities") or []:
            title = str((am or {}).get("title") or "").strip()
            if title and title not in amenities:
                amenities.append(title)

        key = (company, dep, arr, price_brl, bus_type)
        if key in seen:
            continue
        seen.add(key)

        trips.append(TripSegment(
            origin_city=origin,
            destination_city=destination,
            departure=dep,
            arrival=arr,
            price_brl=price_brl,
            bus_company=company,
            source="queropassagem",
            bus_type=bus_type,
            booking_url=booking_url,
            terminal=terminal,
            seats_available=seats_available,
            amenities=amenities,
        ))
    return trips


def _first_item_sample(data: dict) -> dict | None:
    """1 amostra de item do shape (``itens[0]``) p/ a sentinela de drift."""
    return first_dict_sample(data, "itens")


# Item 18 (fábrica): o boilerplate de hash + missing_keys é compartilhado em
# ``src/scrapers/utils/fingerprint.py`` — o hash emitido p/ o MESMO payload
# NÃO muda (mesmo extrator de amostra -> mesmo hash).

# T1: chave de topo que a BFF /search deve trazer. O BFF respondeu mas o
# parser zerou e ela está ausente => entra em missing_keys do bff_drift
# (o shape_hash captura a mudança interna dos itens).
_EXPECTED_TOP_KEYS: tuple[str, ...] = ("itens",)

shape_fingerprint = make_shape_fingerprint(_first_item_sample)
bff_missing_keys = make_bff_missing_keys(_EXPECTED_TOP_KEYS)


__all__ = [
    "fetch_qpx_bff", "parse_qpx_bff", "resolve_qpx_route",
    "load_qpx_city_list", "shape_fingerprint", "bff_missing_keys",
]
