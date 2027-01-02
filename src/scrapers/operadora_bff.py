"""Onda R1 — BFF generica de operadoras com caminho BFF viavel, orientada a CONFIG.

Um config por operadora em ``settings.operadoras`` (``config/default_settings.yaml``,
secao ``operadoras:`` — as 8 fontes de ``sources:`` seguem inalteradas).
Cada config tem uma ``platform`` e as BFFs falam as APIs que o recon documentou:

- **``jcatlm``** (Expresso do Sul, Viação 1001, Cometa — recon
  ``docs/recon_expresso_do_sul.md``, ``recon_viacao_1001.md``, ``recon_cometa.md``):
  plataforma white-label da JCA Holding ("Wemobi", 1 API ``api.jcatlm.com.br``
  por ``x-site-company-id`` — a mesma descoberta de classe do Buson/BusBud,
  1 modulo cobre o tronco SP/PR/RS/SC/MG do grupo; expandir marca = 1 linha
  de config). Cadeia:
  1. ``GET {site_base}{skin_path}/jcr:content.authorization.json?clear=1``
     (export AEM publico) → ``result.authorizationId``;
  2. ``POST /oauth/v3/login`` (``client_credentials``, header ``Authorization``
     cru + ``x-site-company-id``) → ``access_token`` (TTL 3600s — cache de
     processo, padrão O8 da casa);
  3. ``GET /place/v1/searchOrigin`` (358 locais estaticos do grupo) +
     ``GET /place/v1/searchDestination?originId=`` (destinos dependentes da
     origem — matriz de rotas da operadora);
  4. ``POST /route/v1/getRoutes`` (``{origin:int, destination:int,
     departureDate:"YYYY-MM-DD", availability:true, SalePlatform:"SITES-UTP"}``
     + headers ``client_id``/``access_token``/``x-site-company-id``/
     ``version:"2"``) → ``result.servicesList[]`` c/ horarios + preço +
     cia + classe + assentos. 400 de negócio ("Trecho não disponível") =
     rota fora da malha → [] honesto (o caller cai no browser, que zera
     igualmente — nunca ``bff_drift``).
- **``clickbus_whitelabel``** (Guaira = Viação Danúbio Azul/Grupo Vida,
  recon ``docs/recon_guaira.md``): portal white-label da ClickBus
  (``clientId`` proprio, slugs ClickBus). BFF v6 (mesma API da fonte
  ``clickbus`` da casa, outro ``clientId`` + referer do white-label) sujeita
  ao gate MFE (204 com ``st-cb-px`` sintético — o fallback Camoufox lê a
  página SSR, que embute o JSON em ``__NEXT_DATA__``); autocomplete
  ``GET /web/api/v3/places`` ABERTO (sem gate — o recon passou com curl_cffi
  puro). Parser reusa o ``parse_clickbus_api`` da casa (shape v6
  ``parts[]``) + o shape flat ``trips.departures[]`` da página white-label.
- **``strapi_catalog``** (Águia Branca, recon ``docs/recon_aguia_branca.md``):
  catálogo JSON unauth (Strapi, 13k rotas) — snapshot de marketing
  (``menor_preco``/``duracao``/``distancia`` por rota, ``menor_preco`` raro).
  **Sem data/horários — critério CR-1: não fecha trecho válido no grafo.**
  O motor de tarifas real (horários + preço por data) é SÓ HTML (form
  Spring ``farefinder`` + CSRF + typeahead) — caminho browser fica p/ R2.
  Por isso esta operadora entra com ``segments: false``: só o fetch do
  catálogo é exposto (``fetch_catalog``/``catalog_snapshot``).

Anti-bot: nada no caminho BFF dos alvos (recons: sem DataDome/CF/WS no
jcatlm; o jcatlm é a única "porta" — token client_credentials, zero
credencial de usuário). Ritmo em rede real é o pacer/stealth da casa
(``safe_search`` → ``pacer.wait_for_slot`` por fonte) — este módulo NUNCA
faz burst; o teto de timeout é o ``bff_limits`` (O1), igual às BFFs da casa.

Zero dependência nova: curl_cffi (mesma lib das BFFs de ClickBus/Buson).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

from curl_cffi import requests

from src.config import settings
from src.core.models import City, TripSegment
from src.scrapers.clickbus import parse_clickbus_api
from src.scrapers.utils.bff_limits import BFF_HTTP_TIMEOUT_S
from src.scrapers.utils.fingerprint import (
    first_dict_sample,
    make_bff_missing_keys,
    make_shape_fingerprint,
)
from src.scrapers.utils.stealth import _clickbus_bff_headers

log = logging.getLogger(__name__)

# ── jcatlm (plataforma JCA Holding — os campos sao da PLATAFORMA, nao da marca) ──
_JCATLM_API = "https://api.jcatlm.com.br"
# client_id publico da plataforma (inputs hidden AEM de todas as skins — o
# recon confirmou o MESMO valor nas 3 marcas sondadas). Drift muda o shape
# antes: a sentinela T1 (fingerprint) cobre; sonda p/ o doctor fica p/ R2.
_JCATLM_CLIENT_ID = "52a68031-74aa-4635-9eb0-448f699d5be5"
_JCATLM_AUTH_FILE = "jcr:content.authorization.json"
_JCATLM_OAUTH_PATH = "/oauth/v3/login"
_JCATLM_ROUTES_PATH = "/route/v1/getRoutes"
# TTL do access_token: expires_in 3600s nas 3 marcas — margem de 60s p/ não
# segurar token vencido (padrão O8; expiração em UTC-epoch, ver src/utc.py).
_JCATLM_TOKEN_TTL_S = 3600
_JCATLM_TOKEN_MARGIN_S = 60
# Catálogo de lugares: estático do grupo (358 locais, não muda por busca) —
# cache de disco TTL 30d (mesma política do qpx_cidades_cache.json: dado
# publico, o ``findbus wipe`` não cobre).
_JCATLM_PLACES_TTL_S = 30 * 86400
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_JCATLM_PLACES_CACHE_FILE = _PROJECT_ROOT / "data" / "jcatlm_places_cache.json"

# ── clickbus_whitelabel (mesma BFF v6 da fonte clickbus da casa, outro clientId) ──
_CLICKBUS_BFF_HOST = "https://bff.clickbus.com"
_CLICKBUS_PLACES_FIELDS = "id,name,slug,useGroupByCity,city,state,isNotPlace"

# caches de processo (nomeados p/ os testes limparem — padrão buson_bff/qpx)
_JCATLM_TOKENS: dict[int, tuple[str, float]] = {}  # company_id -> (token, expires_at)
_JCATLM_TOKENS_LOCK = threading.Lock()
_JCATLM_PLACES: dict[tuple, list] = {}             # ("o", cid) / ("d", cid, origin_id)
_JCATLM_PLACE_RESOLVED: dict[tuple, int | None] = {}  # (cid, kind, nome, uf, origin_id|None)
_WL_SLUGS: dict[tuple, str | None] = {}            # (client_id, nome, uf) -> slug


def operadora_config(slug: str):
    """Config da operadora ``slug`` (``settings.operadoras``) — None se ausente."""
    return settings.operadoras.get(slug)


def reset_operadora_caches() -> None:
    """Limpa os caches de processo do modulo (tokens jcatlm, lugares, slugs).

    Os testes usam antes/despois de cada fluxo; a prod nunca chama
    (o reset so perde o TTL — sem efeito de segurança).
    """
    with _JCATLM_TOKENS_LOCK:
        _JCATLM_TOKENS.clear()
    _JCATLM_PLACES.clear()
    _JCATLM_PLACE_RESOLVED.clear()
    _WL_SLUGS.clear()


def _normalize(text: str) -> str:
    """'São Paulo' -> 'sao paulo' (NFD sem acentos, minúsculo, colapsado)."""
    normalized = unicodedata.normalize("NFD", text or "")
    ascii_text = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", ascii_text.lower()).strip()


def _http(method: str, url: str, *, params: dict | None = None,
          json_body: dict | None = None, headers: dict | None = None,
          proxies: dict[str, str] | None = None,
          timeout: int = BFF_HTTP_TIMEOUT_S):
    """Wrapper fino sobre o curl_cffi (fingerprint TLS do Chrome) — mesmo
    padrão das BFFs da casa (buson_bff/qpx). Ponto unico de rede p/ testes.

    O default de ``timeout`` é o teto COMUM das BFFs (``bff_limits``, O1) —
    nunca estoura a janela da tentativa do ``safe_search``.
    """
    kwargs: dict = {"impersonate": "chrome", "timeout": timeout}
    hdrs = dict(headers or {})
    if json_body is not None:
        hdrs.setdefault("Content-Type", "application/json")
        kwargs["data"] = json.dumps(json_body)
    if params:
        kwargs["params"] = params
    if proxies:
        kwargs["proxies"] = proxies
    if hdrs:
        kwargs["headers"] = hdrs
    return requests.request(method, url, **kwargs)


def _day_of(travel_date: date | datetime) -> date:
    """Data de calendário local (BRT) da busca — o backend pode passar datetime."""
    return travel_date.date() if isinstance(travel_date, datetime) else travel_date


def _parse_jcatlm_datetime(value: object) -> datetime | None:
    """ISO do .NET ('2027-01-09T09:00:00'; tolera espaço) p/ datetime BRT-naive.

    Sem o campo ou fora do formato devolve None (o parser descarta o
    serviço — nunca fabrica horário, regra CR-1 da casa).
    """
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace(" ", "T", 1))
    except ValueError:
        return None


# ═══════════════════════════════════════════════════════════════════════
# jcatlm — auth (2 passos, TTL) + lugares + getRoutes
# ═══════════════════════════════════════════════════════════════════════

def _jcatlm_auth_bootstrap(slug: str, proxies: dict | None) -> str | None:
    """Passo 1: export AEM publico da skin → ``result.authorizationId``."""
    cfg = operadora_config(slug)
    if cfg is None or cfg.company_id is None or not cfg.site_base or not cfg.skin_path:
        log.warning(f"{slug}: config jcatlm incompleta (company_id/site_base/skin_path) — BFF indisponível")
        return None
    try:
        resp = _http("GET", f"{cfg.site_base}{cfg.skin_path}/{_JCATLM_AUTH_FILE}",
                      params={"clear": "1"}, proxies=proxies)
    except Exception as e:
        log.warning(f"{slug}: jcatlm authorization.json falhou ({type(e).__name__}: {e})")
        return None
    if resp.status_code != 200:
        log.warning(f"{slug}: jcatlm authorization.json HTTP {resp.status_code} — usando browser")
        return None
    try:
        payload = json.loads(resp.content)
    except ValueError:
        log.warning(f"{slug}: jcatlm authorization.json não-JSON — usando browser")
        return None
    auth_id = ((payload.get("result") or {}) if isinstance(payload, dict) else {}).get("authorizationId")
    if not auth_id:
        log.warning(f"{slug}: jcatlm authorization.json sem authorizationId (drift AEM?) — usando browser")
        return None
    return str(auth_id)


def _jcatlm_token(slug: str, proxies: dict | None = None, force: bool = False) -> str | None:
    """Passo 2: OAuth client_credentials (sem credencial de usuário) → token.

    Cache de processo por ``company_id`` com TTL em UTC-epoch (padrão O8 —
    o token vale 3600s; 401/403 na API invalida e força re-bootstrap).
    """
    cfg = operadora_config(slug)
    company_id = cfg.company_id if cfg else None
    if company_id is None:
        return None
    now = time.time()
    if not force:
        with _JCATLM_TOKENS_LOCK:
            cached = _JCATLM_TOKENS.get(company_id)
            if cached and cached[1] > now:
                return cached[0]

    auth_id = _jcatlm_auth_bootstrap(slug, proxies)
    if not auth_id:
        return None
    headers = {"Authorization": auth_id, "x-site-company-id": str(company_id)}
    try:
        resp = _http("POST", f"{_JCATLM_API}{_JCATLM_OAUTH_PATH}",
                     json_body={"grant_type": "client_credentials"},
                     headers=headers, proxies=proxies)
    except Exception as e:
        log.warning(f"{slug}: jcatlm /oauth/v3/login falhou ({type(e).__name__}: {e})")
        return None
    if resp.status_code not in (200, 201):
        log.warning(f"{slug}: jcatlm /oauth/v3/login HTTP {resp.status_code} — usando browser")
        return None
    try:
        payload = json.loads(resp.content)
    except ValueError:
        log.warning(f"{slug}: jcatlm /oauth/v3/login não-JSON — usando browser")
        return None
    token = (payload or {}).get("access_token")
    if not token:
        log.warning(f"{slug}: jcatlm /oauth/v3/login sem access_token — usando browser")
        return None
    expires_in = (payload or {}).get("expires_in")
    ttl = _JCATLM_TOKEN_TTL_S if not isinstance(expires_in, (int, float)) else int(expires_in)
    ttl = max(300, min(ttl, _JCATLM_TOKEN_TTL_S)) - _JCATLM_TOKEN_MARGIN_S
    with _JCATLM_TOKENS_LOCK:
        _JCATLM_TOKENS[company_id] = (str(token), now + ttl)
    log.debug(f"{slug}: jcatlm token novo (company {company_id}, TTL ~{ttl}s)")
    return str(token)


def _jcatlm_headers(cfg, token: str) -> dict[str, str]:
    """Headers EXT da plataforma (recon: client_id + access_token em header
    proprio + x-site-company-id; getRoutes/getVehicles somam version:"2")."""
    return {
        "client_id": _JCATLM_CLIENT_ID,
        "access_token": token,
        "x-site-company-id": str(cfg.company_id),
        "version": "2",
    }


def _jcatlm_places_result(payload: dict | None) -> list | None:
    """Extrai a lista de lugares do envelope — o shape variou entre sondas
    (``result`` lista direta no Expresso do Sul; ``result.placesList`` no
    dump da Cometa). Aceita os dois; shape desconhecido → None."""
    if not isinstance(payload, dict):
        return None
    result = payload.get("result")
    if isinstance(result, list):
        return result
    if isinstance(result, dict):
        for key in ("placesList", "places", "list"):
            value = result.get(key)
            if isinstance(value, list):
                return value
    return None


def _load_jcatlm_places_disk() -> dict | None:
    """Cache de disco do catálogo (TTL 30d; fora do TTL, None — padrão qpx)."""
    try:
        raw = json.loads(_JCATLM_PLACES_CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if time.time() - float(raw.get("fetched_at", 0)) > _JCATLM_PLACES_TTL_S:
        return None
    return raw


def _save_jcatlm_places_disk(mutate: callable) -> None:
    """Salva a cache de disco com a seção atual (best-effort — nunca quebra)."""
    raw = _load_jcatlm_places_disk()
    if raw is None:
        raw = {"fetched_at": time.time(), "origins": {}, "destinations": {}}
    mutate(raw)
    raw["fetched_at"] = time.time()
    try:
        _JCATLM_PLACES_CACHE_FILE.write_text(
            json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        log.debug(f"operadora jcatlm: cache de disco de lugares não gravada ({e})")


def _jcatlm_fetch_places(slug: str, kind: str, origin_id: int | None,
                         token: str, proxies: dict | None) -> list | None:
    """Baixa a lista de lugares (origin: catálogo completo; destination:
    filtrada por origem — matriz de rotas da operadora)."""
    cfg = operadora_config(slug)
    headers = _jcatlm_headers(cfg, token)
    if kind == "origin":
        url, params = f"{_JCATLM_API}/place/v1/searchOrigin", None
    else:
        if origin_id is None:
            log.warning(f"{slug}: jcatlm searchDestination exige originId — usando browser")
            return None
        url, params = f"{_JCATLM_API}/place/v1/searchDestination", {"originId": origin_id}
    try:
        resp = _http("GET", url, params=params, headers=headers, proxies=proxies)
    except Exception as e:
        log.warning(f"{slug}: jcatlm places ({kind}) falhou ({type(e).__name__}: {e})")
        return None
    if resp.status_code != 200:
        log.warning(f"{slug}: jcatlm places ({kind}) HTTP {resp.status_code} — usando browser")
        return None
    try:
        payload = json.loads(resp.content)
    except ValueError:
        log.warning(f"{slug}: jcatlm places ({kind}) não-JSON — usando browser")
        return None
    entries = _jcatlm_places_result(payload)
    if entries is None:
        # `result: null` é legítimo p/ searchDestination sem matriz — mas o
        # caller (resolve) trata como "lista vazia": não fabrica cidade.
        return []
    return entries


def _jcatlm_load_places(slug: str, kind: str, origin_id: int | None,
                        token: str, proxies: dict | None) -> list | None:
    """Cache de processo + disco (TTL 30d) da lista de lugares."""
    cfg = operadora_config(slug)
    company_id = cfg.company_id if cfg is not None else None
    if company_id is None:
        return None
    cache_key = ("o", company_id) if kind == "origin" else ("d", company_id, origin_id)
    if cache_key in _JCATLM_PLACES:
        return _JCATLM_PLACES[cache_key]

    def from_disk():
        raw = _load_jcatlm_places_disk()
        if not raw:
            return None
        if kind == "origin":
            return raw.get("origins", {}).get(str(company_id))
        return (raw.get("destinations", {}).get(str(company_id), {}) or {}).get(str(origin_id))

    entries = from_disk()
    if entries is not None:
        _JCATLM_PLACES[cache_key] = entries
        return entries

    entries = _jcatlm_fetch_places(slug, kind, origin_id, token, proxies)
    if entries is None:
        return None
    if kind == "origin":
        def _mut(raw): raw.setdefault("origins", {})[str(company_id)] = entries
    else:
        def _mut(raw):
            raw.setdefault("destinations", {}).setdefault(str(company_id), {})[str(origin_id)] = entries
    _save_jcatlm_places_disk(_mut)
    _JCATLM_PLACES[cache_key] = entries
    return entries


def _jcatlm_place_name_variants(entry: dict) -> list[str]:
    """Variantes comparáveis do nome do lugar (o campo varia entre sondas:
    ``city`` 'PORTO ALEGRE (RODOVIARIA) - RS' / 'Campinas - Todos'; o dump
    da Cometa usa ``localityOriginName`` no ranking). Sempre em minúsculas
    ASCII (``_normalize``)."""
    raw = str(entry.get("city") or entry.get("localityOriginName") or "")
    variants = [raw]
    # sufixo " - Todos" / " - UF" (ex.: "Campinas - Todos", "BELO HORIZONTE - MG")
    without_suffix = re.sub(r"\s*-\s*(Todos|[A-Za-z]{2})\s*$", "", raw)
    # parênteses de terminal (ex.: "São Paulo (Rod. Tietê)" -> "São Paulo")
    without_paren = re.sub(r"\s*\([^)]*\)", "", without_suffix).strip()
    variants += [without_suffix, without_paren]
    return [_normalize(v) for v in variants]


def resolve_jcatlm_place(slug: str, city: City, kind: str = "origin",
                         origin_id: int | None = None,
                         proxies: dict[str, str] | None = None) -> int | None:
    """Resolve o ``id`` (Int32) jcatlm de uma cidade do FindBus.

    Casa por nome (variantes acima) + UF; quando há mais de um candidato,
    prioriza o nível cidade ("Todos"/``Localidade de Grupo`` — id negativo,
    padrão Tietê/Novo-Rio da casa) e memoiza inclusive o "não existe"
    (padrão ``_CITY_ID_CACHE`` do FlixBus). Destination depende da origem
    (matriz de rotas) — ``origin_id`` já resolvida.
    """
    cfg = operadora_config(slug)
    if cfg is None or cfg.platform != "jcatlm" or cfg.company_id is None:
        return None
    key = (cfg.company_id, kind, _normalize(city.name),
           (city.state or "").upper(), origin_id)
    if key in _JCATLM_PLACE_RESOLVED:
        return _JCATLM_PLACE_RESOLVED[key]

    token = _jcatlm_token(slug, proxies)
    if token is None:
        return None
    entries = _jcatlm_load_places(slug, kind, origin_id, token, proxies)
    if entries is None:
        return None  # fetch falhou: não memoiza (a próxima busca re-tenta)

    target = _normalize(city.name)
    uf = (city.state or "").upper()
    best_id: int | None = None
    best_score = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        entry_id = entry.get("id")
        if not isinstance(entry_id, int):
            continue
        entry_uf = str(entry.get("state") or "").upper()
        if uf and entry_uf and entry_uf != uf:
            continue
        if not any(target and variant == target for variant in _jcatlm_place_name_variants(entry)):
            continue
        # nível cidade ("Todos" / Localidade de Grupo / id negativo) cobre a
        # cidade inteira — priorizado sobre o terminal (padrão da casa).
        city_level = (entry.get("group") == 1
                      or entry.get("typeOfBoarding") == "Localidade de Grupo"
                      or entry_id < 0)
        score = 2 + (1 if entry_uf and entry_uf == uf else 0) + (1 if city_level else 0)
        if score > best_score:
            best_score, best_id = score, entry_id
    if best_score >= 3:  # nome é obrigatório (2); estado ou nível cidade completa
        _JCATLM_PLACE_RESOLVED[key] = best_id
        log.debug(f"{slug}: jcatlm '{city.name}, {city.state}' -> {best_id} ({kind})")
    else:
        log.info(f"{slug}: jcatlm cidade '{city.name}, {city.state}' fora do catálogo ({kind})")
        _JCATLM_PLACE_RESOLVED[key] = None
    return best_id if best_score >= 3 else None


def fetch_jcatlm_bff(slug: str, origin: City, destination: City,
                     travel_date: date | datetime,
                     proxies: dict[str, str] | None = None,
                     passengers: int = 1) -> dict | None:
    """Busca direta na API jcatlm (sem browser): token (TTL) → lugares →
    ``POST /route/v1/getRoutes``.

    Retorna o JSON da busca (``{success, result:{servicesList, ...}}``) ou
    None em qualquer falha/vazio — o caller cai no caminho browser do
    ``operadora.py``. 401/403 no getRoutes = token inválido: re-bootstrap
    e re-tenta UMA vez (padrão ``napi_shared``); 400 de negócio
    ("Trecho não disponível" = rota fora da malha da operadora) é
    vazio honesto, não drift.

    (``passengers`` não entra no body jcatlm — a API busca 1 pax; o nº de
    passageiros só vai no deep-link de booking, que o parser monta.)
    """
    del passengers  # documentado no docstring acima
    cfg = operadora_config(slug)
    if cfg is None or cfg.platform != "jcatlm":
        log.warning(f"{slug}: plataforma não jcatlm — BFF jcatlm indisponível")
        return None
    day = _day_of(travel_date)

    token = _jcatlm_token(slug, proxies)
    if token is None:
        return None
    origin_id = resolve_jcatlm_place(slug, origin, "origin", proxies=proxies)
    if origin_id is None:
        return None
    dest_id = resolve_jcatlm_place(slug, destination, "destination",
                                   origin_id=origin_id, proxies=proxies)
    if dest_id is None:
        log.info(f"{slug}: jcatlm '{destination.name}' não alcançável de '{origin.name}' — rota fora da malha")
        return None

    body = {
        "origin": origin_id,
        "destination": dest_id,
        "departureDate": day.isoformat(),
        "availability": True,
        "SalePlatform": "SITES-UTP",
    }
    headers = _jcatlm_headers(cfg, token)
    resp = _http("POST", f"{_JCATLM_API}{_JCATLM_ROUTES_PATH}",
                 json_body=body, headers=headers, proxies=proxies)
    if resp.status_code in (401, 403):
        log.info(f"{slug}: jcatlm getRoutes HTTP {resp.status_code} (token inválido) — re-bootstrap")
        new_token = _jcatlm_token(slug, proxies, force=True)
        if new_token is None:
            return None
        headers = _jcatlm_headers(cfg, new_token)
        try:
            resp = _http("POST", f"{_JCATLM_API}{_JCATLM_ROUTES_PATH}",
                         json_body=body, headers=headers, proxies=proxies)
        except Exception as e:
            log.warning(f"{slug}: jcatlm getRoutes (retry pós re-bootstrap) falhou ({type(e).__name__}: {e})")
            return None
    if resp.status_code != 200:
        # 400 = validação .NET honesta ("Trecho não disponível" / tipo de
        # campo) — rota fora da malha ou config drift: [] não é bff_drift.
        log.warning(f"{slug}: jcatlm getRoutes HTTP {resp.status_code} — usando browser")
        return None
    try:
        data = json.loads(resp.content)
    except ValueError:
        log.warning(f"{slug}: jcatlm getRoutes não-JSON — usando browser")
        return None
    services = ((data.get("result") or {}).get("servicesList")) if isinstance(data, dict) else None
    if not data.get("success") or not isinstance(services, list):
        log.info(f"{slug}: jcatlm getRoutes sem servicesList (drift?) — usando browser")
        return None
    return data


def parse_jcatlm_bff(data: dict, origin: City, destination: City,
                     travel_date: date | datetime, slug: str,
                     passengers: int = 1) -> list[TripSegment]:
    """Trechos do ``result.servicesList[]`` p/ o shape da casa (TripSegment).

    - só trechos DIRETOS (``connection == null`` — as conexões ficam fora
      do 1º recorte, igual ao filtro ``removeConnections`` do front);
    - guard de dia (T4): só serviços que PARTIRAM no dia buscado
      (chegada noturna +1 dia é legítima);
    - preço = ``priceWithDiscount`` quando não nula (desconto de
      antecipação; ``original_price_brl`` guarda o preço cheio) — caso
      contrário ``price``;
    - dedupe por (empresa, saída, chegada, classe, preço);
    - aditivos T3 (só quando existem no payload): ``seats_available``
      (``freeSeats``) e ``terminal`` (``originDesc``).
    """
    cfg = operadora_config(slug)
    day = _day_of(travel_date)
    result = (data or {}).get("result") or {}
    services = result.get("servicesList") if isinstance(result, dict) else None
    if not isinstance(services, list):
        return []
    trips: list[TripSegment] = []
    seen: set[tuple] = set()
    for svc in services:
        if not isinstance(svc, dict) or svc.get("connection") is not None:
            continue
        dep = _parse_jcatlm_datetime(svc.get("departureDate"))
        arr = _parse_jcatlm_datetime(svc.get("arrivalDate"))
        if dep is None or arr is None or arr < dep or dep.date() != day:
            continue
        discount = svc.get("priceWithDiscount")
        price = discount if isinstance(discount, (int, float)) and discount > 0 else svc.get("price")
        if not isinstance(price, (int, float)) or price <= 0:
            continue
        price_brl = round(float(price), 2)
        original_brl = round(float(svc.get("price")), 2) if (
            isinstance(discount, (int, float)) and discount > 0
            and isinstance(svc.get("price"), (int, float))
        ) else None
        company = str(svc.get("company") or slug).strip() or slug
        bus_type = str(svc.get("class") or "").strip() or None
        seats = svc.get("freeSeats")
        seats_available = int(seats) if isinstance(seats, (int, float)) and seats >= 0 else None
        terminal = str(svc.get("originDesc") or "").strip() or None
        key = (company, dep, arr, price_brl, bus_type)
        if key in seen:
            continue
        seen.add(key)

        booking_url = None
        origin_id = svc.get("originId")
        dest_id = svc.get("destinationId")
        if cfg is not None and cfg.site_base and isinstance(origin_id, int) and isinstance(dest_id, int):
            booking_url = (
                f"{cfg.site_base}{cfg.results_path}"
                f"?origem_id={origin_id}&destino_id={dest_id}"
                f"&data_ida={day.strftime('%d%m%Y')}&num_psgr=1"  # a BFF JCA busca 1 pax (param explicitamente descartado — low adversarial R1)
            )

        trips.append(TripSegment(
            origin_city=origin,
            destination_city=destination,
            departure=dep,
            arrival=arr,
            price_brl=price_brl,
            bus_company=company,
            source=slug,
            bus_type=bus_type,
            booking_url=booking_url,
            terminal=terminal,
            seats_available=seats_available,
            original_price_brl=original_brl,
        ))
    return trips


# ═══════════════════════════════════════════════════════════════════════
# clickbus_whitelabel — autocomplete v3 (aberto) + BFF v6 (gate MFE)
# ═══════════════════════════════════════════════════════════════════════

def resolve_wl_slug(slug: str, city: City, proxies: dict[str, str] | None = None) -> str | None:
    """Slug ClickBus da cidade p/ o portal white-label (clientId da config).

    Fast-path zero-rede: o City já com ``slug_clickbus`` (catálogo da casa —
    os slugs white-label SAO slugs ClickBus, recon guaira: guaira-sp,
    campinas-sp…). Sem, o autocomplete ABERTO (sem gate)
    ``GET /web/api/v3/places?clientId=…&name=…`` casa nome + UF e
    memoiza (inclusive o "não existe").
    """
    direct = getattr(city, "slug_clickbus", None)
    if direct:
        return str(direct)
    cfg = operadora_config(slug)
    client_id = cfg.clickbus_client_id if cfg else None
    if client_id is None:
        return None
    key = (client_id, _normalize(city.name), (city.state or "").upper())
    if key in _WL_SLUGS:
        return _WL_SLUGS[key]
    try:
        resp = _http(
            "GET", f"{_CLICKBUS_BFF_HOST}/web/api/v3/places",
            params={"clientId": client_id, "name": city.name, "limit": 9,
                    "fields": _CLICKBUS_PLACES_FIELDS},
            proxies=proxies,
        )
    except Exception as e:
        log.warning(f"{slug}: v3/places falhou ({type(e).__name__}: {e}) — usando browser")
        return None
    if resp.status_code != 200:
        log.warning(f"{slug}: v3/places HTTP {resp.status_code} — usando browser")
        return None
    try:
        items = json.loads(resp.content)
    except ValueError:
        log.warning(f"{slug}: v3/places não-JSON — usando browser")
        return None
    if not isinstance(items, list):
        return None

    target = _normalize(city.name)
    uf = (city.state or "").upper()
    best: str | None = None
    for item in items:
        if not isinstance(item, dict):
            continue
        item_slug = str(item.get("slug") or "").strip()
        if not item_slug:
            continue
        # "Guaira, SP" -> "guaira" (o sufixo ", UF" é da exibição do v3)
        base = _normalize(re.sub(r",\s*[A-Za-z]{2}\s*$", "", str(item.get("name") or "")))
        if not target or base != target:
            continue
        item_uf = str(item.get("state") or "").upper()
        if uf and item_uf and item_uf != uf:
            continue
        best = item_slug
        if not (uf and item_uf and item_uf == uf):
            continue  # com UF exato em mãos, só para ali
    _WL_SLUGS[key] = best
    if best:
        log.debug(f"{slug}: v3/places '{city.name}, {city.state}' -> {best}")
    else:
        log.info(f"{slug}: cidade '{city.name}, {city.state}' fora do autocomplete do white-label (clientId {client_id})")
    return best


def fetch_wl_bff(slug: str, origin: City, destination: City,
                 travel_date: date | datetime,
                 proxies: dict[str, str] | None = None,
                 passengers: int = 1,
                 identity_seed: int | None = None) -> dict | None:
    """Busca direta na BFF v6 do portal white-label (clientId da operadora).

    Slugs via ``resolve_wl_slug`` → ``GET /web/api/v6/trips?from&to&
    departureDate&clientId`` com headers MFE da casa (``fp-cb``/``st-cb-px``
    determinísticos por identidade) + origin/referer do white-label. A BFF
    costuma devolver **204** com o fingerprint sintético (gate MFE —
    comportamento documentado da fonte clickbus): nesse caso None → o
    fallback Camoufox lê a página SSR (JSON embutido, à prova de gate).
    """
    del passengers  # a v6 não carrega nº de passageiros na URL (só no booking)
    cfg = operadora_config(slug)
    if cfg is None or cfg.platform != "clickbus_whitelabel":
        log.warning(f"{slug}: plataforma não clickbus_whitelabel — BFF wl indisponível")
        return None
    if not (cfg.clickbus_client_id and cfg.white_label_base):
        log.warning(f"{slug}: config white-label incompleta (clickbus_client_id/white_label_base)")
        return None
    day = _day_of(travel_date)
    from_slug = resolve_wl_slug(slug, origin, proxies=proxies)
    to_slug = resolve_wl_slug(slug, destination, proxies=proxies)
    if not from_slug or not to_slug:
        return None

    headers = dict(_clickbus_bff_headers(identity_seed))
    headers["origin"] = cfg.white_label_base
    headers["referer"] = f"{cfg.white_label_base}/"
    try:
        resp = _http(
            "GET",
            f"{_CLICKBUS_BFF_HOST}/web/api/v6/trips",
            params={"from": from_slug, "to": to_slug,
                    "departureDate": day.isoformat(),
                    "clientId": cfg.clickbus_client_id},
            headers=headers,
            proxies=proxies,
        )
    except Exception as e:
        log.warning(f"{slug}: BFF v6 (wl) falhou ({type(e).__name__}: {e}) — usando browser")
        return None
    if resp.status_code == 204 or resp.status_code != 200 or not resp.content:
        log.info(f"{slug}: BFF v6 (wl) devolveu {resp.status_code} (gate MFE) — usando browser SSR")
        return None
    try:
        data = json.loads(resp.content)
    except ValueError:
        log.warning(f"{slug}: BFF v6 (wl) não-JSON — usando browser")
        return None
    trips = data.get("trips") if isinstance(data, dict) else None
    if isinstance(trips, dict):
        if not isinstance(trips.get("departures"), list):
            log.info(f"{slug}: BFF v6 (wl) sem departures (drift?) — usando browser")
            return None
    elif not isinstance(trips, list):
        log.info(f"{slug}: BFF v6 (wl) sem 'trips' (drift?) — usando browser")
        return None
    return data


def _wl_departure_to_raw(dep: dict, travel_date: date | datetime) -> dict | None:
    """Um ``trips.departures[]`` (shape flat do white-label / SSR) p/ o raw
    que o converter de segmentos consome (o mesmo que ``parse_clickbus_api``
    devolve p/ o shape de marketplace — os dois shapes coexistem na v6).

    As datas do ``schedule`` (``YYYY-MM-DD``) vão em ``_wl_dep_date``/
    ``_wl_arr_date`` e o converter faz o guard de dia (T4) + o +1 de
    noturno SEM fabricar: sem datas no payload, a data buscada é a base
    (a BFF buscou por ela) e o guard ``arrival <= departure`` vira +1 dia.
    """
    if not isinstance(dep, dict):
        return None
    del travel_date
    dep_sched = ((dep.get("departure") or {}).get("schedule") or {})
    arr_sched = ((dep.get("arrival") or {}).get("schedule") or {})
    dep_time = str(dep_sched.get("time") or "")[:5]
    arr_time = str(arr_sched.get("time") or "")[:5]
    if not dep_time or not arr_time:
        return None
    # desconto: ``discountedPrice`` só vale quando existe e > 0 (o ``price``
    # cheio vai em original_price — MESMO critério do jcatlm priceWithDiscount)
    discount = dep.get("discountedPrice")
    if isinstance(discount, (int, float)) and discount > 0:
        price = discount
        original_price = dep.get("price")
    else:
        price = dep.get("price")
        original_price = None
    if not isinstance(price, (int, float)) or price <= 0:
        return None
    company = str(((dep.get("travelCompany") or {}).get("name")) or "ClickBus").strip() or "ClickBus"
    bus_type = str(((dep.get("serviceClass") or {}).get("name")) or "").strip() or None
    terminal = str(((dep.get("departure") or {}).get("place") or {}).get("terminal") or "").strip() or None
    seats = dep.get("availableSeats")
    amenities = [str(k) for k, v in (((dep.get("options") or {}).get("busFeatures") or {}).items()) if v]
    return {
        "departure": dep_time,
        "arrival": arr_time,
        "price": float(price),
        "company": company,
        "bus_type": bus_type,
        "trip_type": str(dep.get("type") or "direct"),
        "stops": [],
        # extras internos (só o converter lê; não vazam p/ o raw da casa)
        "_wl_dep_date": str(dep_sched.get("date") or "") or None,
        "_wl_arr_date": str(arr_sched.get("date") or "") or None,
        "_wl_original_price": original_price if isinstance(original_price, (int, float)) else None,
        "_wl_dep_slug": str(((dep.get("departure") or {}).get("place") or {}).get("slug") or ""),
        "_wl_arr_slug": str(((dep.get("arrival") or {}).get("place") or {}).get("slug") or ""),
        "_wl_terminal": terminal,
        "_wl_seats": int(seats) if isinstance(seats, (int, float)) and seats >= 0 else None,
        "_wl_amenities": amenities,
    }


def _wl_raws_to_segments(raws: list[dict], origin: City, destination: City,
                         travel_date: date | datetime, slug: str,
                         base: str | None) -> list[TripSegment]:
    """Converter comum dos dois shapes v6 p/ TripSegment (source = slug).

    Datas: shape flat traz ``_wl_dep_date``/``_wl_arr_date`` (schedule do
    white-label) — o guard T4 descarta partida fora do dia buscado e o
    noturno sai da data de chegada real; shape de marketplace (parts[],
    datas fora do raw da casa) usa a data buscada + o guard ``arr <= dep``.
    Booking = deep-link do portal white-label com os slugs do próprio
    payload (sem slugs, sem URL — não fabrica).
    """
    day = _day_of(travel_date)
    segments: list[TripSegment] = []
    seen: set[tuple] = set()
    for raw in raws:
        try:
            dep_h, dep_m = map(int, raw["departure"].split(":"))
            arr_h, arr_m = map(int, raw["arrival"].split(":"))
        except (KeyError, TypeError, ValueError):
            continue
        dep_date_iso = raw.get("_wl_dep_date")
        if dep_date_iso:
            try:
                dep_day = date.fromisoformat(dep_date_iso)
            except ValueError:
                dep_day = day
            if dep_day != day:
                continue  # T4: só trechos que partiram no dia buscado
        else:
            dep_day = day
        arr_date_iso = raw.get("_wl_arr_date")
        if arr_date_iso:
            try:
                arr_day = date.fromisoformat(arr_date_iso)
            except ValueError:
                arr_day = dep_day
        else:
            arr_day = dep_day
        departure = datetime(dep_day.year, dep_day.month, dep_day.day, dep_h, dep_m)
        arrival = datetime(arr_day.year, arr_day.month, arr_day.day, arr_h, arr_m)
        if arrival <= departure:
            # noturno sem data de chegada no payload (shape de marketplace):
            # o MESMO critério do _raw_to_segments da casa (partida casa,
            # chegada +1 dia no horário da chegada)
            arrival = datetime(arr_day.year, arr_day.month, arr_day.day, arr_h, arr_m) + timedelta(days=1)
        price_brl = round(float(raw["price"]), 2)
        key = (raw.get("company"), departure.strftime("%H:%M"),
               str(arrival.date()) + arrival.strftime("%H:%M"), price_brl, raw.get("bus_type"))
        if key in seen:
            continue
        seen.add(key)

        booking_url = None
        dep_slug = str(raw.get("_wl_dep_slug") or "")
        arr_slug = str(raw.get("_wl_arr_slug") or "")
        if base and dep_slug and arr_slug:
            booking_url = f"{base}/onibus/{dep_slug}/{arr_slug}?departureDate={day.isoformat()}"

        segments.append(TripSegment(
            origin_city=origin,
            destination_city=destination,
            departure=departure,
            arrival=arrival,
            price_brl=price_brl,
            bus_company=raw.get("company") or "ClickBus",
            source=slug,
            bus_type=raw.get("bus_type"),
            booking_url=booking_url,
            stops=raw.get("stops") or [],
            amenities=raw.get("_wl_amenities") or [],
            terminal=raw.get("_wl_terminal"),
            seats_available=raw.get("_wl_seats"),
            original_price_brl=raw.get("_wl_original_price"),
        ))
    return segments


def parse_wl_bff(data: dict, origin: City, destination: City,
                 travel_date: date | datetime, slug: str,
                 passengers: int = 1) -> list[TripSegment]:
    """Trechos do BFF v6 / SSR do white-label p/ o shape da casa.

    Dois shapes (a v6 muda por cliente): ``trips`` lista (marketplace,
    ``parts[]`` — reusa o ``parse_clickbus_api`` da casa) ou dict c/
    ``departures[]`` (flat do white-label — recon guaira; é o MESMO objeto
    que a página SSR embute em ``__NEXT_DATA__``, que o fallback Camoufox
    devolve na mesma forma).
    """
    del passengers  # a v6 não carrega nº de passageiros (só o deep-link)
    cfg = operadora_config(slug)
    base = cfg.white_label_base if cfg is not None else None
    trips = (data or {}).get("trips")
    if isinstance(trips, dict):
        raws = [r for r in (_wl_departure_to_raw(d, travel_date) for d in trips.get("departures") or []) if r]
    elif isinstance(trips, list):
        raws = parse_clickbus_api({"trips": trips})
    else:
        return []
    return _wl_raws_to_segments(raws, origin, destination, travel_date, slug, base)


# ═══════════════════════════════════════════════════════════════════════
# strapi_catalog (aguia_branca) — cobertura de rota SEM horarios (CR-1)
# ═══════════════════════════════════════════════════════════════════════

def _ascii_slug(text: str) -> str:
    """'Vitória' -> 'vitoria' (NFKD ASCII — MESMO padrão dos slugs AGU
    do catálogo, 'vitoria-es')."""
    normalized = unicodedata.normalize("NFKD", text or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", "-", ascii_text.lower().replace("'", "").replace("/", ""))


def catalog_route_slug(origin: City, destination: City) -> str | None:
    """Slug de rota do catálogo AGU (``/vitoria-es/rio-de-janeiro-rj``)."""
    def slug_of(city: City) -> str:
        uf = (city.state or "").lower()
        base = _ascii_slug(city.name)
        return f"{base}-{uf}" if uf and not base.endswith(f"-{uf}") else base
    return f"/{slug_of(origin)}/{slug_of(destination)}"


def _brl(value: object) -> float | None:
    """``menor_preco`` do catálogo é STRING ("119.89") ou null (raro)."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def fetch_catalog(slug: str, origin: City, destination: City,
                  proxies: dict[str, str] | None = None) -> dict | None:
    """Catálogo de rotas da operadora (JSON unauth — cobertura + min-preco).

    ``GET {cms_base}/api/produtos?filters[slug]=/{o}/{d}`` (Strapi da AGU;
    recon: 13.258 rotas, sem auth, curl_cffi puro). ``total=0`` é rota
    AUSENTE do catálogo (ausência legítima — devolve o payload, não None);
    None só em falha de transporte/shape. **Não fabrica trecho**: sem
    data/horários (CR-1) — usar p/ sugerir cobertura/escala, não p/ o grafo.
    """
    cfg = operadora_config(slug)
    if cfg is None or cfg.platform != "strapi_catalog" or not cfg.cms_base:
        log.warning(f"{slug}: plataforma não strapi_catalog (ou cms_base ausente) — catálogo indisponível")
        return None
    route = catalog_route_slug(origin, destination)
    if route is None:
        return None
    try:
        resp = _http("GET", f"{cfg.cms_base}/api/produtos",
                     params={"filters[slug]": route, "pagination[pageSize]": "5"},
                     proxies=proxies)
    except Exception as e:
        log.warning(f"{slug}: catálogo falhou ({type(e).__name__}: {e})")
        return None
    if resp.status_code != 200:
        log.warning(f"{slug}: catálogo HTTP {resp.status_code}")
        return None
    try:
        data = json.loads(resp.content)
    except ValueError:
        log.warning(f"{slug}: catálogo não-JSON")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        log.info(f"{slug}: catálogo sem 'data' de lista (drift?) — None honesta")
        return None
    return data


