"""EXIT MANAGER — pool de saídas de IP 100% grátis, construído do zero.

Pipeline: colheita de listas públicas -> validação contra alvos reais
(200 + latência) -> pontuação -> rotação ponderada. O baixo volume do
projeto (teto de buscas/hora) é o que torna saída grátis viável: cada IP
carrega ~1 request/10min, impossível de flaggar isoladamente.

T13 (validação multi-alvo): a saída é testada em 1 alvo por família BFF
(``stealth.validator_urls`` — default: clickbus web, API do FlixBus, API da
plataforma10) e só PONTUA se passar em ``validator_min_passes`` alvos
(default 2 de 3). Motivo: proxy grátis de rota única costuma alcançar 1
site e não os outros — validar em uma família só aprovava saída inútil
para as demais BFFs. Revalidação rápida (``quick=True``) continua de olho
no 1º alvo: é renovação, não classificação.

Estado persistido em ``data/stealth_state/pool.json``.
"""
from __future__ import annotations

import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from src.config import BASE_DIR, settings

log = logging.getLogger(__name__)

_POOL_DIR = BASE_DIR / "data" / "stealth_state"
_POOL_FILE = _POOL_DIR / "pool.json"

_DIRECT_KEY = "direct"


@dataclass
class ExitRecord:
    key: str            # "ip:port" ou "direct"
    proxy: str | None = None  # "http://ip:port"; None = IP direto
    successes: int = 0
    failures: int = 0
    last_used: float = 0.0
    last_validated: float = 0.0
    cooldown_until: float = 0.0
    blacklist_until: float = 0.0
    suspicion_strikes: int = 0
    last_latency_s: float = 0.0   # média das tentativas válidas (0 = desconhecido)

    @property
    def score(self) -> float:
        total = self.successes + self.failures
        if total == 0:
            return 0.5  # ainda não validado: neutro
        return self.successes / total

    def is_available(self, now: float) -> bool:
        return now >= self.cooldown_until and now >= self.blacklist_until


@dataclass
class PoolState:
    exits: dict[str, ExitRecord] = field(default_factory=dict)
    last_harvest: float = 0.0
    last_refresh: float = 0.0


