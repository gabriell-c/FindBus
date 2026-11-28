"""Camada anti-detecção 100% grátis: ritmo humano + HTTP com fingerprint de navegador.

O browser em si (identidade + saída + perfil) vive em ``src/scrapers/stealth/``;
aqui ficam o pacer de ritmo humano e a chamada direta à BFF do ClickBus:

1. ``human_delay_ms`` — pausa aleatória 3-8s entre ações.
2. ``fetch_clickbus_bff`` — chamada direta à BFF via curl_cffi (TLS do Chrome).
   A BFF valida o fingerprint MFE (st-cb-px); quando retorna 204 a chamada é
   ignorada e o caller usa o browser como fonte confiável.
3. ``SearchPacer`` — mínimo 3-8s entre buscas da mesma fonte + teto por hora,
   pra não parecer robô no padrão de tráfego.
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import date, datetime, timedelta
from typing import Dict, Optional

from src.config import settings


def human_delay_ms() -> int:
    """Pausa aleatória estilo humano (3-8s por padrão) em milissegundos."""
    lo = settings.scraping.human_delay_min_seconds * 1000
    hi = settings.scraping.human_delay_max_seconds * 1000
    return random.randint(int(lo), int(hi))


def simulate_human_activity(page, duration_s: float = 4.0) -> None:
    """Micro-interações inofensivas num load de página: mover o mouse, rolar a
    tela e pausadas. Quebra o padrão 'nada se move' que denuncia bot.

    Nunca deixa exceção propagar — se a página navegou/saiu, só descarta a
    simulação (o caller segue com o fluxo).
    """
    log = logging.getLogger(__name__)
    deadline = time.time() + duration_s
    while time.time() < deadline:
        pause = random.uniform(0.4, 1.2)
        try:
            page.mouse.move(random.randint(150, 1300), random.randint(150, 750), steps=random.randint(4, 12))
            page.mouse.wheel(0, random.randint(120, 500))
        except Exception as e:
            log.debug(f"simulate_human_activity: interrompida ({type(e).__name__})")
            return
        time.sleep(pause)


def warm_up_home(page, home_url: str) -> None:
    """Visita a home antes do deep-link de resultado.

    Um usuário real chega na busca vindo da home/pesquisa — não cai de paraquedas
    direto na URL de resultado (isso é um sinal comportamental clássico de bot).
    """
    log = logging.getLogger(__name__)
    try:
        page.goto(home_url, wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        log.warning(f"warm_up_home: não abriu {home_url} ({e}) — segue pro resultado mesmo assim")
        return
    page.wait_for_timeout(human_delay_ms())
    simulate_human_activity(page)


# ── HTTP com fingerprint de navegador (curl_cffi) ─────────────────────────


def _clickbus_bff_headers(identity_seed: Optional[int] = None) -> Dict[str, str]:
    """Headers MFE que a BFF do ClickBus exige na requisição.

    Com ``identity_seed``, a "cara" (fp-cb, st-cb-px) é determinística por
    identidade — a mesma pessoa apresenta o mesmo fingerprint em todas as
    buscas dela. Sem seed, cai no aleatório (legado/modo direto).
    """
    if identity_seed is not None:
        stable = uuid.uuid5(uuid.NAMESPACE_URL, f"findbus://clickbus/{identity_seed}")
        fp = f"SEARCH-MFE-{stable}"
        px = hashlib.sha256(stable.hex.encode()).hexdigest()
    else:
        fp = f"SEARCH-MFE-{uuid.uuid4()}"
        px = secrets.token_hex(32)
    return {
        "accept": "*/*",
        "content-type": "application/json",
        "origin": "https://www.clickbus.com.br",
        "referer": "https://www.clickbus.com.br/",
        "cb-front-version": "0.17.32",
        "fp-cb": fp,
        "st-cb-px": px,
        "x-transaction-id": f"SEARCH-MFE-{uuid.uuid4()}",
    }


def fetch_clickbus_bff(
    from_slug: str, to_slug: str, travel_date: date,
    proxies: Optional[Dict[str, str]] = None,
    identity_seed: Optional[int] = None,
) -> Optional[dict]:
    """Busca direta na BFF do ClickBus sem abrir browser (tentativa barata).

    A BFF valida o fingerprint MFE do site: hoje costuma responder 204 pra
    st-cb-px forjado, nesse caso retorna None e o caller cai no browser.
    Aceita ``proxies`` (a saída de um par do orquestrador) e ``identity_seed``
    (a "cara" coerente).
    """
    from curl_cffi import requests

    log = logging.getLogger(__name__)
    url = (
        f"https://bff.clickbus.com/web/api/v6/trips"
        f"?from={from_slug}&to={to_slug}"
        f"&departureDate={travel_date.isoformat()}&clientId=2"
    )
    kwargs: Dict = {
        "impersonate": "chrome",
        "headers": _clickbus_bff_headers(identity_seed),
        "timeout": 30,
    }
    if proxies:
        kwargs["proxies"] = proxies
    try:
        resp = requests.get(url, **kwargs)
    except Exception as e:
        log.warning(f"BFF direta: falha de rede: {e}")
        return None
    if resp.status_code != 200 or not resp.content:
        return None
    try:
        data = json.loads(resp.content)
    except json.JSONDecodeError:
        log.warning(f"BFF direta: resposta não-JSON (status {resp.status_code})")
        return None
    if not isinstance(data, dict) or not data.get("trips"):
        return None
    return data


# ── Pacing humano ──────────────────────────────────────────────────────────


class SearchPacer:
    """Modela o ritmo de tráfego de um humano real:

    - intervalo mínimo (3-8s) entre buscas da mesma fonte
    - teto de buscas/hora
    - **café**: a cada N buscas da mesma fonte, uma pausa longa (2-5min)
    - **horas mudas**: entre ``quiet_hours_start`` e ``quiet_hours_end``
      (ex.: 01h–06h) ninguém busca passagem — a busca espera a janela abrir

    (janela configurável para desligar, start == end).
    """

    def __init__(self) -> None:
        self._timestamps: Dict[str, deque] = defaultdict(lambda: deque())
        self._last_break: Dict[str, float] = {}
        self._lock = threading.Lock()

    # ── regras de hora ───────────────────────────────────────────────

    def _in_quiet_hours(self) -> bool:
        h = datetime.now().hour
        cfg = settings.scraping
        start, end = cfg.quiet_hours_start, cfg.quiet_hours_end
        if start == end:
            return False  # desligado
        if start < end:
            return start <= h < end
        return h >= start or h < end  # janela que cruza a meia-noite

    def _quiet_hours_end_in_s(self) -> int:
        """Segundos (relógio) até a janela muda terminar. Só pra log."""
        cfg = settings.scraping
        now = datetime.now()
        end = cfg.quiet_hours_end
        if cfg.quiet_hours_start == cfg.quiet_hours_end:
            return 0
        target = now.replace(hour=end, minute=0, second=0, microsecond=0)
        if target <= now:
            target = target + timedelta(days=1)
        return int((target - now).total_seconds())

    def wait_for_slot(self, source: str) -> None:
        """Bloqueia até ser "legal" buscar da fonte."""
        import logging

        log = logging.getLogger(__name__)
        while True:
            # 1) horas mudas: dorme em blocos até a janela abrir
            if self._in_quiet_hours():
                wait = self._quiet_hours_end_in_s()
                log.warning(
                    f"SearchPacer: '{source}' — agora é hora muda "
                    f"({settings.scraping.quiet_hours_start:02d}h-{settings.scraping.quiet_hours_end:02d}h); "
                    f"aguardando ~{wait // 60}min até a janela de busca abrir"
                )
                time.sleep(min(wait, 120))
                continue

            sleep_s = 0.0
            with self._lock:
                stamps = self._timestamps[source]
                now = time.time()
                while stamps and now - stamps[0] > 3600:
                    stamps.popleft()

                # 2) pausa de café após uma rajada
                cfg = settings.scraping
                if source in self._last_break:
                    since_break = sum(1 for t in stamps if t > self._last_break[source])
                else:
                    since_break = len(stamps)
                if since_break >= cfg.coffee_break_every:
                    sleep_s = random.uniform(cfg.coffee_break_min_minutes, cfg.coffee_break_max_minutes) * 60
                    log.info(f"SearchPacer: '{source}' fez {since_break} buscas na rajada — pausa de {sleep_s / 60:.0f}min")
                    self._last_break[source] = now

                # 3) teto/hora
                elif len(stamps) >= cfg.max_searches_per_hour:
                    sleep_s = 3600 - (now - stamps[0]) + 1
                    log.warning(f"SearchPacer: teto {cfg.max_searches_per_hour} buscas/hora para '{source}'")

                # 4) intervalo mínimo
                elif stamps:
                    min_gap = cfg.human_delay_min_seconds
                    gap = now - stamps[-1]
                    if gap < min_gap:
                        sleep_s = min_gap - gap

                else:
                    stamps.append(now)
                    return

            if sleep_s > 0:
                time.sleep(min(sleep_s, 120))


pacer = SearchPacer()
