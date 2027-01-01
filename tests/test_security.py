"""DE-2: camadas de segurança da API (backend/security.py) — 100% stdlib.

Cobre os 3 frentes:
(a) rate limit token bucket por IP → 429 + Retry-After ao estourar;
(b) auth opcional via FINDBUS_API_KEY → 401 sem key / 200 com key
    (/api/health e /api/cities/search continuam abertos);
(c) security headers em toda resposta (X-Content-Type-Options,
    X-Frame-Options DENY, Referrer-Policy, Cache-Control no-store).

As envs são lidas POR PEDIDO pelo middleware, então monkeypatch.setenv
basta — sem reimportar a app.
"""
import time

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend import security as security_module
from backend.security import (
    DEFAULT_CORS_ALLOWED_ORIGINS,
    DEFAULT_RATE_LIMIT_PER_MINUTE,
    OPEN_PATHS,
    SecurityMiddleware,
    parse_cors_origins,
)
from backend.main import app

CLIENT = TestClient(app)


def _security_middleware() -> SecurityMiddleware:
    """Pega a instância (mais externa) do middleware de segurança no app.

    O middleware_stack do Starlette é preguiçoso (None até o primeiro
    request); força a construção para o fixture poder zerar os buckets
    ANTES de qualquer request.
    """
    if app.middleware_stack is None:
        app.middleware_stack = app.build_middleware_stack()
    inst = app.middleware_stack
    while inst is not None and not isinstance(inst, SecurityMiddleware):
        inst = getattr(inst, "app", None)
    assert isinstance(inst, SecurityMiddleware), "SecurityMiddleware não está na cadeia"
    return inst


@pytest.fixture(autouse=True)
def _clean_results_cache():
    main._results_cache.clear()
    yield
    main._results_cache.clear()


@pytest.fixture
def open_buckets():
    """Zera os token buckets antes/despois (o estado é por processo)."""
    sec = _security_middleware()
    sec._buckets.clear()
    yield sec
    sec._buckets.clear()


# ---------------------------------------------------------------- (c) headers


def test_security_headers_present_on_response(open_buckets):
    resp = CLIENT.get("/api/health")
    assert resp.status_code == 200
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "no-store" in resp.headers["cache-control"]


def test_security_headers_on_streaming_response(open_buckets, monkeypatch):
    """DE-2: os headers saem no PRIMEIRO frame do streaming (SSE) também."""
    async def fake_safe_search(scraper, origin_city, dest_city, travel_date, timeout=45.0, retries=2):
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)
    resp = CLIENT.get("/api/search/stream",
                      params={"origin": "São Paulo", "destination": "Rio de Janeiro", "date": "2026-09-20"})
    assert resp.status_code == 200
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_security_headers_on_error_responses(open_buckets, monkeypatch):
    """429 e 401 próprios do middleware também carregam os headers (não só o
    fluxo normal do app)."""
    monkeypatch.setenv("FINDBUS_RATE_LIMIT", "1")
    first = CLIENT.get("/api/health")
    assert first.status_code == 200
    limited = CLIENT.get("/api/health")
    assert limited.status_code == 429
    for resp in (first, limited):
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["x-frame-options"] == "DENY"


def test_rejections_carry_cors_headers(open_buckets, monkeypatch):
    """SEC-1: 429/401 do middleware pulam o CORSMiddleware interno — sem
    headers CORS o cliente cross-origin não lê a resposta. Eles carregam
    allow-origin (eco, MESMA lista do CORS do app) + allow-credentials
    quando a origem pertence à lista; origem hostil → sem eco."""
    origin = "http://localhost:3000"
    monkeypatch.delenv("FINDBUS_API_KEY", raising=False)
    monkeypatch.setenv("FINDBUS_RATE_LIMIT", "1")

    CLIENT.get("/api/health", headers={"Origin": origin})  # gasta o token
    limited = CLIENT.get("/api/health", headers={"Origin": origin})
    assert limited.status_code == 429
    assert limited.headers["access-control-allow-origin"] == origin
    assert limited.headers["access-control-allow-credentials"] == "true"

    # origem hostil não vaza allow-origin (spec: eco só para as origens
    # permitidas — allow_credentials=True proíbe "*"):
    hostile = CLIENT.get("/api/health", headers={"Origin": "http://invasor.example"})
    assert hostile.status_code == 429
    assert "access-control-allow-origin" not in hostile.headers

    # 401 (auth) também carrega os headers CORS — libera o rate limit
    # (e limpa o bucket) para o rejeito chegar na checagem de auth:
    monkeypatch.setenv("FINDBUS_RATE_LIMIT", "120")
    open_buckets._buckets.clear()
    monkeypatch.setenv("FINDBUS_API_KEY", "chave-secreta")
    denied = CLIENT.get("/api/sources", headers={"Origin": origin})
    assert denied.status_code == 401
    assert denied.headers["access-control-allow-origin"] == origin
    assert denied.headers["access-control-allow-credentials"] == "true"


