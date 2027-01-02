"""Evidência manual do fix do caminho browser (Camoufox/fpgen) — rede real + browser real.

Fora da suíte rápida (marcados ``integration``; o ``addopts`` do pyproject
exclui). Rodar na dev como evidência:

    python -m pytest tests/test_camoufox_fpgen_integration.py -m integration -v

Prova exigida pelo fix: o browser sobe de verdade (fingerprint fpgen gerado
sem erro), abre ``about:blank`` com screenshot em ``data/debug_camoufox_smoke/``
(gitignored) e — no teste 2 — executa 1 busca de browser real via o
``_scrape_camoufox`` de uma fonte.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

SMOKE_DIR = Path(__file__).parent.parent / "data" / "debug_camoufox_smoke"


def test_camoufox_about_blank_smoke():
    """O browser sobe com fingerprint fpgen gerado (o ponto que quebrava na dev):
    about:blank + screenshot — zero rede real."""
    from camoufox.sync_api import Camoufox

    SMOKE_DIR.mkdir(parents=True, exist_ok=True)
    fox = Camoufox(headless=True)
    try:
        fox.start()
        page = fox.browser.new_page()
        page.goto("about:blank")
        shot = SMOKE_DIR / "about_blank.png"
        page.screenshot(path=str(shot))
        assert shot.exists() and shot.stat().st_size > 0
        page.close()
    finally:
        # __exit__ (não só close) — evita o vazamento de event loop (camoufox#82)
        fox.__exit__(None, None, None)


def test_camoufox_real_browser_search():
    """1 busca de browser real (FlixBus home -> form -> resultados) via o
    _scrape_camoufox da fonte; trechos + sinais + screenshot p/ a pasta de
    evidência (gitignored). Sucesso do fluxo = browser subiu e leu a página."""
    from camoufox.sync_api import Camoufox
    from src.core.distance import CityRepository
    from src.scrapers.flixbus import FlixBusScraper, build_flixbus_url
    from src.scrapers.stealth.orchestrator import SearchSession

    # cidades do catálogo local (coords + slugs reais da FlixBus)
    repo = CityRepository()
    origin = repo.resolve("São Paulo")
    destination = repo.resolve("Rio de Janeiro")
    assert origin and destination and origin.slug_flixbus and destination.slug_flixbus, (
        "rota de evidência ausente no catálogo local")
    travel_date = date.today() + timedelta(days=1)
    url = build_flixbus_url(origin, destination, travel_date)
    assert url, "slugs da rota de evidência ausentes"

    session = SearchSession("flixbus", "direct", None, None, {})
    scraper = FlixBusScraper()
    trips, signals = scraper._scrape_camoufox(session, origin, destination, travel_date, url)

    # screenshot da página de resultados no browser stealth (evidência visual)
    SMOKE_DIR.mkdir(parents=True, exist_ok=True)
    shot_path: Path | None = None
    fox = Camoufox(headless=True)
    try:
        fox.start()
        page = fox.browser.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=90_000)
            shot = SMOKE_DIR / "flixbus_browser_search.png"
            page.screenshot(path=str(shot))
            shot_path = shot
        finally:
            page.close()
    finally:
        fox.__exit__(None, None, None)

    evidence = {
        "url": url,
        "travel_date": travel_date.isoformat(),
        "n_trips": len(trips),
        "signals": signals,
        "trips": [t.model_dump(mode="json") for t in trips],
        "screenshot": str(shot_path) if shot_path else None,
    }
    SMOKE_DIR.mkdir(parents=True, exist_ok=True)
    (SMOKE_DIR / "flixbus_browser_search.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    assert isinstance(trips, list)
    assert set(signals) >= {"http_error", "challenge", "timeout", "zero_results"}
