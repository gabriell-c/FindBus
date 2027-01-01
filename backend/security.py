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

T30: hardening para deploy público — 100% stdlib, default local (sem envs)
inalterado; cada item liga por env:

- ``FINDBUS_CORS_ORIGINS`` — origens CORS (separadas por vírgula; parsing
  tolerante). Default = lista local (localhost/127.0.0.1:3000/8000). Lida no
  IMPORT do módulo (o CORSMiddleware é construído uma vez — ajustar exige
  restart, ao contrário das demais envs deste arquivo).
- ``FINDBUS_MAX_BODY_BYTES`` — limite de corpo de request nos POSTs
  (default 64 KB; acima → 413; ``0`` desliga; lido por pedido).
- ``FINDBUS_HSTS_MAX_AGE`` — header Strict-Transport-Security, só quando > 0
  (no-op em local; lido por pedido).
- ``FINDBUS_TRUSTED_PROXY`` — quando setado, o rate limit usa o primeiro hop
  NÃO-confiado de ``X-Forwarded-For`` (o mais à esquerda entre os não
  confiados, lendo da direita para a esquerda); sem o header ou todos os hops
  confiados → volta ao IP do socket (comportamento atual, default).
  DOCUMENTADO: só é seguro atrás de um proxy controlado que REESCREVE o
  XFF — cliente que bate direto no app forja o header à vontade.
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
# T30: sem a env, o default local continua sendo estas 4 origens — testado
# explicitamente (test_security.py: "cors default").
DEFAULT_CORS_ALLOWED_ORIGINS: frozenset[str] = frozenset({
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
})


def parse_cors_origins(raw: str | None) -> frozenset[str]:
    """T30: ``FINDBUS_CORS_ORIGINS`` → frozenset de origens.

    Parsing tolerante: itens separados por vírgula, cada um stripado; itens
    vazios/só-espaço são ignorados. Indefinida, vazia ou sem nenhum item
    válido → ``DEFAULT_CORS_ALLOWED_ORIGINS`` (default local inalterado).
    """
    if raw is None or not raw.strip():
        return DEFAULT_CORS_ALLOWED_ORIGINS
    origins = {item.strip() for item in raw.split(",") if item.strip()}
    return frozenset(origins) if origins else DEFAULT_CORS_ALLOWED_ORIGINS


# T30: lida no IMPORT (o CORSMiddleware do main é construído uma vez — mudar
# a env exige restart, diferente de FINDBUS_RATE_LIMIT/FINDBUS_API_KEY, que
# são lidas por pedido). Log do que foi aceito / fallback, quando a env está
# presente:
_raw_cors_env = os.environ.get("FINDBUS_CORS_ORIGINS")
CORS_ALLOWED_ORIGINS: frozenset[str] = parse_cors_origins(_raw_cors_env)
if (_raw_cors_env or "").strip():
    if CORS_ALLOWED_ORIGINS is DEFAULT_CORS_ALLOWED_ORIGINS:
        logger.warning(
            "T30: FINDBUS_CORS_ORIGINS=%r não tem itens válidos — caindo no default local (%d origens)",
            _raw_cors_env, len(DEFAULT_CORS_ALLOWED_ORIGINS),
        )
    else:
        logger.info(
            "T30: CORS via FINDBUS_CORS_ORIGINS — %d origem(ns) aceita(s): %s",
            len(CORS_ALLOWED_ORIGINS), ", ".join(sorted(CORS_ALLOWED_ORIGINS)),
        )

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


# T30: limite de corpo de request nos POSTs (bytes). Default 64 KB — muito
# acima do payload real do /api/search (~centenas de bytes), então o
# comportamento local normal não muda; acima do teto → 413 no middleware,
# antes de gastar rate-limit/auth/rede. Lido por pedido (padrão DE-2).
DEFAULT_MAX_BODY_BYTES = 64 * 1024


def _max_body_bytes() -> int:
    """FINDBUS_MAX_BODY_BYTES (limite por request, em bytes; default 64 KB).

    ``0`` desliga o limite (explicitamente); valor inválido (< 0 ou não
    numérico) → default. Lido por pedido.
    """
    raw = (os.environ.get("FINDBUS_MAX_BODY_BYTES") or "").strip()
    if not raw:
        return DEFAULT_MAX_BODY_BYTES
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_BODY_BYTES
    return value if value >= 0 else DEFAULT_MAX_BODY_BYTES


def _hsts_max_age() -> int:
    """T30: FINDBUS_HSTS_MAX_AGE — Strict-Transport-Security só quando > 0.

    No-op em local (env ausente/inválida/<=0 → 0 → header ausente). Em
    deploy público por TLS, o proxy costuma já emitir HSTS; ligar aqui
    é o duplo seguro para quem serve a API direto.
    """
    raw = (os.environ.get("FINDBUS_HSTS_MAX_AGE") or "").strip()
    if not raw:
        return 0
    try:
        value = int(raw)
    except ValueError:
        return 0
    return value if value > 0 else 0


