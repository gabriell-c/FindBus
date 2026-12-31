"""Solução opcional de captcha (free tier via 2captcha).

O padrão do sistema é **detectar** o challenge e rotacionar (trocar de IP/cara).
Resolver captcha é o último recurso e só acontece se o usuário configurar:

- ``stealth.captcha_solver`` = ``"2captcha"`` no yaml
- chave na variável de ambiente ``CAPTCHA_API_KEY`` (ou outra via
  ``captcha_api_key_env``)

Sem chave, ``try_solve_challenge`` retorna False na hora (zero tráfego,
zero custo) — a rotação de pares continua sendo a defesa principal.

Cobre reCAPTCHA/Turnstile (sitekey extraível da página de challenge).
O "managed challenge" fechado do Cloudflare (sem sitekey) não é resolvido —
nada gratuito é; ali a rotação de IP assume.
"""
from __future__ import annotations

import logging
import os
import re
import time

from curl_cffi import requests as http

from src.config import settings

log = logging.getLogger(__name__)

_POLL_TIMEOUT_S = 120
_POLL_INTERVAL_S = 5

_SITEKEY_RE = re.compile(r'"sitekey"\s*:\s*"([0-9a-zA-Z_-]{10,})"')


def _provider_configured() -> tuple:
    """Retorna (provider, api_key). key vazia = não configurado."""
    cfg = settings.stealth
    provider = (cfg.captcha_solver or "").lower()
    key = os.environ.get(cfg.captcha_api_key_env, "").strip()
    if not provider or provider == "off":
        return "", key
    return provider, key


def _extract_sitekey(html: str) -> str | None:
    m = _SITEKEY_RE.search(html)
    return m.group(1) if m else None


def _two_captcha(task_payload: dict) -> str | None:
    """Envia a task no 2captcha e devolve o resultado (ou None no timeout)."""
    # _provider_configured() devolve (provider, api_key) — a chave que vai no
    # payload é a api_key (o provider é só o nome do solver, "2captcha").
    _, key = _provider_configured()

    submit = {
        "key": key,
        "method": "userrecaptcha",
        "googlekey": task_payload["sitekey"],
        "websiteurl": task_payload["page_url"],
        "domain": task_payload["domain"],
        "type": task_payload.get("type", "turnstile"),
        "action": "get",
        "json": "1",
    }
    res = http.post("https://2captcha.com/in.php", data=submit, impersonate="chrome", timeout=30)
    try:
        parts = res.text.split(":", 1)
        task_id = parts[1].strip()
    except (IndexError, AttributeError):
        log.warning(f"captcha: 2captcha in.php recusou a task ({res.text[:120]})")
        return None
    if task_id.startswith("ERROR"):
        log.warning(f"captcha: 2captcha erro: {task_id}")
        return None

    deadline = time.time() + _POLL_TIMEOUT_S
    while time.time() < deadline:
        time.sleep(_POLL_INTERVAL_S)
        r = http.post("https://2captcha.com/res.php",
                      data={"key": key, "action": "get", "id": task_id, "json": "1"},
                      impersonate="chrome", timeout=30)
        try:
            status = r.json().get("status")
            if status == "1":  # resolvido
                return r.json().get("request")
        except Exception as e:
            log.debug(f"captcha: resposta do poll ilegível ({type(e).__name__}) — tenta de novo")
            continue
    log.warning("captcha: 2captcha não resolveu no tempo limite")
    return None


def try_solve_challenge(page, source: str) -> bool:
    """Tenta resolver o challenge visível na página.

    Retorna True se recuperou (challenge foi embora) e o caller deve re-ler o
    conteúdo. False em qualquer falha — o caller segue o fluxo de rotação.
    """
    provider, key = _provider_configured()
    if not provider:
        return False
    if not key:
        log.warning(f"captcha: provider '{provider}' configurado mas sem chave em "
                    f"{settings.stealth.captcha_api_key_env} — rotacionando em vez de resolver")
        return False

    html = page.content()
    sitekey = _extract_sitekey(html)
    if not sitekey:
        log.info(f"captcha[{source}]: challenge sem sitekey (managed fechado?) — indisponível grátis; rotacionando")
        return False

    if provider != "2captcha":
        log.warning(f"captcha: provider '{provider}' não suportado (só 2captcha por agora)")
        return False

    from urllib.parse import urlparse
    page_url = page.url
    domain = urlparse(page_url).netloc
    result = _two_captcha({"sitekey": sitekey, "page_url": page_url, "domain": domain})
    if not result:
        return False

    # Resultado pode vir como cookie (cf_clearance/report.html) ou token
    page.wait_for_timeout(1000)
    try:
        result_text = result
        if "http" in result and result.startswith("http"):
            rr = http.get(result, impersonate="chrome", timeout=30)
            result_text = rr.text
        m = re.search(r'name=["\']cf_clearance["\']\s*value=["\']([^"\']+)', result_text)
        if m:
            page.context.add_cookies([{"name": "cf_clearance", "value": m.group(1), "domain": domain}])
            page.reload(wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(3000)
            from src.scrapers.stealth.block_detector import detect_challenge
            recovered = not detect_challenge(page.content())
            log.info(f"captcha[{source}]: cookie cf_clearance injetado, recuperado={recovered}")
            return recovered
        log.info(f"captcha[{source}]: resultado sem cookie reconhecido — tentando reload simples")
        page.reload(wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3000)
        from src.scrapers.stealth.block_detector import detect_challenge
        return not detect_challenge(page.content())
    except Exception as e:
        log.warning(f"captcha[{source}]: falha na injeção do resultado ({e})")
        return False
