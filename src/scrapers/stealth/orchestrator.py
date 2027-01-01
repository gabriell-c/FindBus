"""ROTATION POLICY — o cérebro: pareia cada saída de IP com uma identidade
("pessoa") e rotaciona o par sob três pressões: uso excessivo, suspeita de
bloqueio e refresh do pool.

Fluxo de uma busca:
    pacer (ritmo humano)
      -> escolher saída (proxy válido ou IP direto)
      -> identidade pareada com essa saída (nova se o par esgotou)
      -> SearchSession (proxy no browser + no HTTP + perfil persistente)
      -> report(signais) -> sucesso: decai suspeita / falha: cooldown do IP

T1: ``zero_results`` com ``bff_drift`` recente da MESMA fonte é atribuído à
fonte (shape da BFF mudou) — não sobe a suspeita da saída
(``recent_bff_drift`` do block detector).
T2: ``report(path, duration_s)`` alimenta a auditoria com o caminho da busca
("bff"/"browser") e a duração — campos lidos pelo futuro ``/api/sources``.
"""
from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from contextlib import contextmanager
from typing import Iterator

from src.config import BASE_DIR, settings
from src.scrapers.stealth.block_detector import BlockDetector, recent_bff_drift
from src.scrapers.stealth.audit import audit
from src.scrapers.stealth.exit_pool import ExitPool
from src.scrapers.stealth.identity import IdentityBundle, IdentityManager, stealth_init_script
from src.scrapers.utils.stealth import pacer

log = logging.getLogger(__name__)

_STATE_DIR = BASE_DIR / "data" / "stealth_state"
_PAIRS_FILE = _STATE_DIR / "pairs.json"  # {pairs: {exit: {seed, uses, cap}}, flags: {seed: [exits com challenge]}}

_direct_locks: dict[str, threading.Lock] = {}
_lock_guard = threading.Lock()


def _profile_lock(key: str) -> threading.Lock:
    with _lock_guard:
        return _direct_locks.setdefault(key, threading.Lock())


def _load_state() -> dict[str, dict]:
    """Carrega pares + flags de identidade. Compatível com o formato antigo
    (só pares) — migra automaticamente."""
    state: dict[str, dict] = {"pairs": {}, "flags": {}}
    if _PAIRS_FILE.exists():
        raw = json.loads(_PAIRS_FILE.read_text(encoding="utf-8"))
        if "pairs" in raw:
            state["pairs"] = raw.get("pairs", {})
            state["flags"] = {k: set(v) for k, v in raw.get("flags", {}).items()}
        else:
            state["pairs"] = raw  # formato antigo: {exit_key: {seed, uses, updated}}
    return state


def _save_state(state: dict[str, dict]) -> None:
    _PAIRS_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {"pairs": state["pairs"], "flags": {k: sorted(v) for k, v in state["flags"].items()}}
    tmp = _PAIRS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, _PAIRS_FILE)


class SearchSession:
    """Uma busca com par (saída, identidade) fixo — coerente do HTTP ao browser."""

    def __init__(self, source: str, exit_key: str, proxy_url: str | None,
                 identity: IdentityBundle | None, pairs: dict[str, dict]) -> None:
        self.source = source
        self.exit_key = exit_key            # "direct" ou "ip:port"
        self.proxy_url = proxy_url          # None = IP direto da máquina
        self.identity = identity
        self._pairs_ref = pairs
        self._reported = False
        self._created_at = time.time()      # T2: origem da duration_s automática

    @property
    def proxies(self) -> dict | None:
        if not self.proxy_url:
            return None
        return {"http": self.proxy_url, "https": self.proxy_url}

    @contextmanager
    def browser(self) -> Iterator:
        """Contexto Chromium anti-detecção com perfil da identidade + proxy do par."""
        from patchright.sync_api import sync_playwright

        if self.identity is None:
            # stealth desabilitado: comportamento legado (perfil por fonte, UA fixa)
            profile_key = self.source
            user_data_dir = None
            launch_kwargs: dict = {}
        else:
            profile_key = f"id-{self.identity.seed}"
            from src.scrapers.stealth.identity import IdentityManager
            user_data_dir = str(IdentityManager().profile_dir(self.identity.seed))
            launch_kwargs = dict(self.identity.context_kwargs())

        with _profile_lock(profile_key):
            with sync_playwright() as p:
                kwargs: dict = {
                    "headless": not settings.stealth.headed,
                    **launch_kwargs,
                }
                if user_data_dir:
                    kwargs["user_data_dir"] = user_data_dir
                if self.proxy_url:
                    kwargs["proxy"] = {"server": self.proxy_url}
                context = p.chromium.launch_persistent_context(**kwargs)
                try:
                    if self.identity is not None:
                        context.add_init_script(stealth_init_script(self.identity))
                    yield context
                finally:
                    context.close()
                    log.debug(f"SearchSession: browser '{profile_key}' fechado")

    def report(self, *, http_error: bool = False, challenge: bool = False,
               zero_results: bool = False, timeout: bool = False,
               path: str | None = None, duration_s: float | None = None) -> None:
        """Alimenta o block detector + pool + contador do par. Idempotente.

        T2 (métricas por fonte, aditivo): ``path`` documenta o caminho que
        a busca usou ("bff" = BFF direta, sem browser; "browser" = caminho
        browser) e ``duration_s`` a duração da busca em segundos (quando
        omitida, mede automaticamente do ``begin_search`` ao report). A
        auditoria grava os dois no evento success/failure — é o que o leitor
        de ``GET /api/sources`` (T2) usa p/ ``path_bff_ratio`` e
        ``p50_latency_s``.
        """
        if self._reported:
            return
        self._reported = True
        if duration_s is None:
            duration_s = round(time.time() - self._created_at, 3)
        orchestrator.observe(self, http_error=http_error, challenge=challenge,
                             zero_results=zero_results, timeout=timeout,
                             path=path, duration_s=duration_s)