def catalog_snapshot(slug: str, data: dict) -> list[dict]:
    """Snapshot de cobertura por rota (``menor_preco``/``duracao``/
    ``distancia`` — snapshot de marketing, NÃO tarifa por data).

    ``menor_preco`` raro no catálogo (rotas secundárias null) → None
    honesta, nunca inventada. Uso documentado (recon AGU): sugerir
    cobertura/escala e teto de preço — **não** trecho de grafo (CR-1).
    """
    rows: list[dict] = []
    for item in (data or {}).get("data") or []:
        if not isinstance(item, dict):
            continue
        rows.append({
            "slug": item.get("slug"),
            "menor_preco": _brl(item.get("menor_preco")),
            "duracao": item.get("duracao"),
            "distancia": item.get("distancia"),
            "nome_origem": item.get("nome_origem"),
            "nome_destino": item.get("nome_destino"),
        })
    return rows


# ═══════════════════════════════════════════════════════════════════════
# dispatch generico + sentinelas de drift (T1/O18) por plataforma
# ═══════════════════════════════════════════════════════════════════════

def _platform_of(slug: str) -> str:
    cfg = operadora_config(slug)
    return cfg.platform if cfg is not None else "jcatlm"


def _jcatlm_sample(data: dict) -> dict | None:
    """1 amostra de serviço jcatlm (``result.servicesList[0]``)."""
    result = (data or {}).get("result")
    if isinstance(result, dict):
        return first_dict_sample(result, "servicesList")
    return None