def _trusted_proxy() -> str | None:
    """T30: FINDBUS_TRUSTED_PROXY — IP/hostname do proxy controlado.

    Quando setada, o rate limit passa a usar o primeiro hop NÃO-confiado de
    ``X-Forwarded-For`` (a leitura anda da direita para a esquerda: o
    último hop é o do próprio proxy confiado). Sem a env, behavior atual:
    IP do socket (scope["client"]) — default local inalterado.

    Segurança (documentada): o header só é confiável quando a rede garante
    que o peer de socket É esse proxy (que reescreve o XFF). Cliente que
    conecta direto ao app e conhece o valor da env forja hops — por isso a
    env é opt-in e o default segue no socket.
    """
    raw = (os.environ.get("FINDBUS_TRUSTED_PROXY") or "").strip()
    return raw or None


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

    Ordem por pedido: (0) T30 — limite de corpo nos métodos com body
    (413 acima do teto, antes de qualquer coisa); (1) rate limit primeiro
    (proteção DoS); (2) auth. Preflight CORS (OPTIONS) atravessa sem
    limitar nem exigir key — quem decide o preflight é o CORSMiddleware
    interno.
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

    def _client_ip(self, scope: dict[str, Any]) -> str:
        """T30: IP usado na chave do rate limit.

        Default (sem FINDBUS_TRUSTED_PROXY): o IP do socket — behavior atual,
        local inalterado. Com a env setada: o primeiro hop NÃO-confiado de
        ``X-Forwarded-For`` (leitura da direita para a esquerda — o último
        hop é o do proxy confiado); sem header ou todos os hops confiados
        → volta ao IP do socket. Só é seguro com proxy controlado que
        reescreve o XFF (ver doc de _trusted_proxy).
        """
        trusted = _trusted_proxy()
        if not trusted:
            return self._request_ip(scope)
        xff = self._request_header(scope, "x-forwarded-for")
        if xff:
            hops = [h.strip() for h in xff.split(",") if h.strip()]
            for hop in reversed(hops):
                if hop != trusted:
                    return hop
        return self._request_ip(scope)

    @staticmethod
    async def _drain_body(receive: Any, limit: int) -> tuple[bytes | None, bool]:
        """Consome o corpo inteiro do request. Devolve (corpo, excedeu):
        corpo None = desconexão do cliente antes do fim (não é 413 — nada
        chega ao app; o servidor encerra o stream)."""
        body = b""
        while True:
            message = await receive()
            if message.get("type") == "http.disconnect":
                return None, False
            chunk = message.get("body", b"")
            body += chunk
            if len(body) > limit:
                return body, True
            if not message.get("more_body", False):
                return body, False

    @staticmethod
    def _replay_receive(body: bytes) -> Any:
        """Reentrega o corpo JÁ consumido (guarda do limite) ao app interno —
        o ASGI só permite ler o corpo uma vez (receive é um stream)."""
        state = {"sent": False}

        async def receive() -> dict[str, Any]:
            if not state["sent"]:
                state["sent"] = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        return receive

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
    def _hsts_header() -> tuple[bytes, bytes] | None:
        """T30: header HSTS quando FINDBUS_HSTS_MAX_AGE > 0 (None = no-op
        local — o header só sai com a env ativa)."""
        max_age = _hsts_max_age()
        if not max_age:
            return None
        return b"strict-transport-security", f"max-age={max_age}".encode("latin-1")

    @staticmethod
    def _hsts_headers() -> tuple[tuple[bytes, bytes], ...]:
        hsts = SecurityMiddleware._hsts_header()
        return (hsts,) if hsts else ()

    @staticmethod
    async def _json_response(scope: dict[str, Any], send: Any, status: int, body: dict[str, Any],
                             extra_headers: tuple[tuple[bytes, bytes], ...] = ()) -> None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = [
            (b"content-type", b"application/json; charset=utf-8"),
            *SecurityMiddleware._cors_headers_for_rejection(scope),
            *extra_headers,
            *_SECURITY_HEADERS,
            *SecurityMiddleware._hsts_headers(),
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

        # 0) T30: limite de corpo (métodos com body) — consome o stream,
        #    rejeita 413 acima do teto e reentrega o corpo para o app.
        #    Antes do rate limit: um body enorme não gasta token de bucket
        #    nem chega a gastar qualquer recurso de busca/rede.
        limit = _max_body_bytes()
        if limit > 0 and method in ("POST", "PUT", "PATCH", "DELETE"):
            body, exceeded = await self._drain_body(receive, limit)
            if body is None:
                return  # cliente desconectou antes do fim do corpo
            if exceeded:
                logger.warning("T30: body de %d bytes excede o teto de %d em %s → 413",
                               len(body), limit, path)
                await self._json_response(
                    scope, send, 413,
                    {"error": "Corpo da requisição excede o limite de tamanho da API."},
                )
                return
            receive = self._replay_receive(body)

        ip = self._client_ip(scope)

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
        hsts = self._hsts_headers()  # () no default local; 1 par com a env

        async def send_with_security(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {k.lower() for k, _ in headers}
                for name, value in _SECURITY_HEADERS:
                    if name not in present:
                        headers.append((name, value))
                for pair in hsts:
                    if pair[0] not in present:
                        headers.append(pair)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_security)