# ---------------------------------------------------------------- (a) rate limit


def test_rate_limit_default_is_generous(open_buckets):
    """Default 120 req/min: a burst de até 120 seguidos é liberada (burst de
    1 minuto) — o default não atrapalha a dev local."""
    assert DEFAULT_RATE_LIMIT_PER_MINUTE == 120
    for _ in range(100):
        assert CLIENT.get("/api/health").status_code == 200


def test_rate_limit_exhausted_returns_429(open_buckets, monkeypatch):
    monkeypatch.setenv("FINDBUS_RATE_LIMIT", "3")
    for _ in range(3):
        assert CLIENT.get("/api/health").status_code == 200
    limited = CLIENT.get("/api/health")
    assert limited.status_code == 429
    assert limited.json()["error"]
    assert limited.headers["retry-after"] == "1"
    # resposta JSON do middleware, sem vazamento de stack/path interno:
    assert limited.headers["content-type"].startswith("application/json")


def test_rate_limit_refills_over_time(open_buckets, monkeypatch):
    """Token bucket: refill contínuo de limite/60 por segundo — após o
    estouro, o tempo libera de novo (determinístico: relogia o relógio do
    bucket em vez de dormir)."""
    monkeypatch.setenv("FINDBUS_RATE_LIMIT", "120")
    sec = open_buckets
    assert sec._take_token("testclient") is True  # cria o bucket cheio
    bucket = sec._buckets["testclient"]
    bucket.tokens = 0.0
    bucket.updated = time.monotonic()
    assert sec._take_token("testclient") is False  # vazio
    bucket.updated -= 30  # simulam 30s → refill de 30 * (120/60) = 60 tokens
    assert sec._take_token("testclient") is True    # 60 disponíveis
    bucket.tokens = 0.0
    bucket.updated -= 31  # 31s → 62 tokens, mas teto = capacidade (120):
    assert sec._take_token("testclient") is True


def test_rate_limit_per_ip_separate_buckets(open_buckets, monkeypatch):
    """O limite é POR IP: clientes distintos têm buckets independentes."""
    monkeypatch.setenv("FINDBUS_RATE_LIMIT", "1")
    sec = open_buckets
    assert sec._take_token("ip-a") is True
    assert sec._take_token("ip-a") is False   # 'ip-a' estourou
    assert sec._take_token("ip-b") is True     # 'ip-b' segue com bucket cheio


def test_options_preflight_not_rate_limited(open_buckets, monkeypatch):
    """CORS preflight (OPTIONS) atravessa sem consumir token — senão o
    browser gastaria o limite do usuário no OPTIONS automático."""
    monkeypatch.setenv("FINDBUS_RATE_LIMIT", "1")
    pre = CLIENT.options("/api/search", headers={
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "POST",
    })
    assert pre.status_code == 200
    # o GET seguinte ainda tem token (o OPTIONS não gastou):
    assert CLIENT.get("/api/health").status_code == 200


# ---------------------------------------------------------------- (b) auth


def test_auth_off_by_default(open_buckets):
    # sem FINDBUS_API_KEY: /api/sources e afins respondem normalmente
    assert CLIENT.get("/api/sources").status_code == 200


def test_auth_required_when_key_set(open_buckets, monkeypatch):
    monkeypatch.setenv("FINDBUS_API_KEY", "chave-secreta")
    # protegido: 401 sem a key
    denied = CLIENT.get("/api/sources")
    assert denied.status_code == 401
    assert "X-API-Key" in denied.json()["error"]
    # protegido: key errada também é 401
    wrong = CLIENT.get("/api/sources", headers={"X-API-Key": "errada"})
    assert wrong.status_code == 401
    # protegido: key correta → 200
    ok = CLIENT.get("/api/sources", headers={"X-API-Key": "chave-secreta"})
    assert ok.status_code == 200
    assert ok.json()


def test_open_paths_stay_open_with_auth(open_buckets, monkeypatch):
    monkeypatch.setenv("FINDBUS_API_KEY", "chave-secreta")
    for path in sorted(OPEN_PATHS):
        # /api/cities/search exige o query param 'q' (422 sem ele — o ponto
        # é que NÃO vira 401: o caminho está FORA da checagem de auth):
        resp = CLIENT.get(path, params={"q": "s"} if path.endswith("/search") else {})
        assert resp.status_code == 200, f"{path} deveria permanecer aberto"


