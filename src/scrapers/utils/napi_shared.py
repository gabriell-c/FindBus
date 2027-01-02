"""Estado/lógica compartilhados da plataforma napi v3 (Buson + BusBud).

Premissa (documentada p/ o gate): o Buson (``buson.com.br``) é um
**white-label da BusBud** (``busbud.com``) — a MESMA plataforma, o MESMO
gateway napi e os **MESMOS ``geo_entity_id`` (UUID) de cidade nos dois
hosts** (confirmado nos probes 2027-01: SP/Rio idênticos nos dois). Os dois
módulos BFF (`buson_bff` / `busbud_bff`) diferem só em host/rotas de
bootstrap; tudo o que é "da plataforma" vive aqui, em 1 lugar:

- **cache de cidade compartilhada** (``NAPI_CITY_ID_CACHE``): 1 único dict de
  processo ``(nome, UF) -> geo_entity_id`` — quem resolve (sugestões do
  napi), enche p/ os dois módulos; "não existe" é memoizado (mesmo padrão
  do ``_CITY_ID_CACHE`` do FlixBus).
- **bootstrap guest com TTL** (``GuestSessionCache``): o token guest
  (cookie ``N``) é caro de obter (página de bootstrap fora do challenge —
  a rota muda por host: ``/termos`` no Buson, ``/pt/privacy`` no BusBud).
  Cada módulo tem a sua cache; a expiração é **UTC-epoch**
  (``time.time``, padrão ``src/utc.py``) e o re-bootstrap só acontece
  quando a sessão **venceu** (TTL 15-30min) ou um napi devolveu
  **401/404** (``invalidate()``).
- **loop de poll** (``poll_napi``): o loop de poll do napi com **teto
  wall-clock** — antes o pior caso era ~200s (20 tentativas × request +
  sleep de até 10s), estourando o orçamento do ``safe_search``; com o
  teto, estourou devolve ``None`` (o MESMO resultado de timeout de sempre:
  o ``_search_sync`` cai no browser como hoje).
"""
from __future__ import annotations

import json
import logging
import time

log = logging.getLogger(__name__)

# 1 único dict de processo p/ Buson + BusBud (mesma plataforma, mesmos
# UUIDs — ver docstring do módulo).
NAPI_CITY_ID_CACHE: dict[tuple[str, str], str | None] = {}

# Loop de poll do napi: teto de TENTATIVAS (o front clampa o intervalo em
# 10s) e teto TOTAL wall-clock (segundos) — com o teto, o pior caso cai de
# ~200s p/ ~30s.
NAPI_POLL_MAX_ATTEMPTS = 20
NAPI_POLL_WALL_CLOCK_S = 30.0

# TTL do bootstrap guest (s): faixa 15-30min; re-bootstrap só quando vencido
# ou 401/404 (invalidation). 15min = conservador p/ não segurar token
# vencido.
NAPI_GUEST_TTL_S = 900


class GuestSessionCache:
    """Bootstrap guest do napi com TTL (UTC-epoch) — 1 instância por host.

    ``bootstrap`` é a função do módulo que obtém ``{"cookies", "token"}``
    (ou None p/ falha). ``get()`` devolve a sessão em cache enquanto não
    vencida (TTL); ``force=True`` ou um ``invalidate()`` (401/404 do napi)
    força o re-bootstrap. A expiração é em **UTC-epoch** (``time.time``,
    padrão ``src/utc.py``) — independente de fuso, reprodutível no CI.
    """

    def __init__(self, ttl_s: int = NAPI_GUEST_TTL_S) -> None:
        self._ttl_s = ttl_s
        self._session: dict | None = None
        self._expires_at: float = 0.0

    def get(self, bootstrap, proxies: dict | None = None, force: bool = False) -> dict | None:
        """Sessão guest atual (cache p/ o TTL) ou None (bootstrap falhou)."""
        now = time.time()
        if not force and self._session is not None and now < self._expires_at:
            return self._session
        session = bootstrap(proxies)
        if session is None:
            return None
        self._session = session
        self._expires_at = now + self._ttl_s
        return session

    def invalidate(self) -> None:
        """401/404 do napi => token inválido: descarta e força re-bootstrap."""
        self._session = None
        self._expires_at = 0.0


def poll_napi(
    http,
    method: str,
    poll_url: str,
    headers: dict,
    cookies: dict | None,
    proxies: dict[str, str] | None,
    timeout_s: int,
    label: str = "napi",
    wall_clock_s: float = NAPI_POLL_WALL_CLOCK_S,
    max_attempts: int = NAPI_POLL_MAX_ATTEMPTS,
) -> dict | None:
    """Loop de poll do napi v3 com teto WALL-CLOCK (UTC-epoch via ``time.time``).

    Faz o ``GET`` em ``poll_url`` (``{base}{links.poll}&format=related``)
    até os ``trips`` chegarem; ``metadata.complete`` sem trechos fecha
    (busca legítima vazia). Devolve o JSON do poll final ou ``None`` em:
    falha de rede/HTTP >=400 (sessão expirada), JSON inválido, completo sem
    trechos, **estouro do teto wall-clock** (o MESMO resultado de timeout
    antigo — o caller cai no browser) ou esgotamento das tentativas.

    ``http`` é o wrapper fino do módulo (``_http(method, url, **kw)``);
    ``time.time``/``time.sleep`` são o relógio (mockáveis em testes).
    """
    deadline = time.time() + wall_clock_s
    for _ in range(max_attempts):
        if time.time() >= deadline:
            log.info(f"{label}: poll estourou o teto wall-clock (~{int(wall_clock_s)}s) — usando browser")
            return None
        try:
            pr = http(method, poll_url, headers=headers, cookies=cookies,
                      proxies=proxies, timeout=timeout_s)
        except Exception as e:
            log.warning(f"{label}: poll falhou ({type(e).__name__}: {e}) — usando browser")
            return None
        if pr.status_code == 409 or pr.status_code >= 400:
            log.info(f"{label}: poll HTTP {pr.status_code} (sessão de busca expirada) — usando browser")
            return None
        try:
            data = json.loads(pr.content)
        except ValueError:
            log.warning(f"{label}: poll não-JSON — usando browser")
            return None
        trips = data.get("trips") or []
        metadata = data.get("metadata") or {}
        if trips:
            return data
        if metadata.get("complete") or not (metadata.get("links") or {}).get("poll"):
            log.info(f"{label}: busca completa sem trechos — usando browser")
            return None
        # intervalo do napi (clampa 1-10s) — e o sleep NUNCA passa do teto
        # wall-clock (estourou, a próxima iteração devolve None acima).
        interval_s = max(1, min(10, int(metadata.get("interval") or 2000) // 1000))
        remaining = deadline - time.time()
        if remaining <= 0:
            log.info(f"{label}: poll estourou o teto wall-clock (~{int(wall_clock_s)}s) — usando browser")
            return None
        time.sleep(min(interval_s, remaining))
    log.info(f"{label}: poll esgotou o teto de tentativas — usando browser")
    return None