class StealthOrchestrator:
    def __init__(self) -> None:
        self.pool = ExitPool()
        self.detector = BlockDetector()
        self.identities = IdentityManager()
        state = _load_state()
        self._pairs: dict[str, dict] = state["pairs"]
        self._flags: dict[str, set] = state["flags"]  # seed(str) -> saídas com challenge
        self._lock = threading.Lock()

    def _persist(self) -> None:
        _save_state({"pairs": self._pairs, "flags": self._flags})

    # ── seleção do par ───────────────────────────────────────────────

    def _pick_exit(self) -> tuple[str, str | None]:
        """Escolhe a saída: proxy válido (menos usado), senão IP direto se permitido."""
        cfg = settings.stealth
        with self._lock:
            exit_rec = self.pool.pick()
            if exit_rec is not None and not self.detector.is_suspect(exit_rec.key):
                return exit_rec.key, exit_rec.proxy
            if cfg.direct_ip_fallback:
                log.info("StealthOrchestrator: sem saída limpa (ou todas suspeitas) — usando IP direto")
                return "direct", None
            log.warning("StealthOrchestrator: sem saídas disponíveis e fallback direto desligado")
            return "direct", None

    def _pick_identity(self, exit_key: str) -> IdentityBundle | None:
        """Identidade pareada com a saída. Teto de usos por par é aleatório
        (3-7 ao redor do padrão) — teto fixo também é fingerprint de robô."""
        cfg = settings.stealth
        with self._lock:
            pair = self._pairs.get(exit_key)
            cap = pair.get("cap", cfg.pair_max_uses) if pair else cfg.pair_max_uses
            if pair and pair["uses"] < cap and not self.detector.is_suspect(exit_key):
                return self.identities.load(pair["seed"])
            used_seeds = {p["seed"] for p in self._pairs.values()}
            seed = self.identities.new_seed(used_seeds)
            identity = self.identities.load(seed)
            jitter = random.randint(max(2, cfg.pair_max_uses - 2), cfg.pair_max_uses + 2)
            self._pairs[exit_key] = {"seed": seed, "uses": 0, "cap": jitter, "updated": time.time()}
            self._persist()
            log.info(f"StealthOrchestrator: nova identidade seed={seed} para saída '{exit_key}' (teto {jitter})")
            return identity

    def retry_direct(self, source: str) -> SearchSession | None:
        """Retry por IP direto (último recurso confiável) quando a saída do par falha.

        Não repete o pacing (o par principal já esperou) e não usa proxy —
        preserva a identidade sintética (mesma "cara"), só troca a saída.
        Retorna None se ``direct_ip_fallback`` estiver desligado.
        """
        if not settings.stealth.direct_ip_fallback:
            log.warning(f"StealthOrchestrator[{source}]: retry_direct ignorado — direct_ip_fallback desligado")
            return None
        identity = self._pick_identity("direct")
        log.info(f"StealthOrchestrator[{source}]: retry por IP direto (identidade {identity.seed if identity else '-'})")
        audit.record(
            "direct_retry",
            exit_key="direct",
            source=source,
            identity_seed=identity.seed if identity else None,
        )
        return SearchSession(source, "direct", None, identity, self._pairs)

    def begin_search(self, source: str) -> SearchSession:
        """Inicia uma busca: ritmo humano + par (saída, identidade) coerente."""
        pacer.wait_for_slot(source)
        if not settings.stealth.enabled:
            return SearchSession(source, "direct", None, None, self._pairs)
        self.pool.ensure_pool()
        exit_key, proxy_url = self._pick_exit()
        identity = self._pick_identity(exit_key)
        log.info(f"StealthOrchestrator[{source}]: saída={exit_key} identidade={identity.seed if identity else '-'}")
        audit.record(
            "pair_selected",
            exit_key=exit_key,
            source=source,
            identity_seed=identity.seed if identity else None,
        )
        return SearchSession(source, exit_key, proxy_url, identity, self._pairs)

    # ── observação / rotação ─────────────────────────────────────────

    def _retire_identity_if_burned(self, session: SearchSession) -> None:
        """Challenge é por IP, mas se a MESMA cara levou challenge em N saídas
        diferentes, o fingerprint em si ficou marcado — queima a identidade."""
        cfg = settings.stealth
        if session.identity is None or session.exit_key == "direct":
            return
        seed_key = str(session.identity.seed)
        with self._lock:
            self._flags.setdefault(seed_key, set()).add(session.exit_key)
            if len(self._flags[seed_key]) >= cfg.identity_retire_challenges:
                burned = len(self._flags[seed_key])
                self.identities.forget(session.identity.seed)
                for exit_key in [k for k, p in self._pairs.items() if p.get("seed") == session.identity.seed]:
                    del self._pairs[exit_key]
                del self._flags[seed_key]
                self._persist()
                audit.record(
                    "identity_retired",
                    exit_key=session.exit_key,
                    source=session.source,
                    identity_seed=session.identity.seed,
                    burned_exits=burned,
                )
                log.warning(f"StealthOrchestrator: identidade {session.identity.seed} queimada "
                           f"({cfg.identity_retire_challenges} saídas com challenge) — nova cara na próxima busca")

    def observe(self, session: SearchSession, *, http_error: bool, challenge: bool,
                zero_results: bool, timeout: bool,
                path: str | None = None, duration_s: float | None = None) -> None:
        cfg = settings.stealth
        # T1 (atribuição correta): zero_results SÓ é sinal da saída quando a
        # fonte não sofreu bff_drift recente — se a BFF mudou de shape, o
        # zero é culpa da fonte (parser zerou no fallback), não do IP.
        drift_blamed = False
        if zero_results and not (http_error or challenge or timeout):
            if recent_bff_drift(audit, session.source):
                zero_results = False
                drift_blamed = True
                log.info(f"StealthOrchestrator[{session.source}]: zero_results atribuído à bff_drift "
                         f"recente — a saída NÃO é punida (ver auditoria)")
        level = self.detector.signal_level(http_error=http_error, challenge=challenge,
                                           zero_results=zero_results, timeout=timeout)
        exit_key = session.exit_key
        _seed = session.identity.seed if session.identity else None
        _signals = {"http_error": http_error, "challenge": challenge,
                    "zero_results": zero_results, "timeout": timeout}
        # T2: métricas aditivas no evento de busca (leitor do /api/sources)
        _metrics = {"path": path, "duration_s": duration_s}
        if level > 0:
            audit.record("failure", exit_key=exit_key, source=session.source,
                         identity_seed=_seed, signals=_signals, level=round(level, 2),
                         drift_blamed=drift_blamed or None, **_metrics)
            _score, suspect = self.detector.record(exit_key, level)
            # Qualquer falha (4xx/challenge/zero) pune a saída: 1ª -> cooldown,
            # 2ª consecutiva -> blacklist (record_failure acumula strikes e
            # record_success os decai). Assim um proxy fraco esgota rápido e o
            # fallback direto assume sem travar a busca.
            if exit_key != "direct":
                self.pool.record_failure(exit_key, cooldown=True)
            if challenge or http_error:
                self._retire_identity_if_burned(session)
            if exit_key == "direct" and suspect:
                log.warning("StealthOrchestrator: IP DIRETO suspeito de bloqueio — "
                            "o pool de saídas está todo indisponível; considere VPN grátis à mão")
        else:
            audit.record("success", exit_key=exit_key, source=session.source,
                         identity_seed=_seed,
                         drift_blamed=drift_blamed or None, **_metrics)
            self.detector.record(exit_key, 0.0)
            if exit_key != "direct":
                self.pool.record_success(exit_key)
            with self._lock:
                pair = self._pairs.get(exit_key)
                if pair:
                    pair["uses"] += 1
                    pair["updated"] = time.time()
                    cap = pair.get("cap", cfg.pair_max_uses)
                    if pair["uses"] >= cap:
                        del self._pairs[exit_key]
                        log.info(f"StealthOrchestrator: par '{exit_key}' esgotado (usos {pair['uses']}) — próxima busca usa nova identidade")
                    self._persist()

    def refresh_pool(self, force: bool = False) -> int:
        """Colheita + validação forçada (force) — ou o ensure do prazo."""
        if force:
            self.pool.state.last_refresh = 0.0
        return self.pool.ensure_pool(force_harvest=force)


orchestrator = StealthOrchestrator()