def _wl_sample(data: dict) -> dict | None:
    """1 amostra de trecho white-label (departures flat OU parts[])."""
    trips = (data or {}).get("trips")
    if isinstance(trips, dict):
        return first_dict_sample(trips, "departures")
    return first_dict_sample(data, "trips")


def _catalog_sample(data: dict) -> dict | None:
    """1 amostra de rota do catálogo (``data[0]``)."""
    return first_dict_sample(data, "data")


_SAMPLE_EXTRACTORS = {
    "jcatlm": _jcatlm_sample,
    "clickbus_whitelabel": _wl_sample,
    "strapi_catalog": _catalog_sample,
}
_EXPECTED_TOP_KEYS = {
    "jcatlm": ("success", "result"),
    "clickbus_whitelabel": ("trips",),
    "strapi_catalog": ("data",),
}
_SHAPE_FINGERPRINTS = {
    platform: make_shape_fingerprint(_SAMPLE_EXTRACTORS[platform])
    for platform in _SAMPLE_EXTRACTORS
}
_MISSING_KEYS = {
    platform: make_bff_missing_keys(_EXPECTED_TOP_KEYS[platform])
    for platform in _EXPECTED_TOP_KEYS
}


def shape_fingerprint(slug: str, data: dict) -> str:
    """Hash estável do shape da BFF da operadora (sentinela T1/O18)."""
    return _SHAPE_FINGERPRINTS[_platform_of(slug)](data)


