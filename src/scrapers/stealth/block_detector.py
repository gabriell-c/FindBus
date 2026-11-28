"""BLOCK DETECTOR — faro de bloqueio: converte sinais de cada busca num score de suspeita.

Cada saída (proxy ou "direct") mantém um score EWMA 0..1. Um resultado bom
decai a suspeita; um sinal ruim (403/429, challenge/captcha, 0 trechos em
rota de oferta conhecida, timeout) a sobe. Acima do limiar, a saída vira
"suspeita" e o orquestrador força rotação dela.

Sinais e pesos:
- http_error (4xx/5xx no documento principal): 1.0
- challenge/captcha na página: 1.0
- zero_results (0 trechos em rota que sempre tem oferta): 0.5
- timeout: 0.3
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

from src.config import BASE_DIR, settings

log = logging.getLogger(__name__)

_STATE_FILE = BASE_DIR / "data" / "stealth_state" / "suspicion.json"
_DECAY_FACTOR = 0.5  # sucesso: suspeita cai pela metade
_SMOOTHING = 0.5     # EWMA: peso do sinal novo


def detect_challenge(html: str) -> bool:
    """Heurística: página é um challenge/anti-bot.

    Marca o mais comum (Cloudflare, Turnstile, DataDome, PerimeterX,
    Akamai/Imperva, reCAPTCHA, hCaptcha, GeeTest) + variações em pt-BR.
    """
    markers = (
        "cf-chl", "challenges.cloudflare", "challenge-platform", "challenge-form",
        "turnstile", "cf-turnstile", "managed challenge", "just a moment",
        "datadome", "px-captcha", "px-cdn", "perimeterx", "_px",
        "akamai", "incapsula", "arbor.js", "persistence-link", "dmcau",
        "g-recaptcha", "recaptcha", "hcaptcha", "geetest", "captcha",
        "verificando se voc",  # "verificando se você é um humano" (pt-BR)
        "human verification", "nojavascript", "are you a robot",
    )
    low = html.lower()
    return any(m in low for m in markers)


class BlockDetector:
    def __init__(self, state_file: Path = _STATE_FILE) -> None:
        self.state_file = Path(state_file)
        self.suspicion: Dict[str, float] = self._load()

    def _load(self) -> Dict[str, float]:
        if not self.state_file.exists():
            return {}
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def _save(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.suspicion, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def signal_level(self, *, http_error: bool = False, challenge: bool = False,
                     zero_results: bool = False, timeout: bool = False) -> float:
        """Pior sinal observado na busca (não soma — evita superestimativa)."""
        levels = [
            1.0 if (http_error or challenge) else 0.0,
            0.5 if zero_results else 0.0,
            0.3 if timeout else 0.0,
        ]
        return max(levels)

    def record(self, key: str, level: float) -> Tuple[float, bool]:
        """Atualiza o score da saída. Retorna (score_novo, suspeito?)."""
        prev = self.suspicion.get(key, 0.0)
        if level > 0:
            score = _SMOOTHING * level + (1 - _SMOOTHING) * prev
        else:
            score = prev * _DECAY_FACTOR
        self.suspicion[key] = round(score, 3)
        # joga entradas baixas pra fora do arquivo
        if score < 0.05 and key in self.suspicion:
            del self.suspicion[key]
        self._save()
        suspect = score >= settings.stealth.suspicious_threshold
        if suspect:
            log.warning(f"BlockDetector: saída '{key}' suspeita (score {score:.2f})")
        return score, suspect

    def is_suspect(self, key: str) -> bool:
        return self.suspicion.get(key, 0.0) >= settings.stealth.suspicious_threshold
