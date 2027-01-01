"""DE-2: camadas de segurança da API FindBus — 100% stdlib (zero dependência nova).

Três frentes, todas opcionais/leves por padrão:

1. **Rate limit** — token bucket EM MEMÓRIA por IP de origem. Limite via env
   ``FINDBUS_RATE_LIMIT`` (requests/min; default 120, generoso p/ dev).
   Lido POR PEDIDO: ajustar a env não precisa reiniciar o processo (e permite
   os testes forçarem limites pequenos). Estouro → 429 + Retry-After.
2. **Auth opcional** — com ``FINDBUS_API_KEY`` definida, o header ``X-API-Key``
   passa a ser obrigatório em todos os endpoints, exceto os abertos
   (``/api/health`` e ``/api/cities/search`` — sonda e referência de
   cidades, sem dado sensível). Sem a env, nada muda.
3. **Security headers** — X-Content-Type-Options: nosniff,
   X-Frame-Options: DENY, Referrer-Policy: strict-origin-when-cross-origin,
   Cache-Control: no-store (respostas da API não devem ser armazenadas) —
   anexados a TODA resposta, inclusive o streaming SSE.

SEC-1: as respostas REJEITADAS pelo próprio middleware (401/429) nunca
chegam ao CORSMiddleware interno (o SecurityMiddleware é mais externo),
então o cliente cross-origin não conseguiria lê-las. Elas carregam
``Access-Control-Allow-Origin`` (eco da origem, quando pertence a
``CORS_ALLOWED_ORIGINS``) + ``Access-Control-Allow-Credentials: true`` —
as MESMAS origens credenciais do CORS de backend/main.py (fonte única:
main importa ``CORS_ALLOWED_ORIGINS`` daqui, os dois lados não derivam).

Implementação: middleware ASGI puro (NÃO BaseHTTPMiddleware) para manter o
streaming (SSE) intacto e anexar os headers no ``http.response.start``.
"""
import hmac
import json
import logging
import os
import time
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_RATE_LIMIT_PER_MINUTE = 120

# SEC-1: origens liberadas no CORS do app (backend/main.py) — localhost/127.0.0.1
# nas portas 3000 (webapp dev) e 8000 (a própria API). O main importa esta
# constante no CORSMiddleware; os rejeitos do middleware ecoam a origem só
# quando pertence a esta lista (allow_credentials=True proíbe "*" por spec).
CORS_ALLOWED_ORIGINS: frozenset[str] = frozenset({
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
})

# DE-2: caminhos que permanecem ABERTOS mesmo com FINDBUS_API_KEY ligada.
OPEN_PATHS: frozenset[str] = frozenset({
    "/api/health",
    "/api/cities/search",
})

# Headers de segurança anexados em toda resposta da API.
_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"cache-control", b"no-store"),
)


def _rate_limit_per_minute() -> int:
    """FINDBUS_RATE_LIMIT (req/min por IP), lido por pedido.

    Vazio → default 120; valor inválido (<1) → default (nunca zera o limite).
    """
    raw = (os.environ.get("FINDBUS_RATE_LIMIT") or "").strip()
    if not raw:
        return DEFAULT_RATE_LIMIT_PER_MINUTE
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_RATE_LIMIT_PER_MINUTE
    return value if value >= 1 else DEFAULT_RATE_LIMIT_PER_MINUTE


def _api_key() -> str | None:
    """FINDBUS_API_KEY, lida por pedido; vazia → auth desligada (None)."""
    key = (os.environ.get("FINDBUS_API_KEY") or "").strip()
    return key or None


class _TokenBucket:
    """Bucket com burst de 1 minuto (capacidade = limite/min) e refill
    contínuo de limite/60 tokens/s — 120/min ⇒ 120 reqs imediatas, depois
    ~2/s sustentado."""

    __slots__ = ("tokens", "updated")

    def __init__(self, capacity: float) -> None:
        self.tokens = float(capacity)
        self.updated = time.monotonic()

    def try_consume(self, capacity: float, refill_per_second: float) -> bool:
        now = time.monotonic()
        self.tokens = min(capacity, self.tokens + (now - self.updated) * refill_per_second)
        self.updated = now
        if self.tokens < 1.0:
            return False
        self.tokens -= 1.0
        return True