def bff_missing_keys(slug: str, data: dict) -> list[str]:
    """T1: chaves de topo esperadas (por plataforma) ausentes no payload."""
    return _MISSING_KEYS[_platform_of(slug)](data)


def fetch_operadora_bff(slug: str, origin: City, destination: City,
                        travel_date: date | datetime,
                        proxies: dict[str, str] | None = None,
                        passengers: int = 1,
                        identity_seed: int | None = None) -> dict | None:
    """Busca BFF da operadora ``slug`` (dispatch por ``platform``).

    - ``jcatlm`` → ``fetch_jcatlm_bff`` (token c/ TTL + lugares + getRoutes);
    - ``clickbus_whitelabel`` → ``fetch_wl_bff`` (v3/places + v6/trips,
      gate MFE → None → SSR no browser);
    - ``strapi_catalog`` / ``segments: false`` → **None honesta**: operadora
      só de cobertura (sem trechos p/ o grafo, CR-1) — o caller nunca abre
      browser, o scraper devolve [].

    Qualquer falha de transporte/shape → None (o caller cai no fallback
    browser do ``operadora.py``; a sentinela T1 só aciona quando a BFF
    RESPOUNDE e o parser zera).
    """
    cfg = operadora_config(slug)
    if cfg is None or not cfg.enabled:
        log.warning(f"{slug}: operadora ausente/desabilitada na config — busca vazia")
        return None
    if not cfg.segments:
        log.info(f"{slug}: operadora de cobertura ({cfg.platform}, sem trechos — CR-1) — sem busca BFF")
        return None
    if cfg.platform == "jcatlm":
        return fetch_jcatlm_bff(slug, origin, destination, travel_date,
                                proxies=proxies, passengers=passengers)
    if cfg.platform == "clickbus_whitelabel":
        return fetch_wl_bff(slug, origin, destination, travel_date,
                            proxies=proxies, passengers=passengers,
                            identity_seed=identity_seed)
    log.warning(f"{slug}: plataforma desconhecida '{cfg.platform}' — sem BFF de trechos")
    return None


def parse_operadora_bff(slug: str, data: dict, origin: City, destination: City,
                        travel_date: date | datetime, passengers: int = 1) -> list[TripSegment]:
    """Parser generico (dispatch por ``platform``) — p/ o shape da casa."""
    if not isinstance(data, dict):
        return []
    if _platform_of(slug) == "clickbus_whitelabel":
        return parse_wl_bff(data, origin, destination, travel_date, slug, passengers=passengers)
    return parse_jcatlm_bff(data, origin, destination, travel_date, slug, passengers=passengers)


__all__ = [
    "operadora_config",
    "reset_operadora_caches",
    # jcatlm
    "fetch_jcatlm_bff", "parse_jcatlm_bff", "resolve_jcatlm_place",
    # clickbus_whitelabel
    "fetch_wl_bff", "parse_wl_bff", "resolve_wl_slug",
    # strapi_catalog (aguia_branca — cobertura sem trechos, CR-1)
    "fetch_catalog", "catalog_snapshot", "catalog_route_slug",
    # dispatch generico + sentinelas T1
    "fetch_operadora_bff", "parse_operadora_bff",
    "shape_fingerprint", "bff_missing_keys",
]