class ExitPool:
    """Gerencia a vida útil do pool: coleta, valida, pontua, escolhe, pune."""

    def __init__(self, state_file: Path = _POOL_FILE) -> None:
        self.state_file = Path(state_file)
        self.state = self._load()

    # ── persistência ─────────────────────────────────────────────────

    def _load(self) -> PoolState:
        if not self.state_file.exists():
            return PoolState()
        raw = json.loads(self.state_file.read_text(encoding="utf-8"))
        exits = {k: ExitRecord(**v) for k, v in raw.get("exits", {}).items()}
        return PoolState(exits=exits, last_harvest=raw.get("last_harvest", 0.0),
                         last_refresh=raw.get("last_refresh", 0.0))

    def _save(self) -> None:
        """Persiste o estado — BEST-EFFORT por design.

        O estado continua válido em memória; a falha de persistir (ex.:
        Windows + OneDrive com `pool.json`/`pool.tmp` travado por sync/AV —
        WinError 32 / Errno 13) NÃO pode contaminar a busca: antes o
        OSError escapava p/ o safe_search e fazia a fonte "errar" por causa
        de disco, não de rede (2027-01, reportado no dev: busca 500 em
        quiet hours com o pool todo em cooldown). A próxima gravação
        reescreve o arquivo inteiro (payload derivado do estado em
        memória), então perder um save é tolerável.
        """
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"exits": {k: self._dump_exit(v) for k, v in self.state.exits.items()},
             "last_harvest": self.state.last_harvest,
             "last_refresh": self.state.last_refresh},
            ensure_ascii=False, indent=2,
        )
        tmp = self.state_file.with_suffix(".tmp")
        try:
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, self.state_file)
        except OSError as exc:
            # OneDrive/sync/AV segurou o arquivo (WinError 32 / Errno 13):
            # loga e segue — a busca não pode morrer por causa de disco.
            # Tenta limpar o .tmp órfão; falha no cleanup é irrelevante.
            log.warning("ExitPool: falha ao persistir %s: %s — estado segue em memória",
                        self.state_file.name, exc)
            tmp.unlink(missing_ok=True)

    @staticmethod
    def _dump_exit(rec: ExitRecord) -> dict:
        return rec.__dict__

    # ── colheita ─────────────────────────────────────────────────────

    def _parse_candidates(self, source) -> list[str]:
        """Extrai 'ip:port' de uma resposta (JSON ou texto puro) e prefixa o scheme da fonte."""
        from curl_cffi import requests

        resp = requests.get(source.url, impersonate="chrome", timeout=25)
        if resp.status_code != 200 or not resp.content:
            log.warning(f"ExitPool: fonte {source.scheme} respondeu {resp.status_code}")
            return []
        raw = resp.content.decode("utf-8", "ignore")
        items: list = []
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict):
                items = data.get("proxy_list", data.get("items", []))
        except json.JSONDecodeError:
            items = []
        if not items:
            items = [ln.strip() for ln in raw.splitlines()]  # texto puro: 1 proxy por linha
        out: list[str] = []
        for item in items:
            s = str(item).strip()
            host, _, port = s.partition(":")
            if not host or not port or host in ("0.0.0.0", "127.0.0.1"):
                continue
            out.append(f"{source.scheme}://{host}:{port}")
        return out

    def harvest(self) -> list[str]:
        """Colhe candidatos das fontes configuradas. Retorna URLs de saída ('scheme://ip:port') únicas."""
        seen: set = set()
        candidates: list[str] = []
        for source in settings.stealth.harvester_sources:
            try:
                for key in self._parse_candidates(source):
                    if key not in seen and key not in self.state.exits:
                        seen.add(key)
                        candidates.append(key)
            except Exception as e:
                log.warning(f"ExitPool: falha na fonte {source.scheme}: {e}")
        self.state.last_harvest = time.time()
        self._save()
        log.info(f"ExitPool: {len(candidates)} candidatos novos colhidos")
        return candidates

    # ── validação (T13: multi-alvo, 1 por família BFF) ───────────────

    def _validator_targets(self) -> list[str]:
        """Alvos de validação (T13) — famílias BFF diferentes.

        Usa ``stealth.validator_urls`` (default: clickbus web, API do
        FlixBus, API da plataforma10). Lista vazia no yaml -> fallback no
        alvo único legado ``validator_url``.
        """
        cfg = settings.stealth
        targets = [u for u in (cfg.validator_urls or []) if u]
        return targets or [cfg.validator_url]

    @staticmethod
    def _min_passes(n_targets: int) -> int:
        """Mínimo de alvos p/ a saída pontuar: ``validator_min_passes``
        (default 2), clamped na lista — com 1 alvo, exige 1 (legado)."""
        return max(1, min(settings.stealth.validator_min_passes, n_targets))

    def _validate_one(self, key: str, quick: bool = False) -> ExitRecord | None:
        """Testa contra os alvos de validação. Retorna record só se passar.

        T13 (multi-alvo): a validação completa faz 1 tentativa por alvo de
        ``validator_urls`` (famílias BFF diferentes — 1 alvo alcançável não
        garante o resto) e SÓ pontua a saída que passou em
        ``>= validator_min_passes`` alvos; o score de estreia é
        passado/total (2 de 3 -> 0.67, meia-confiança; 3 de 3 -> 1.0).
        ``quick=True`` (revalidação de fundo de saídas existentes): 1
        tentativa no 1º alvo — o objetivo é renovar a checagem, não
        classificar (comportamento do quick antigo, com alvo único).
        Saída com histórico mantém os contadores (só last_validated e
        latência se atualizam) — não reclassifica quem já provou.
        """
        from curl_cffi import requests

        cfg = settings.stealth
        proxies = {"http": key, "https": key}
        all_targets = self._validator_targets()
        targets = [all_targets[0]] if quick else all_targets
        min_passes = 1 if quick else self._min_passes(len(targets))
        timeout = min(cfg.validator_timeout_s, 4.0) if quick else cfg.validator_timeout_s
        passed = 0
        latencies: list[float] = []
        for target in targets:
            t0 = time.time()
            try:
                r = requests.get(
                    target,
                    impersonate="chrome",
                    proxies=proxies,
                    timeout=timeout,
                )
                if r.status_code == 200:
                    passed += 1
                    latencies.append(time.time() - t0)
            except Exception as e:
                log.debug(f"exit_pool: validação de '{key}' falhou em {target} ({type(e).__name__}) — tenta o próximo alvo")
                continue
        if passed < min_passes:
            if not quick:
                log.debug(f"exit_pool: '{key}' passou em {passed}/{len(targets)} alvos "
                          f"(mínimo {min_passes}) — não pontua (T13)")
            return None
        rec = self.state.exits.get(key)
        if rec is None:
            rec = ExitRecord(key=key, proxy=key)
            self.state.exits[key] = rec
        rec.last_validated = time.time()
        rec.last_latency_s = (sum(latencies) / len(latencies)) if latencies else rec.last_latency_s
        # score de estreia: passado/total — 3/3 perfeito, 2/3 meia-confiança
        # (mantém se já tinha histórico bom)
        if rec.successes + rec.failures == 0:
            rec.successes, rec.failures = passed, len(targets) - passed
        return rec

    def validate(self, candidates: list[str], limit: int, quick: bool = False) -> int:
        """Valida até ``limit`` candidatos em paralelo. Retorna quantos entraram no pool."""
        taken = candidates[:limit]
        if not taken:
            return 0
        workers = min(8, len(taken))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = {ex.submit(self._validate_one, k, quick): k for k in taken}
            ok = 0
            for fut in as_completed(futures):
                if fut.result() is not None:
                    ok += 1
        self._save()
        log.info(f"ExitPool: validação{' (rápida)' if quick else ''} -> {ok}/{len(taken)} candidatos aprovados")
        return ok

    def available_count(self) -> int:
        """Saídas disponíveis agora (sem cooldown/blacklist, score >= 0.5)."""
        return len(self._available())

    def _available(self) -> list[ExitRecord]:
        now = time.time()
        return [e for e in self.state.exits.values() if e.is_available(now) and e.score >= 0.5]

    def ensure_pool(self, min_valid: int | None = None, force_harvest: bool = False) -> int:
        """Garante que o pool tenha pelo menos ``min_valid`` saídas válidas.

        Pool já com saída suficiente recebe só uma revalidação rápida
        (2-3 saídas, timeout curto) — o harvest bloqueante (lotes de 50
        até 90s) é pago apenas quando o pool está fraco ou vazio, ou
        quando ``force_harvest=True``. Retorna o total de saídas
        disponíveis.
        """
        cfg = settings.stealth
        min_valid = min_valid if min_valid is not None else cfg.min_valid_pool
        now = time.time()
        # tentativa recente: não revalidar toda busca (pool pode ser pequeno por tempo)
        if not force_harvest and now - self.state.last_refresh < cfg.pool_refresh_minutes * 60:
            return len(self._available())

        self.gc(cfg.max_pool_age_hours)  # limpa mortos antes de colhar de novo
        strong = [e.key for e in self._available()]
        # Pool forte: não recolher — a 1ª busca do dia só paga o harvest quando
        # não há saída suficiente para a busca prosseguir com segurança.
        if not force_harvest and len(strong) >= min_valid:
            self.validate(strong[:3], 3, quick=True)
            self.state.last_refresh = time.time()
            self._save()
            return len(self._available())

        candidates = self.harvest()
        tested = 0
        t0 = time.time()
        while True:
            if len(self._available()) >= min_valid:
                break
            if not candidates or tested >= 200 or time.time() - t0 > 90:
                break
            batch, candidates = candidates[:50], candidates[50:]
            self.validate(batch, 50)
            tested += len(batch)
        # colheita não completou o mínimo: revalida rápido o que já existe para
        # não confiar em saída que morreu depois da última checagem
        pool_now = [e.key for e in self._available()]
        if len(pool_now) < min_valid:
            self.validate(pool_now[:10], 10, quick=True)
        self.state.last_refresh = time.time()
        self._save()
        return len(self._available())

    # ── rotação / punição ────────────────────────────────────────────

    def pick(self) -> ExitRecord | None:
        """Menor uso primeiro (nunca-usado tem prioridade), depois score, depois
        latência. Só saídas disponíveis (sem cooldown/blacklist) e score >= 0.5."""
        now = time.time()
        eligible = [
            e for e in self.state.exits.values()
            if e.is_available(now) and e.score >= 0.5
        ]
        if not eligible:
            return None
        # desempate: o que foi menos usado, então o mais confiável, então o mais rápido
        eligible.sort(key=lambda e: (e.last_used, -e.score, e.last_latency_s))
        chosen = eligible[0]
        chosen.last_used = now
        self._save()
        return chosen

    def gc(self, max_age_hours: int) -> int:
        """Remove saídas mortas antigas (sem sucesso recente e com escore baixo).

        Proxies grátis morrem rápido; segurar centenas de mortos no estado
        só atrasa a colheita. Retorna quantas foram removidas.
        """
        now = time.time()
        cutoff = now - max_age_hours * 3600
        dead = [
            k for k, e in self.state.exits.items()
            if e.score < 0.5 and max(e.last_used, e.last_validated) < cutoff
        ]
        for k in dead:
            del self.state.exits[k]
        if dead:
            self._save()
            log.info(f"ExitPool: GC removeu {len(dead)} saídas mortas antigas")
        return len(dead)

    def record_success(self, key: str) -> None:
        rec = self.state.exits.get(key) or (
            self.state.exits.setdefault(key, ExitRecord(key=key))
        )
        rec.successes += 1
        rec.last_used = time.time()
        # recuperação: sucesso decai a suspeita
        rec.suspicion_strikes = max(0, rec.suspicion_strikes - 1)
        self._save()

    def record_failure(self, key: str, *, cooldown: bool) -> None:
        """Falha com sinal de bloqueio: strike + cooldown (ou blacklist em 2 strikes)."""
        cfg = settings.stealth
        rec = self.state.exits.get(key) or self.state.exits.setdefault(key, ExitRecord(key=key))
        rec.failures += 1
        rec.last_used = time.time()
        rec.suspicion_strikes += 1
        now = time.time()
        if rec.suspicion_strikes >= 2:
            rec.blacklist_until = now + cfg.blacklist_minutes * 60
            log.warning(f"ExitPool: {key} na blacklist por {cfg.blacklist_minutes}min (2 strikes)")
        else:
            rec.cooldown_until = now + cfg.cooldown_minutes * 60
            log.warning(f"ExitPool: {key} em cooldown {cfg.cooldown_minutes}min (suspeita)")
        self._save()
