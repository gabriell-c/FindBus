"""AUDITORIA — registra cada decisão de rotação em JSONL (um evento por linha).

Permite responder depois: "por que essa busca saiu por esse IP?", "quantas
saídas queimaram?", "qual identidade sobreviveu?". O estado do stealth hoje
é uma foto; o histórico fica aqui, barato e append-only.

- Arquivo: ``data/stealth_state/rotation_events.jsonl``
- Rola em ``data/stealth_state/rotation_events.old.jsonl`` ao passar de
  ``max_lines`` (não é banco, só auditoria de curto prazo)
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
        identity_retired, direct_retry, refresh..."""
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


audit = RotationAudit()
