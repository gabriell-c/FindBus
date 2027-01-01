"""AUDITORIA — registra cada decisão de rotação em JSONL (um evento por linha).

Permite responder depois: "por que essa busca saiu por esse IP?", "quantas
saídas queimaram?", "qual identidade sobreviveu?". O estado do stealth hoje
é uma foto; o histórico fica aqui, barato e append-only.

- Arquivo: ``data/stealth_state/rotation_events.jsonl``
- Rola em ``data/stealth_state/rotation_events.old.jsonl`` ao passar de
  ``max_lines`` (não é banco, só auditoria de curto prazo)

Formato dos eventos (sempre com ``ts`` UTC-epoch, campos aditivos):

- ``pair_selected``/``success``/``failure``/``direct_retry``/
  ``identity_retired``/``refresh``: ``{ts, event, source, exit, identity,
  signals?, level?}``.
- ``bff_drift`` (T1 — sentinela de drift): a BFF respondeu mas o parser
  extraiu zero segmentos (shape mudou do lado da fonte). Campos
  ``shape_hash`` (``shape_fingerprint`` do payload recebido) e
  ``missing_keys`` (chaves de topo esperadas que faltam no payload). O
  block detector usa a RECENTEZ desse evento p/ atribuir o
  ``zero_results`` à fonte em vez de subir a suspeita do IP de saída.
- ``success``/``failure`` com métricas de busca (T2): podem carregar os
  campos aditivos ``path`` ("bff" = a busca resolveu na BFF direta, sem
  browser; "browser" = caminho browser) e ``duration_s`` (duração da busca,
  em segundos). O leitor de ``GET /api/sources`` usa esses campos p/
  ``path_bff_ratio`` e ``p50_latency_s`` por fonte.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

from src.config import BASE_DIR

log = logging.getLogger(__name__)

_EVENT_DIR = BASE_DIR / "data" / "stealth_state"
_EVENT_FILE = _EVENT_DIR / "rotation_events.jsonl"
_MAX_LINES = 5000


class RotationAudit:
    """Logger de eventos de rotação (thread-safe, não bloqueante em falha de disco)."""

    def __init__(self, path: Path | None = None, max_lines: int = _MAX_LINES) -> None:
        self.path = Path(path) if path else _EVENT_FILE
        self.max_lines = max_lines
        self._lock = threading.Lock()

    def record(self, event: str, *, exit_key: str, source: str,
               identity_seed: int | None = None, signals: dict[str, object] | None = None,
               **extra) -> None:
        """Escreve um evento. ``event``: pair_selected, success, failure,
        identity_retired, direct_retry, refresh, bff_drift (T1; veja
        ``record_bff_drift`` e a docstring do módulo p/ os campos).

        ``**extra`` é aditivo: campos como ``path``/``duration_s`` (T2,
        eventos success/failure de busca) ou ``shape_hash``/``missing_keys``
        (T1, bff_drift) entram no evento sem quebrar os gravadores antigos.
        Valores ``None`` não são gravados (o campo fica ausente, honesto)."""
        entry = {
            "ts": round(time.time(), 3),
            "event": event,
            "source": source,
            "exit": exit_key,
            "identity": identity_seed,
        }
        if signals:
            entry["signals"] = signals
        entry.update({k: v for k, v in extra.items() if v is not None})
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
                self._gc_locked()
            except OSError as e:
                # Auditoria nunca quebra a busca
                log.warning(f"RotationAudit: falha ao gravar {event}: {e}")

    def _gc_locked(self) -> None:
        """Rolou do teto: move pra .old e recomeça (não apaga histórico)."""
        try:
            with open(self.path, encoding="utf-8") as f:
                n = sum(1 for _ in f)
            if n > self.max_lines:
                old = self.path.with_suffix(".old.jsonl")
                if old.exists():
                    old.unlink()
                os.replace(self.path, old)
                # recria o arquivo principal (recomeça, sem perda: .old guarda)
                with open(self.path, "a", encoding="utf-8"):
                    pass
        except OSError:
            pass

    def tail(self, n: int = 20) -> list:
        """Últimos ``n`` eventos (pra ``stealth doctor``)."""
        if not self.path.exists():
            return []
        with open(self.path, encoding="utf-8") as f:
            lines = f.readlines()
        out = []
        for line in lines[-n:]:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def has_recent_event(self, event: str, *, source: str | None = None,
                         within_s: float, scan: int = 500) -> bool:
        """True se o JSONL tem evento de tipo ``event`` (e de ``source``,
        quando dada) com ``ts`` nos últimos ``within_s`` segundos
        (UTC-epoch — relógio central do projeto, ver ``src/utc.py``).

        T1 (atribuição correta): o block detector pergunta se a fonte
        sofreu ``bff_drift`` recente p/ decidir se um ``zero_results``
        cabe à fonte (shape mudou) ou à saída (IP bloqueado). Lê só as
        últimas ``scan`` linhas do arquivo principal — auditoria é de
        curto prazo; o .old não entra na janela de atribuição.
        """
        now = time.time()
        for entry in reversed(self.tail(scan)):
            if entry.get("event") != event:
                continue
            if source is not None and entry.get("source") != source:
                continue
            ts = entry.get("ts")
            # Tolera até 1s de drift de relógio (ajuste de NTP em VMs/CI):
            # um evento cujo ts está levemente NO FUTURO segue "recente".
            if isinstance(ts, (int, float)) and -1.0 <= now - ts <= within_s:
                return True
        return False


audit = RotationAudit()


def _last_bff_drift_shape(reader, source: str, scan: int = 500) -> str | None:
    """P1: shape_hash do ÚLTIMO ``bff_drift`` da fonte (ou None)."""
    for entry in reversed(reader.tail(scan)):
        if entry.get("event") == "bff_drift" and entry.get("source") == source:
            return entry.get("shape_hash")
    return None


def record_bff_drift(*, source: str, exit_key: str, shape_hash: str,
                     missing_keys: list[str] | None = None) -> None:
    """T1 (sentinela de drift): a BFF respondeu mas o parser extraiu ZERO
    segmentos — suspeito de mudança de shape do lado da fonte (renomeou
    campo, trocou a forma da viagem).

    Grava o evento ``bff_drift`` com o shape do payload recebido
    (``shape_hash``, via o ``shape_fingerprint`` do módulo BFF da fonte) e
    as chaves de topo esperadas que faltam (``missing_keys``). NADA disso
    puni a saída — é exatamente esse evento que faz o block detector
    atribuir o ``zero_results`` à fonte, não ao IP (ver
    ``block_detector.recent_bff_drift``).

    P1 (falso positivo): um zero com shape IDÊNTICO ao último
    ``bff_drift`` da fonte e SEM chaves faltantes é um zero legítimo
    repetido (ex.: rota sem oferta num dia), não drift — não grava,
    evitando alerta "shape mudou?" falso e a absolvição prolongada do
    ``zero_results``. Shape novo ou chave faltando continua gravando.
    """
    keys = list(missing_keys or [])
    if not keys and _last_bff_drift_shape(audit, source) == shape_hash:
        log.debug(
            "record_bff_drift: zero com shape estável p/ %s — "
            "não é drift, sem novo evento", source,
        )
        return
    audit.record(
        "bff_drift",
        exit_key=exit_key,
        source=source,
        shape_hash=shape_hash,
        missing_keys=keys,
    )