def test_search_and_stream_require_key(open_buckets, monkeypatch):
    monkeypatch.setenv("FINDBUS_API_KEY", "chave-secreta")
    assert CLIENT.post("/api/search", json={"origin": "São Paulo", "destination": "Rio de Janeiro",
                                            "date": "2026-09-20"}).status_code == 401
    assert CLIENT.get("/api/search/stream",
                      params={"origin": "São Paulo", "destination": "Rio de Janeiro",
                              "date": "2026-09-20"}).status_code == 401


# ---------------------------------------------------------------- T30 hardening
# Cada item abaixo tem um teste explícito de que, SEM as envs (default), o
# comportamento local continua inalterado.


def _no_t30_envs(monkeypatch) -> None:
    for var in ("FINDBUS_CORS_ORIGINS", "FINDBUS_MAX_BODY_BYTES",
                "FINDBUS_HSTS_MAX_AGE", "FINDBUS_TRUSTED_PROXY"):
        monkeypatch.delenv(var, raising=False)


def _fake_safe_search_no_network(monkeypatch) -> None:
    """POST /api/search hermetic: safe_search finto (zero rede), mesmo
    padrão do test_security_headers_on_streaming_response."""
    async def fake_safe_search(scraper, origin_city, dest_city, travel_date, timeout=45.0, retries=2):
        return []

    monkeypatch.setattr(main, "safe_search", fake_safe_search)


def _big_search_body(pad_chars: int) -> dict:
    return {"origin": "São Paulo", "destination": "Rio de Janeiro",
            "date": "2026-09-20", "pad": "x" * pad_chars}


# ---- T30-CORS: FINDBUS_CORS_ORIGINS (default = 4 origens locais)


def test_cors_default_unchanged(open_buckets, monkeypatch):
    """Default local (sem env) continua sendo as 4 origens
    localhost/127.0.0.1 nas portas 3000/8000 — invariável do T30."""
    _no_t30_envs(monkeypatch)
    assert DEFAULT_CORS_ALLOWED_ORIGINS == frozenset({
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    })
    # sem a env, o parser devolve o MESMO default (e o main, sem env,
    # registra no CORSMiddleware exatamente essa lista):
    assert parse_cors_origins(None) is DEFAULT_CORS_ALLOWED_ORIGINS


def test_cors_env_parsing_tolerant():
    """Parsing tolerante: vírgulas/espaços extras e itens vazios são
    ignorados; sem nenhum item válido → default (nunca CORS vazio)."""
    assert parse_cors_origins(None) is DEFAULT_CORS_ALLOWED_ORIGINS
    assert parse_cors_origins("") is DEFAULT_CORS_ALLOWED_ORIGINS
    assert parse_cors_origins(" , ,   ") is DEFAULT_CORS_ALLOWED_ORIGINS
    assert parse_cors_origins(" https://bus.exemplo.com , http://admin.exemplo.com:8443 , ,") == \
        frozenset({"https://bus.exemplo.com", "http://admin.exemplo.com:8443"})


# ---- T30-BODY: FINDBUS_MAX_BODY_BYTES (default 64 KB, 413 acima)


def test_body_limit_rejects_huge_post(open_buckets, monkeypatch):
    """POST com body acima do teto (default 64 KB) → 413 no middleware,
    SEM chegar no app (e sem gastar token de rate limit — o 429 seguinte
    continua o normal)."""
    _no_t30_envs(monkeypatch)
    resp = CLIENT.post("/api/search", json=_big_search_body(70_000))
    assert resp.status_code == 413
    assert "limite de tamanho" in resp.json()["error"]
    # rejeição carrega os security headers de sempre:
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in resp.headers["cache-control"]


def test_body_limit_normal_post_unchanged(open_buckets, monkeypatch):
    """POST normal (~200 B) passa intacto — o teto não atrapalha dev
    local (default inalterado)."""
    _no_t30_envs(monkeypatch)
    _fake_safe_search_no_network(monkeypatch)
    resp = CLIENT.post("/api/search", json={"origin": "São Paulo", "destination": "Rio de Janeiro",
                                            "date": "2026-09-20"})
    assert resp.status_code == 200
    assert "routes" in resp.json()


