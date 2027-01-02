"""Onda R1 — fumaça de rede real da BFF de operadoras (marcado integration).

Fora da suíte rápida (``addopts`` exclui ``integration``). Rodar como
evidência (2 requests com pausa de 3s — ritmo de cortesia, NUNCA burst):

    python -m pytest tests/test_operadora_integration.py -m integration -v

Prova por plataforma (o hermetico do ``test_operadora_bff.py`` cobre o
contrato; aqui só checa se a porta segue viva):

- jcatlm (Cometa, company 7): o handshake AEM ``authorization.json``
  responde 200 c/ ``authorizationId`` (o passo 1 da cadeia — o passo 2,
  oauth client_credentials, e o getRoutes ficam p/ a busca real);
- clickbus_whitelabel (Guaira/Danúbio Azul, clientId 10810): o
  autocomplete ABERTO ``v3/places`` casa "Guaira" -> ``guaira-sp``
  (sem gate — o gate MFE só vive na BFF v6 de trechos, que o fallback
  Camoufox lê pela página SSR).
"""
from __future__ import annotations

import json
import time

import pytest
from curl_cffi import requests

pytestmark = pytest.mark.integration


def test_jcatlm_authorization_handshake_live():
    """Handshake inerte da plataforma JCA (1 request por skin)."""
    cfg = _operadora_config("cometa")
    url = f"{cfg.site_base}{cfg.skin_path}/jcr:content.authorization.json?clear=1"
    resp = requests.get(url, impersonate="chrome", timeout=30)
    assert resp.status_code == 200, f"handshake jcatlm HTTP {resp.status_code}"
    payload = json.loads(resp.content)
    assert ((payload.get("result") or {}).get("authorizationId")), \
        "authorizationId ausente no handshake jcatlm (drift AEM?)"


def test_guaira_places_autocomplete_live():
    """Autocomplete aberto do white-label (sem gate MFE — o recon passou
    com curl_cffi puro; o slug 'guaira-sp' e a âncora do corredor)."""
    time.sleep(3)  # ritmo de cortesia entre as duas plataformas
    resp = requests.get(
        "https://bff.clickbus.com/web/api/v3/places",
        params={"clientId": 10810, "name": "Guaira", "limit": 9,
                "fields": "id,name,slug,useGroupByCity,city,state,isNotPlace"},
        impersonate="chrome",
        timeout=30,
    )
    assert resp.status_code == 200, f"v3/places HTTP {resp.status_code}"
    items = json.loads(resp.content)
    slugs = [str(item.get("slug")) for item in items if isinstance(item, dict)]
    assert "guaira-sp" in slugs, f"guaira-sp fora do autocomplete (client 10810): {slugs}"


def _operadora_config(slug: str):
    from src.config import settings

    cfg = settings.operadoras.get(slug)
    assert cfg is not None, f"{slug} ausente de settings.operadoras"
    assert cfg.site_base and cfg.skin_path, f"{slug}: config jcatlm incompleta"
    return cfg


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-m", "integration", "-v"]))