class SecurityMiddleware:
    """Mantém o app interno (encapsulamento clássico de middleware ASGI).

    Ordem por pedido (não-OPTIONS): rate limit primeiro (proteção DoS),
    depois auth. Preflight CORS (OPTIONS) atravessa sem limitar nem exigir
    key — quem decide o preflight é o CORSMiddleware interno.
    """

    def __init__(self, app: Any) -> None:
        self.app = app
        # Buckets por IP. Guard de memória: o app é local/dev; com 10k IPs
        # distintos (ataque distribuído) joga os 1.000 mais antigos fora em
        # vez de crescer sem teto.
        self._buckets: dict[str, _TokenBucket] = {}
        self._max_tracked_ips = 10_000

    # ------------------------------------------------------------ helpers

    def _take_token(self, ip: str) -> bool:
        limit = _rate_limit_per_minute()
        bucket = self._buckets.get(ip)
        if bucket is None:
            if len(self._buckets) >= self._max_tracked_ips:
                for stale in list(self._buckets)[:1000]:
                    self._buckets.pop(stale, None)
            bucket = _TokenBucket(limit)
            self._buckets[ip] = bucket
        return bucket.try_consume(limit, limit / 60.0)

    @staticmethod
    def _request_ip(scope: dict[str, Any]) -> str:
        client = scope.get("client") or ("unknown", 0)
        return str(client[0])

    @staticmethod
    def _request_header(scope: dict[str, Any], name: str) -> str:
        target = name.lower().encode("latin-1")
        for key, value in scope.get("headers") or ():
            if key.lower() == target:
                return value.decode("latin-1")
        return ""

    @staticmethod
    def _cors_headers_for_rejection(scope: dict[str, Any]) -> tuple[tuple[bytes, bytes], ...]:
        """SEC-1: headers CORS dos rejeitos (401/429), que pulam o
        CORSMiddleware interno.

        Eco a origem apenas se pertence a CORS_ALLOWED_ORIGINS (spec:
        allow_credentials=True é inválido com "*") + credentials: true —
        MESMO conjunto do CORS do app, para o cliente cross-origin conseguir
        ler a resposta. Origem ausente/descarregada → sem headers.
        """
        origin = SecurityMiddleware._request_header(scope, "origin")
        if origin not in CORS_ALLOWED_ORIGINS:
            return ()
        return (
            (b"access-control-allow-origin", origin.encode("latin-1")),
            (b"access-control-allow-credentials", b"true"),
        )

    @staticmethod
    async def _json_response(scope: dict[str, Any], send: Any, status: int, body: dict[str, Any],
                             extra_headers: tuple[tuple[bytes, bytes], ...] = ()) -> None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = [
            (b"content-type", b"application/json; charset=utf-8"),
            *SecurityMiddleware._cors_headers_for_rejection(scope),
            *extra_headers,
            *_SECURITY_HEADERS,
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": payload, "more_body": False})

    # ------------------------------------------------------------- asgi

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = str(scope.get("method", "")).upper()
        ip = self._request_ip(scope)

        if method != "OPTIONS":
            # 1) rate limit — estouro → 429 (antes de gastar qualquer coisa)
            if not self._take_token(ip):
                logger.warning("rate limit: 429 para %s em %s (limite %d/min)", ip, path, _rate_limit_per_minute())
                await self._json_response(
                    scope, send, 429,
                    {"error": "Muitas requisições. Tente novamente em instantes."},
                    extra_headers=((b"retry-after", b"1"),),
                )
                return
            # 2) auth opcional — só quando a env define a chave
            expected_key = _api_key()
            if expected_key and path not in OPEN_PATHS:
                provided_key = self._request_header(scope, "x-api-key")
                if not provided_key or not hmac.compare_digest(provided_key, expected_key):
                    await self._json_response(
                        scope, send, 401,
                        {"error": "Não autorizado: envie o header X-API-Key (FINDBUS_API_KEY ativa a autenticação)."},
                    )
                    return

        # 3) app interno, com security headers anexados no http.response.start
        #    (uma vez por resposta — inclusive no primeiro frame do streaming).
        async def send_with_security(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {k.lower() for k, _ in headers}
                for name, value in _SECURITY_HEADERS:
                    if name not in present:
                        headers.append((name, value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_security)
