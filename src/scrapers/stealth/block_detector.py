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

T1 (atribuição correta): quando a auditoria tem ``bff_drift`` recente da
MESMA fonte (shape da BFF mudou, parser zerou), o ``zero_results`` daquela
janela é atribuído à fonte — ``recent_bff_drift`` devolve True e o
orquestrador NÃO sobe a suspeita do IP. Sem drift recente, o zero_results
pune a saída como sempre.
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from src.config import BASE_DIR, settings

log = logging.getLogger(__name__)

_STATE_FILE = BASE_DIR / "data" / "stealth_state" / "suspicion.json"
_DECAY_FACTOR = 0.5  # sucesso: suspeita cai pela metade
_SMOOTHING = 0.5     # EWMA: peso do sinal novo

# T1 (atribuição correta): janela em que um ``bff_drift`` recente da MESMA
# fonte absolve o ``zero_results`` de subir a suspeita do IP — o zero
# provavelmente vem de shape mudado na BFF (problema da fonte), não de
# bloqueio da saída. O drift é fato recente: drift velho não absolve zero
# novo. 15min cobre a rajada de buscas que cai no fallback logo após o
# drift; depois disso, zero volta a punir como sempre.
_DRIFT_BLAME_WINDOW_S = 900.0

# Marcadores de challenge com confiança alta, ANCORADOS (aplicados ao HTML em
# minúsculas). Substrings soltas foram retiradas de propósito: "akamai" e
# "_px" aparecem em páginas inocentes servidas por CDN (scripts de estatística
# do Akamai, variáveis de telemetria com sufixo _px) e disparam spike de
# suspeita à toa, queimando identidade e saída válidas.
_CHALLENGE_PATTERNS: tuple[re.Pattern, ...] = tuple(re.compile(p) for p in (
    # Cloudflare: domínio de challenge, Turnstile, cookies/página de challenge
    r"challenges\.cloudflare\.com",
    r"\bcf-chl",
    r"__cf_chl\w*",
    r"\bcf-turnstile\b",
    r"\bturnstile\b",
    r"challenge-platform",
    r"challenge-form",
    r"managed challenge",
    # Interstitial do Cloudflare "Just a moment...": a frase ANCORADA + o
    # contexto da página ("checking your browser"). A substring solta
    # "just a moment" era removida: casava com texto inocente ("segure, é
    # just a moment...") e disparava spike de suspeita à toa.
    r"\bjust a moment\b[\s\S]{0,10000}\bchecking your browser\b",
    # DataDome
    r"\bdatadome",
    r"__dd\w*",
    # PerimeterX
    r"\bpx-cdn\b",
    r"\bpx-captcha\b",
    r"\bperimeterx\b",
    r"__px\w+",
    # Imperva / Akamai: só os artefatos de bot-manager (não a palavra "akamai")
    r"__akam\w*",
    r"\bincapsula\b",
    r"\barbor\.js\b",
    # widgets de captcha
    r"\brecaptcha\b",
    r"\bhcaptcha\b",
    r"\bgeetest\b",
    r"\bcaptcha\b",
    # variações pt-BR / texto de challenge
    r"verificando se voc",
    r"\bhuman verification\b",
    r"\bnojavascript\b",
    r"are you a robot",
))


def detect_challenge(html: str) -> bool:
    """Heurística: página é um challenge/anti-bot.

    Marcadores ancorados de alta confiança (Cloudflare/Turnstile, DataDome,
    PerimeterX, Imperva/Akamai, reCAPTCHA, hCaptcha, GeeTest) + variações em
    pt-BR. Substring solta ("akamai", "_px") não é usada: uma página normal
    servida por CDN Akamai contém a marca em scripts e virava falso
    positivo — o spike de suspeita queimava identidade indevidamente.
    """
    low = html.lower()
    return any(p.search(low) for p in _CHALLENGE_PATTERNS)


def recent_bff_drift(audit, source: str, within_s: float = _DRIFT_BLAME_WINDOW_S) -> bool:
    """T1 (atribuição correta): a fonte sofreu ``bff_drift`` RECENTE?

    Lê a auditoria em JSONL (sem estado próprio): se nos últimos
    ``within_s`` segundos existe evento ``bff_drift`` da MESMA fonte, o
    ``zero_results`` das buscas dessa janela se atribui à fonte (shape
    mudou, parser zerou) — e NÃO sobe a suspeita do IP de saída. Sem
    drift recente, o zero_results pune a saída como sempre (o orquestrador
    consulta isto antes de alimentar o detector; ver
    ``orchestrator.StealthOrchestrator.observe``).
    """
    return audit.has_recent_event("bff_drift", source=source, within_s=within_s)


class BlockDetector:
    def __init__(self, state_file: Path = _STATE_FILE) -> None:
        self.state_file = Path(state_file)
        self.suspicion: dict[str, float] = self._load()

    def _load(self) -> dict[str, float]:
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

    def record(self, key: str, level: float) -> tuple[float, bool]:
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