def test_body_limit_configurable_and_off_switch(open_buckets, monkeypatch):
    """Teto configurável por pedido; 0 = desligado; valor inválido →
    default (o 70 KB continua sendo 413)."""
    _fake_safe_search_no_network(monkeypatch)
    monkeypatch.setenv("FINDBUS_MAX_BODY_BYTES", "1024")
    resp = CLIENT.post("/api/search", json=_big_search_body(2048))
    assert resp.status_code == 413
    # 0 → limite desligado: o mesmo 2 KB chega no app (200 hermetic):
    monkeypatch.setenv("FINDBUS_MAX_BODY_BYTES", "0")
    resp = CLIENT.post("/api/search", json=_big_search_body(2048))
    assert resp.status_code == 200
    # valor inválido → default 64 KB:
    monkeypatch.setenv("FINDBUS_MAX_BODY_BYTES", "abc")
    assert security_module._max_body_bytes() == 64 * 1024
    resp = CLIENT.post("/api/search", json=_big_search_body(70_000))
    assert resp.status_code == 413
    # e "negativo" (ex.: -1) também cai no default:
    monkeypatch.setenv("FINDBUS_MAX_BODY_BYTES", "-1")
    assert security_module._max_body_bytes() == 64 * 1024


def test_body_limit_get_requests_unaffected(open_buckets, monkeypatch):
    """Só métodos COM body passam pela guarda; GET segue o fluxo antigo."""
    _no_t30_envs(monkeypatch)
    assert CLIENT.get("/api/health").status_code == 200


# ---- T30-HSTS: FINDBUS_HSTS_MAX_AGE (no-op em local)


def test_hsts_off_by_default(open_buckets, monkeypatch):
    """Sem a env (e com valor inválido/<=0), o header HSTS NÃO sai —
    comportamento local inalterado."""
    _no_t30_envs(monkeypatch)
    resp = CLIENT.get("/api/health")
    assert resp.status_code == 200
    assert "strict-transport-security" not in resp.headers
    monkeypatch.setenv("FINDBUS_HSTS_MAX_AGE", "abc")
    assert "strict-transport-security" not in CLIENT.get("/api/health").headers
    monkeypatch.setenv("FINDBUS_HSTS_MAX_AGE", "-10")
    assert "strict-transport-security" not in CLIENT.get("/api/health").headers


def test_hsts_on_when_env_positive(open_buckets, monkeypatch):
    """FINDBUS_HSTS_MAX_AGE > 0 → header em TODA resposta (inclusive
    rejeição 429 própria do middleware)."""
    monkeypatch.setenv("FINDBUS_HSTS_MAX_AGE", "31536000")
    resp = CLIENT.get("/api/health")
    assert resp.status_code == 200
    assert resp.headers["strict-transport-security"] == "max-age=31536000"
    # rejeição (429) também carrega:
    monkeypatch.setenv("FINDBUS_RATE_LIMIT", "1")
    open_buckets._buckets.clear()
    CLIENT.get("/api/health")
    limited = CLIENT.get("/api/health")
    assert limited.status_code == 429
    assert limited.headers["strict-transport-security"] == "max-age=31536000"


# ---- T30-XFF: FINDBUS_TRUSTED_PROXY (default = IP do socket)


def test_xff_ignored_by_default(open_buckets, monkeypatch):
    """Sem FINDBUS_TRUSTED_PROXY, o header X-Forwarded-For é IGNORADO —
    a chave do bucket segue sendo o IP do socket (default inalterado)."""
    _no_t30_envs(monkeypatch)
    sec = open_buckets
    sec._buckets.clear()
    resp = CLIENT.get("/api/health", headers={"X-Forwarded-For": "203.0.113.7, 172.16.0.9"})
    assert resp.status_code == 200
    assert "testclient" in sec._buckets
    assert "203.0.113.7" not in sec._buckets
    assert "172.16.0.9" not in sec._buckets


def test_xff_first_untrusted_hop_when_trusted_proxy_set(open_buckets, monkeypatch):
    """Com FINDBUS_TRUSTED_PROXY=10.0.0.5, o bucket usa o primeiro hop
    NÃO-confiado (leitura da direita p/ a esquerda): aqui, 172.16.0.9."""
    monkeypatch.setenv("FINDBUS_TRUSTED_PROXY", "10.0.0.5")
    sec = open_buckets
    sec._buckets.clear()
    resp = CLIENT.get("/api/health",
                      headers={"X-Forwarded-For": "203.0.113.7, 172.16.0.9, 10.0.0.5"})
    assert resp.status_code == 200
    assert "172.16.0.9" in sec._buckets
    # todos os hops confiados → volta ao IP do socket (não chuta nada):
    sec._buckets.clear()
    resp = CLIENT.get("/api/health", headers={"X-Forwarded-For": "10.0.0.5, 10.0.0.5"})
    assert resp.status_code == 200
    assert "testclient" in sec._buckets
    # sem o header (proxy que não adiciona XFF) → socket:
    sec._buckets.clear()
    assert CLIENT.get("/api/health").status_code == 200
    assert "testclient" in sec._buckets
