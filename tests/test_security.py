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
from backend.security import (
    DEFAULT_RATE_LIMIT_PER_MINUTE,
    OPEN_PATHS,
    SecurityMiddleware,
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
