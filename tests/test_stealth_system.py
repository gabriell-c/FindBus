"""Testes do sistema anti-detecção: identidades, pool de saídas, block detector e pares.

Sem rede: pool/orquestrador recebem state files temporários; harvest/validate
(dependentes de rede) não são exercitados aqui.
"""
from __future__ import annotations

import time

import pytest

from src.scrapers.stealth.identity import IdentityManager, IdentityBundle
from src.scrapers.stealth.exit_pool import ExitPool, ExitRecord
from src.scrapers.stealth.block_detector import BlockDetector, detect_challenge
from src.scrapers.stealth.orchestrator import StealthOrchestrator, SearchSession
from src.scrapers.stealth.audit import RotationAudit


# ── Identidades ──────────────────────────────────────────────────────

def test_identity_deterministic_by_seed(tmp_path):
    mgr = IdentityManager(root=tmp_path / "ids")
    a = mgr.generate(4242)
    b = mgr.generate(4242)
    assert a.user_agent == b.user_agent
    assert a.webgl_renderer == b.webgl_renderer
    assert a.viewport_width == b.viewport_width


def test_identity_persist_roundtrip(tmp_path):
    mgr = IdentityManager(root=tmp_path / "ids")
    bundle = mgr.generate(777)
    mgr.save(bundle)
    loaded = mgr.load(777)
    assert loaded.seed == 777
    assert loaded.user_agent == bundle.user_agent
    # WebGL coerente: Chrome no Windows não reporta renderer de M1
    if "Chrome" in loaded.user_agent and loaded.platform == "windows":
        assert "Apple M" not in loaded.webgl_renderer


def test_identity_context_kwargs_shape(tmp_path):
    mgr = IdentityManager(root=tmp_path / "ids")
    b = mgr.generate(1)
    kw = b.context_kwargs()
    assert kw["user_agent"].startswith("Mozilla/5.0")
    assert kw["viewport"]["width"] > 800
    assert kw["timezone_id"] == "America/Sao_Paulo"
    assert "pt-BR" in kw["extra_http_headers"]["Accept-Language"]


def test_identity_sec_ch_ua_consistent_with_ua(tmp_path):
    """O header sec-ch-ua deve casar com a versão do UA (detecção clássica é
    comparar os dois). Firefox não envia sec-ch-ua."""
    import re
    mgr = IdentityManager(root=tmp_path / "ids")
    for seed in range(20):
        b = mgr.generate(seed)
        if b.sec_ch_ua is None:
            assert b.browser == "firefox", "só Firefox deve omitir sec-ch-ua"
            continue
        m_ua = re.search(r"(?:Chrome|Edg)/(\d+)", b.user_agent)
        m_sec = re.search(r'v="(\d+)"', b.sec_ch_ua)
        assert m_ua and m_sec, (b.browser, b.user_agent, b.sec_ch_ua)
        assert m_ua.group(1) == m_sec.group(1), "versão do UA != sec-ch-ua"
        # plataforma também tem que casar
        if "Macintosh" in b.user_agent:
            assert "macOS" in b.sec_ch_ua_platform
        elif "Windows NT" in b.user_agent:
            assert "Windows" in b.sec_ch_ua_platform


def test_identity_bff_headers_deterministic_per_seed():
    from src.scrapers.utils.stealth import _clickbus_bff_headers
    a = _clickbus_bff_headers(4242)
    b = _clickbus_bff_headers(4242)
    c = _clickbus_bff_headers(4243)
    assert a["fp-cb"] == b["fp-cb"] and a["st-cb-px"] == b["st-cb-px"]
    assert a["fp-cb"] != c["fp-cb"]
    assert a["x-transaction-id"] != b["x-transaction-id"]  # transação sempre nova


def test_pool_gc_removes_dead_stale(tmp_path):
    import time
    pool = _pool(tmp_path)
    old = ExitRecord(key="old-dead", proxy="http://old", successes=0, failures=10,
                     last_used=time.time() - 200 * 3600, last_validated=time.time() - 200 * 3600)
    fresh = ExitRecord(key="fresh", proxy="http://fresh", successes=5, failures=0, last_used=time.time())
    pool.state.exits = {"old-dead": old, "fresh": fresh}
    removed = pool.gc(max_age_hours=48)
    assert removed == 1
    assert "old-dead" not in pool.state.exits
    assert "fresh" in pool.state.exits


# ── Pool de saídas ───────────────────────────────────────────────────

def _pool(tmp_path) -> ExitPool:
    pool = ExitPool(state_file=tmp_path / "pool.json")
    return pool


def test_pool_score_and_pick(tmp_path):
    pool = _pool(tmp_path)
    pool.state.exits = {
        "good": ExitRecord(key="good", proxy="http://g", successes=9, failures=1, last_used=0.0),
        "bad": ExitRecord(key="bad", proxy="http://b", successes=0, failures=10, last_used=0.0),
    }
    pick = pool.pick()
    assert pick is not None
    assert pick.key == "good"  # bad tem score 0 < 0.5


def test_pool_pick_respects_cooldown(tmp_path):
    pool = _pool(tmp_path)
    rec = ExitRecord(key="x", proxy="http://x", successes=5, failures=0, last_used=0.0,
                     cooldown_until=time.time() + 9999)
    pool.state.exits = {"x": rec}
    assert pool.pick() is None


def test_pool_record_failure_blacklists_after_two(tmp_path):
    pool = _pool(tmp_path)
    rec = ExitRecord(key="x", proxy="http://x", successes=1, failures=0)
    pool.state.exits = {"x": rec}
    pool.record_failure("x", cooldown=True)
    assert rec.suspicion_strikes == 1
    assert rec.cooldown_until > time.time()
    pool.record_failure("x", cooldown=True)
    assert rec.suspicion_strikes == 2
    assert rec.blacklist_until > time.time()


def test_pool_state_roundtrip(tmp_path):
    path = tmp_path / "pool.json"
    pool = ExitPool(state_file=path)
    pool.state.exits = {"a": ExitRecord(key="a", proxy="http://a", successes=3, failures=1)}
    pool._save()
    reloaded = ExitPool(state_file=path)
    assert reloaded.state.exits["a"].successes == 3
    assert reloaded.state.exits["a"].proxy == "http://a"


# ── Fast path do ensure_pool (pool forte não colhe) ─────────────────

def _strong_pool(tmp_path, n: int = 5) -> ExitPool:
    pool = _pool(tmp_path)
    now = time.time()
    for i in range(n):
        key = f"http://h:{i}"
        pool.state.exits[key] = ExitRecord(key=key, proxy=key, successes=5, failures=0,
                                           last_used=now, last_validated=now)
    return pool


def test_ensure_pool_strong_skips_harvest(tmp_path):
    """Pool com >= min_valid saídas: só revalida 3 rapidamente (quick=True) e
    NÃO roda harvest — a 1ª busca do dia só paga a colheita com pool fraco/vazio."""
    pool = _strong_pool(tmp_path)
    pool.state.last_refresh = 0.0  # prazo vencido

    harvest_calls = {"n": 0}

    def _boom():
        harvest_calls["n"] += 1
        raise AssertionError("harvest não deveria rodar com pool forte")

    validates = []

    def _fake_validate(cands, limit, quick=False):
        validates.append((list(cands), limit, quick))
        return 0

    pool.harvest = _boom  # type: ignore[method-assign]
    pool.validate = _fake_validate  # type: ignore[method-assign]
    n = pool.ensure_pool()
    assert n == 5
    assert harvest_calls["n"] == 0
    # revalidação rápida de no máx. 3 saídas existentes
    assert len(validates) == 1
    cands, limit, quick = validates[0]
    assert limit <= 3 and quick is True
    assert all(k in pool.state.exits for k in cands)
    assert pool.state.last_refresh > 0


def test_ensure_pool_weak_pool_harvests(tmp_path):
    pool = _pool(tmp_path)
    pool.state.last_refresh = 0.0
    harvested = {"n": 0}

    def _fake_harvest():
        harvested["n"] += 1
        return []

    pool.harvest = _fake_harvest  # type: ignore[method-assign]
    pool.validate = lambda cands, limit, quick=False: 0  # type: ignore[method-assign]
    assert pool.ensure_pool() == 0
    assert harvested["n"] == 1, "pool fraco deve pagar a colheita"


def test_ensure_pool_fresh_within_window_skips_all(tmp_path):
    pool = _strong_pool(tmp_path)
    pool.state.last_refresh = time.time()  # dentro da janela de refresh
    called = {"harvest": 0, "validate": 0}
    pool.harvest = lambda: called.__setitem__("harvest", 1) or []  # type: ignore[method-assign]
    pool.validate = lambda *a, **k: called.__setitem__("validate", 1) or 0  # type: ignore[method-assign]
    assert pool.ensure_pool() == 5
    assert called == {"harvest": 0, "validate": 0}


# ── Prewarm (sem rede, orquestrador fake) ───────────────────────────

class _FakeOrch:
    """Orquestrador hermetico para os testes de prewarm."""

    def __init__(self, available: int = 4, result: int = 7,
                 delay_s: float = 0.0, raise_error: bool = False) -> None:
        self._available = available
        self._result = result
        self._delay_s = delay_s
        self._raise_error = raise_error
        self.forces: list = []

    class _Pool:
        pass

    @property
    def pool(self):
        p = self._Pool()
        p.available_count = lambda: self._available
        return p

    def refresh_pool(self, force: bool = False) -> int:
        self.forces.append(force)
        if self._delay_s:
            time.sleep(self._delay_s)
        if self._raise_error:
            raise RuntimeError("rede caída")
        return self._result


def _fake_orch(monkeypatch, **kw) -> _FakeOrch:
    import sys
    orch_mod = sys.modules["src.scrapers.stealth.orchestrator"]
    fake = _FakeOrch(**kw)
    monkeypatch.setattr(orch_mod, "orchestrator", fake)
    return fake


def test_prewarm_pool_returns_refresh_count(monkeypatch):
    from src.scrapers.stealth.prewarm import prewarm_pool
    fake = _fake_orch(monkeypatch)
    assert prewarm_pool(force=True) == 7
    assert prewarm_pool() == 7
    assert fake.forces == [True, False]


def test_prewarm_pool_error_never_raises(monkeypatch):
    from src.scrapers.stealth.prewarm import prewarm_pool
    _fake_orch(monkeypatch, raise_error=True)
    assert prewarm_pool() == 0  # falha logada, retorno 0, exceção não vaza


def test_prewarm_pool_friendly_timeout(monkeypatch):
    """Timeout amigável: refresh demorado não prende o chamador; devolve as
    saídas já disponíveis enquanto o trabalho termina em segundo plano."""
    from src.scrapers.stealth.prewarm import prewarm_pool
    _fake_orch(monkeypatch, available=4, result=9, delay_s=2.0)
    t0 = time.time()
    n = prewarm_pool(timeout_s=0.2)
    assert time.time() - t0 < 1.5, "timeout amigável não deve bloquear além do combinado"
    assert n == 4, "devolve o pool atual, não o resultado ainda não pronto"


# ── Block detector ───────────────────────────────────────────────────

def test_detect_challenge_markers():
    # Interstitial do Cloudflare: a frase "just a moment" SÓ conta com o
    # contexto da página ("checking your browser") — não mais solta (SCR-P7).
    cf_interstitial = (
        "<html><head><title>Just a moment...</title></head>"
        "<body><h1>Checking your browser before accessing clickbus.com.br</h1></body></html>"
    )
    assert detect_challenge(cf_interstitial)
    assert detect_challenge("cf-chl-bypass present")
    assert not detect_challenge("<html>normal results</html>")


def test_detect_challenge_just_a_moment_requires_cloudflare_context():
    """SCR-P7: 'just a moment' solto era o falso positivo (texto inocente
    disparava spike de suspeita e queimava identidade/saída válidas). Agora o
    marcador exige o contexto da interstitial do Cloudflare."""
    # Texto inocente com a frase solta: NÃO é challenge
    innocent = (
        "<html><body>"
        "<p>segure, a busca vai levar just a moment, prometo</p>"
        "<div>Resultados de passagens: 12 trechos encontrados</div>"
        "</body></html>"
    )
    assert not detect_challenge(innocent)
    # Só a frase, sem o contexto da interstitial: continua NÃO detectando
    assert not detect_challenge("<html><title>just a moment...</title></html>")
    # A interstitial mínima (frase + 'checking your browser'): detecta
    minimal_cf = (
        "<html><head><title>just a moment...</title></head>"
        "<body><h1>checking your browser before accessing example.com</h1></body></html>"
    )
    assert detect_challenge(minimal_cf)


def test_detect_challenge_high_confidence_markers_hit():
    """P12: os marcadores ancorados de alta confiança continuam disparando."""
    assert detect_challenge('<html>redirect to https://challenges.cloudflare.com/cdn-cgi/challenge-platform</html>')
    assert detect_challenge('<div class="cf-turnstile"></div>')
    assert detect_challenge('<script src="https://www.google.com/recaptcha/api.js"></script>')
    assert detect_challenge('<script src="https://js.hcaptcha.com/1/api.js"></script>')
    assert detect_challenge('Set-Cookie: __ddg=eyJ; Path=/')
    assert detect_challenge('<script>__pxvid=1</script>')
    assert detect_challenge('<html>Verificando se voc\u00ea \u00e9 um humano</html>')
    assert detect_challenge("<html>nojavascript</html>")


def test_detect_challenge_innocent_cdn_pages_not_flagged():
    """P12: p\u00e1gina normal servida por CDN Akamai ('akamai' em scripts,
    vari\u00e1vel com sufixo _px) N\u00c3O pode disparar \u2014 substring solta
    era o falso positivo que inflava o EWMA e queimava identidade \u00e0 toa."""
    html = """
    <html><body>
      <script src="https://scripts.akamaihd.net/hosted-scripts/akamai-analytics.js"></script>
      <script>var _px = 0; var edge = 'akamai-edge-server';</script>
      <div>Resultados de passagens: 12 trechos encontrados</div>
    </body></html>
    """
    assert not detect_challenge(html)


def test_block_detector_ewma(tmp_path):
    det = BlockDetector(state_file=tmp_path / "susp.json")
    s1, sus1 = det.record("ip", 1.0)   # 0.5*1.0 + 0.5*0 = 0.5
    assert s1 == pytest.approx(0.5) and not sus1
    s2, sus2 = det.record("ip", 1.0)   # 0.5*1.0 + 0.5*0.5 = 0.75
    assert s2 == pytest.approx(0.75) and sus2
    det.record("ip", 0.0)              # decaimento: 0.75 * 0.5
    assert det.suspicion["ip"] == pytest.approx(0.375)


def test_block_detector_success_decays(tmp_path):
    det = BlockDetector(state_file=tmp_path / "susp.json")
    det.record("ip", 1.0)
    det.record("ip", 1.0)
    before = det.suspicion["ip"]
    det.record("ip", 0.0)
    assert det.suspicion["ip"] < before


# ── Pacing diário + comportamento humano + captcha ─────────────────

class _FakeClock:
    def __init__(self, hour: int):
        import datetime as dt
        self._now = dt.datetime(2026, 11, 28, hour, 0, 0)

    def now(self):
        return self._now


def test_pacer_quiet_hours(monkeypatch):
    import src.scrapers.utils.stealth as su
    pacer = su.SearchPacer()
    # 3h da manhã (entre 1 e 6) -> dentro da janela muda
    monkeypatch.setattr(su, "datetime", _FakeClock(3))
    assert pacer._in_quiet_hours()
    # 10h da manhã -> fora
    monkeypatch.setattr(su, "datetime", _FakeClock(10))
    assert not pacer._in_quiet_hours()
    # desligado (start == end) -> nunca muda
    from src.config import settings
    monkeypatch.setattr(settings.scraping, "quiet_hours_start", 5)
    monkeypatch.setattr(settings.scraping, "quiet_hours_end", 5)
    monkeypatch.setattr(su, "datetime", _FakeClock(3))
    assert not pacer._in_quiet_hours()


def test_pacer_second_search_terminates(monkeypatch):
    """Regressão P02: a 2ª e 3ª busca da MESMA fonte terminam.

    Antes da correção, o caminho de "slot livre" com timestamps já preenchidos
    (gap mínimo cumprido) deixava sleep_s == 0.0 sem append nem return — o
    'while True' girava em CPU 100% até os timestamps saírem da janela de 1h.
    Relógio e sleep são fake; o teto de leituras de time.time() faz o teste
    FALHAR em vez de travar se o busy loop voltar.
    """
    import src.scrapers.utils.stealth as su
    from src.config import settings

    # horas mudas desligadas: o teste não depende do relógio real
    monkeypatch.setattr(settings.scraping, "quiet_hours_start", 5)
    monkeypatch.setattr(settings.scraping, "quiet_hours_end", 5)
    # Hermeticidade (CI diário roda c/ FINDBUS_PACING_DISABLED=1, que liga a
    # flag no load_from_yaml): este teste PRECISA do pacer ligado (asserção
    # de sleep) — desliga a flag de forma local e reversível.
    monkeypatch.delenv("FINDBUS_PACING_DISABLED", raising=False)
    monkeypatch.setattr(settings.scraping, "pacing_disabled", False)

    pacer = su.SearchPacer()
    fake = {"now": 1_000_000.0, "sleeps": 0, "time_calls": 0}

    def fake_time() -> float:
        fake["time_calls"] += 1
        if fake["time_calls"] > 100:
            raise AssertionError("SearchPacer: busy loop suspeito (>100 leituras do relógio)")
        return fake["now"]

    def fake_sleep(seconds: float) -> None:
        fake["sleeps"] += 1
        fake["now"] += seconds

    monkeypatch.setattr(su.time, "time", fake_time)
    monkeypatch.setattr(su.time, "sleep", fake_sleep)

    # 1ª busca: slot livre de primeira, sem esperar
    pacer.wait_for_slot("clickbus")
    assert len(pacer._timestamps["clickbus"]) == 1
    assert fake["sleeps"] == 0

    # 2ª busca em sequência: o gap mínimo não está cumprido — dorme o que falta
    # e TERMINA (é neste caminho livre seguinte que o busy loop morava)
    pacer.wait_for_slot("clickbus")
    assert len(pacer._timestamps["clickbus"]) == 2
    assert fake["sleeps"] >= 1

    # 3ª busca com o gap já cumprido: slot livre, zero sleep novo
    fake["now"] += 10.0
    sleeps_before = fake["sleeps"]
    pacer.wait_for_slot("clickbus")
    assert fake["sleeps"] == sleeps_before
    assert len(pacer._timestamps["clickbus"]) == 3


def test_pacer_disabled_bypasses_quiet_hours(monkeypatch):
    """pacing_disabled=true: mesmo dentro das horas mudas, registra a busca e
    solta na hora — nenhum time.sleep é chamado."""
    import src.scrapers.utils.stealth as su
    from src.config import settings

    monkeypatch.setattr(settings.scraping, "pacing_disabled", True)
    monkeypatch.setattr(settings.scraping, "quiet_hours_start", 1)
    monkeypatch.setattr(settings.scraping, "quiet_hours_end", 6)
    monkeypatch.setattr(su, "datetime", _FakeClock(3))

    sleeps: list[float] = []
    monkeypatch.setattr(su.time, "sleep", lambda seconds: sleeps.append(seconds))

    pacer = su.SearchPacer()
    pacer.wait_for_slot("clickbus")

    assert sleeps == []
    assert len(pacer._timestamps["clickbus"]) == 1


def test_pacer_enabled_releases_slot_in_quiet_hours(monkeypatch):
    """pacing_disabled=false (default): dentro das horas mudas o pacer NÃO
    bloqueia até a janela abrir — a 1ª busca (sem histórico da fonte) solta
    o slot na hora (zero time.sleep de bloqueio) e a busca segue; o cache
    ainda serve a rota (PF-3). Antes deste teste, a semântica era bloquear
    em blocos de 120s até a janela abrir. (SCR-P2: nas buscas seguintes as
    proteções de ritmo continuam valendo — ver os testes abaixo.)"""
    import src.scrapers.utils.stealth as su
    from src.config import settings

    monkeypatch.setattr(settings.scraping, "pacing_disabled", False)
    monkeypatch.setattr(settings.scraping, "quiet_hours_start", 1)
    monkeypatch.setattr(settings.scraping, "quiet_hours_end", 6)
    monkeypatch.setattr(su, "datetime", _FakeClock(3))

    sleeps: list[float] = []
    monkeypatch.setattr(su.time, "sleep", lambda seconds: sleeps.append(seconds))

    pacer = su.SearchPacer()
    pacer.wait_for_slot("clickbus")

    assert sleeps == []  # nenhum time.sleep de bloqueio (1ª busca)
    assert len(pacer._timestamps["clickbus"]) == 1  # slot registrado


def test_pacer_quiet_hours_logs_warning_and_releases(monkeypatch, caplog):
    """Janela muda: o warning (uma vez por espera) deixa claro que a busca
    está fora do ritmo humano e o slot é liberado SEM dormir até a janela
    abrir (o fix anti-timeout é mantido)."""
    import logging
    import src.scrapers.utils.stealth as su
    from src.config import settings

    monkeypatch.setattr(settings.scraping, "pacing_disabled", False)
    monkeypatch.setattr(settings.scraping, "quiet_hours_start", 1)
    monkeypatch.setattr(settings.scraping, "quiet_hours_end", 6)
    monkeypatch.setattr(su, "datetime", _FakeClock(3))

    sleeps: list[float] = []
    monkeypatch.setattr(su.time, "sleep", lambda seconds: sleeps.append(seconds))

    pacer = su.SearchPacer()
    with caplog.at_level(logging.WARNING, logger="src.scrapers.utils.stealth"):
        pacer.wait_for_slot("buser")

    assert sleeps == []  # 1ª busca: retorna sem time.sleep de bloqueio
    assert len(pacer._timestamps["buser"]) == 1
    assert any(
        "hora muda" in record.message
        for record in caplog.records
        if record.name == "src.scrapers.utils.stealth"
    )


def _fake_pacer_clock(monkeypatch):
    """Relógio fake (time.time/sleep) p/ o pacer — cada sleep avança o
    relógio; devolve o dicionário ``fake`` para as asserções."""
    import src.scrapers.utils.stealth as su

    fake = {"now": 1_000_000.0, "sleeps": []}

    def fake_time() -> float:
        return fake["now"]

    def fake_sleep(seconds: float) -> None:
        fake["sleeps"].append(seconds)
        fake["now"] += seconds

    monkeypatch.setattr(su.time, "time", fake_time)
    monkeypatch.setattr(su.time, "sleep", fake_sleep)
    return fake


def test_pacer_quiet_hours_min_gap_still_applies(monkeypatch):
    """SCR-P2: nas horas mudas o gap mínimo entre buscas continua valendo —
    o fix anti-timeout (não dormir até a janela abrir) NÃO removeu a
    proteção de ritmo."""
    import src.scrapers.utils.stealth as su
    from src.config import settings

    monkeypatch.setattr(settings.scraping, "pacing_disabled", False)
    monkeypatch.setattr(settings.scraping, "quiet_hours_start", 1)
    monkeypatch.setattr(settings.scraping, "quiet_hours_end", 6)
    monkeypatch.setattr(su, "datetime", _FakeClock(3))

    pacer = su.SearchPacer()
    fake = _fake_pacer_clock(monkeypatch)

    pacer.wait_for_slot("clickbus")
    assert fake["sleeps"] == []  # 1ª busca: slot livre de primeira
    assert len(pacer._timestamps["clickbus"]) == 1

    pacer.wait_for_slot("clickbus")
    assert len(pacer._timestamps["clickbus"]) == 2
    assert len(fake["sleeps"]) == 1
    # a espera é o gap mínimo (3s), não até a janela abrir (~3h)
    assert fake["sleeps"][0] == pytest.approx(settings.scraping.human_delay_min_seconds)


def test_pacer_quiet_hours_hour_cap_still_applies(monkeypatch):
    """SCR-P2: nas horas mudas o teto de buscas/hora continua valendo — a
    espera sai em blocos tetados em 120s (anti-timeout), nunca dormindo
    até a janela muda abrir."""
    import src.scrapers.utils.stealth as su
    from src.config import settings

    monkeypatch.setattr(settings.scraping, "pacing_disabled", False)
    monkeypatch.setattr(settings.scraping, "quiet_hours_start", 1)
    monkeypatch.setattr(settings.scraping, "quiet_hours_end", 6)
    monkeypatch.setattr(settings.scraping, "max_searches_per_hour", 2)
    monkeypatch.setattr(su, "datetime", _FakeClock(3))

    pacer = su.SearchPacer()
    fake = _fake_pacer_clock(monkeypatch)

    pacer.wait_for_slot("clickbus")
    pacer.wait_for_slot("clickbus")  # 2ª busca: dorme o gap mínimo
    cap_start = len(fake["sleeps"])

    pacer.wait_for_slot("clickbus")  # 3ª: teto atingido -> espera a hora abrir

    # o timestamp mais antigo saiu da janela de 1h antes do slot abrir
    assert len(pacer._timestamps["clickbus"]) == 2
    cap_sleeps = fake["sleeps"][cap_start:]
    assert len(cap_sleeps) >= 29  # ~3600s / blocos de 120s
    assert cap_sleeps[0] == 120.0  # primeiro bloco tetado em 120s
    assert all(s <= 120 for s in cap_sleeps)
    # a espera durou a hora do teto, e NÃO até a janela muda abrir (~3h)
    assert fake["now"] <= 1_000_003 + 3600 + 120


def test_pacer_quiet_hours_coffee_break_still_applies(monkeypatch):
    """SCR-P2: a pausa de café continua valendo nas horas mudas (após N
    buscas na rajada a espera sai tetada em 120s)."""
    import src.scrapers.utils.stealth as su
    from src.config import settings

    monkeypatch.setattr(settings.scraping, "pacing_disabled", False)
    monkeypatch.setattr(settings.scraping, "quiet_hours_start", 1)
    monkeypatch.setattr(settings.scraping, "quiet_hours_end", 6)
    monkeypatch.setattr(settings.scraping, "coffee_break_every", 2)
    monkeypatch.setattr(su, "datetime", _FakeClock(3))
    # pausa determinística no mínimo (2min -> 120s, já tetado em 120s)
    monkeypatch.setattr(su.random, "uniform", lambda a, b: 2.0)

    pacer = su.SearchPacer()
    fake = _fake_pacer_clock(monkeypatch)

    pacer.wait_for_slot("clickbus")
    pacer.wait_for_slot("clickbus")  # 2ª: gap mínimo -> dispara a pausa
    coffee_start = len(fake["sleeps"])

    pacer.wait_for_slot("clickbus")  # 3ª: pausa de café

    assert len(pacer._timestamps["clickbus"]) == 3
    coffee_sleeps = fake["sleeps"][coffee_start:]
    assert len(coffee_sleeps) == 1
    assert coffee_sleeps[0] == 120.0  # min(coffee 120s, teto 120s)


def test_load_from_yaml_env_override_pacing(monkeypatch):
    """Sem a env: pacing_disabled fica false (produção inalterada). Com
    FINDBUS_PACING_DISABLED=1: o load_from_yaml sobe a flag para true."""
    from src.config import Settings

    monkeypatch.delenv("FINDBUS_PACING_DISABLED", raising=False)
    assert Settings.load_from_yaml().scraping.pacing_disabled is False

    monkeypatch.setenv("FINDBUS_PACING_DISABLED", "1")
    assert Settings.load_from_yaml().scraping.pacing_disabled is True


def test_simulate_human_activity_uses_mouse(monkeypatch):
    import src.scrapers.utils.stealth as su
    calls = {"move": 0, "wheel": 0}

    class _Mouse:
        def move(self, x, y, steps=None):
            calls["move"] += 1

        def wheel(self, dx, dy):
            calls["wheel"] += 1

    class _Page:
        mouse = _Mouse()

    # dura quase nada mas exercita o loop sem travar o teste
    su.simulate_human_activity(_Page(), duration_s=0.05)
    assert calls["move"] >= 1
    assert calls["wheel"] >= 1


def test_warm_up_home_visits_home_first(monkeypatch):
    import src.scrapers.utils.stealth as su

    seen = []
    monkeypatch.setattr(su, "simulate_human_activity", lambda page, duration_s=4.0: None)

    class _Page:
        def goto(self, url, **kw):
            seen.append(url)

        def wait_for_timeout(self, ms):
            pass

    su.warm_up_home(_Page(), "https://www.clickbus.com.br/onibus")
    assert seen == ["https://www.clickbus.com.br/onibus"]


def test_captcha_no_provider_noop():
    """Sem provider/chave, try_solve_challenge não faz nada (zero tráfego) e devolve False."""
    from src.scrapers.stealth.captcha import try_solve_challenge
    assert try_solve_challenge(object(), "clickbus") is False


def test_captcha_no_sitekey_unsolvable(monkeypatch):
    """Challenge sem sitekey (managed fechado) é tratado como indissolvível grátis."""
    from src.scrapers.stealth import captcha as cap

    class _Page:
        url = "https://example.com/challenge"

        def content(self):
            return "<html>just a moment, no sitekey here</html>"

    monkeypatch.setenv(cap.settings.stealth.captcha_api_key_env, "fake-key")
    monkeypatch.setattr(cap.settings.stealth, "captcha_solver", "2captcha")
    assert cap.try_solve_challenge(_Page(), "clickbus") is False


def test_captcha_two_captcha_sends_api_key_not_provider(monkeypatch):
    """SCR-P1: a destrincação de _provider_configured() estava invertida —
    o payload do 2captcha levava o NOME do provider ("2captcha") no campo
    'key' e a API key de verdade ia para o descarte. O submit (e o poll)
    devem usar a API key."""
    from src.scrapers.stealth import captcha as cap

    monkeypatch.setenv(cap.settings.stealth.captcha_api_key_env, "sk-real-123")
    monkeypatch.setattr(cap.settings.stealth, "captcha_solver", "2captcha")

    submitted: dict[str, dict] = {}

    class _Resp:
        text = "ok:TASKID123"

        def json(self):
            return {"status": "1", "request": "cf_clearance=xxx"}

    def fake_post(url: str, data: dict | None = None, **kwargs) -> _Resp:
        submitted[url] = data or {}
        return _Resp()

    monkeypatch.setattr(cap.http, "post", fake_post)
    monkeypatch.setattr(cap.time, "sleep", lambda _s: None)  # não esperar o poll real

    result = cap._two_captcha(
        {"sitekey": "SITEKEY", "page_url": "https://www.clickbus.com.br/onibus", "domain": "www.clickbus.com.br"}
    )

    assert result == "cf_clearance=xxx"
    assert submitted, "o submit nunca chegou ao 2captcha"
    # a chave certa é a API key — nunca o nome do provider
    assert submitted["https://2captcha.com/in.php"]["key"] == "sk-real-123"
    assert submitted["https://2captcha.com/in.php"]["key"] != "2captcha"
    # o poll também usa a mesma chave
    assert submitted["https://2captcha.com/res.php"]["key"] == "sk-real-123"


# ── Orquestrador (sem rede) ──────────────────────────────────────────

class _NoopPacer:
    def wait_for_slot(self, source):
        return None


@pytest.fixture
def orch(tmp_path, monkeypatch):
    """Orquestrador hermetico: state files, pacer e pool sem rede."""
    import sys
    from src.scrapers.stealth.identity import IdentityManager

    orch_mod = sys.modules["src.scrapers.stealth.orchestrator"]
    o = StealthOrchestrator()
    o.pool = ExitPool(state_file=tmp_path / "pool.json")
    o.detector = BlockDetector(state_file=tmp_path / "susp.json")
    o.identities = IdentityManager(root=tmp_path / "ids")
    monkeypatch.setattr(orch_mod, "_PAIRS_FILE", tmp_path / "pairs.json")
    monkeypatch.setattr(orch_mod, "pacer", _NoopPacer())
    # T31: auditoria hermetica — o orquestrador importa o singleton `audit`
    # (path real data/stealth_state/rotation_events.jsonl); sem o redirect,
    # cada begin_search/observe dos testes escorre para o arquivo real
    monkeypatch.setattr(orch_mod, "audit", RotationAudit(path=tmp_path / "audit_events.jsonl"))
    monkeypatch.setattr(o.pool, "ensure_pool", lambda *a, **k: 0)
    return o


def test_orchestrator_direct_fallback(orch):
    """Pool vazio + fallback direto -> par (direct, nova identidade)."""
    orch._pairs = {}
    orch.pool.pick = lambda: None  # type: ignore[method-assign]
    session = orch.begin_search("clickbus")
    assert session.exit_key == "direct"
    assert session.proxy_url is None
    assert session.identity is not None
    assert session.identity.seed != 0


def test_orchestrator_pair_reuse_and_escalation(orch):
    """Mesma saída reutiliza a identidade até estourar o teto do par (jitter)."""
    orch._pairs = {}
    rec = ExitRecord(key="1.2.3.4", proxy="http://1.2.3.4", successes=5, failures=0, last_used=0.0)
    orch.pool.state.exits = {"1.2.3.4": rec}
    orch.pool.pick = lambda: rec  # type: ignore[method-assign]

    s1 = orch.begin_search("buser")
    seed = s1.identity.seed
    assert orch._pairs["1.2.3.4"]["seed"] == seed
    # teto por par agora é aleatório (jitter), não um número fixo
    assert "cap" in orch._pairs["1.2.3.4"]
    assert orch._pairs["1.2.3.4"]["cap"] >= 2

    # esgota o par
    orch._pairs["1.2.3.4"]["uses"] = orch._pairs["1.2.3.4"]["cap"]
    s2 = orch.begin_search("buser")
    assert s2.identity.seed != seed
    assert orch._pairs["1.2.3.4"]["seed"] == s2.identity.seed


def test_orchestrator_identity_retired_after_challenges(orch):
    """Mesma 'cara' que leva challenge em N saídas diferentes é queimada (apagada)."""
    from src.scrapers.stealth.identity import IdentityBundle
    from src.config import settings

    seed = 555
    orch._pairs = {}
    orch.identities.save(IdentityBundle(
        seed=seed, user_agent="Mozilla/5.0 x Chrome/131.0.0.0 Safari/537.36",
        browser="chrome", platform="windows", viewport_width=1920, viewport_height=1080,
        locale="pt-BR", languages=["pt-BR"], timezone="America/Sao_Paulo",
        webgl_vendor="v", webgl_renderer="r", sec_ch_ua='"Google Chrome";v="131"',
        sec_ch_ua_platform='"Windows"', created_at=0.0,
    ))
    ident = orch.identities.load(seed)

    threshold = settings.stealth.identity_retire_challenges
    for i in range(threshold - 1):
        exit_key = f"http://a:{i}"
        orch._pairs[exit_key] = {"seed": seed, "uses": 0, "cap": 5, "updated": 0.0}
        sess = SearchSession("clickbus", exit_key, None, ident, orch._pairs)
        orch.observe(sess, http_error=False, challenge=True, zero_results=False, timeout=False)
        # ainda abaixo do limiar: a identidade continua viva
        assert any(p.get("seed") == seed for p in orch._pairs.values()), "não deve queimar cedo"

    # a última saída leva a identidade ao limiar -> queimada
    last_key = f"http://a:{threshold - 1}"
    orch._pairs[last_key] = {"seed": seed, "uses": 0, "cap": 5, "updated": 0.0}
    sess = SearchSession("clickbus", last_key, None, ident, orch._pairs)
    orch.observe(sess, http_error=False, challenge=True, zero_results=False, timeout=False)

    # identidade queimada: nenhum par mais a referencia, flag limpa, bundle apagado
    assert not any(p.get("seed") == seed for p in orch._pairs.values()), "par da queimada deve sair"
    assert orch._flags.get(str(seed)) in (None, set()), "flag da identidade queimada deve ser limpa"
    assert not (orch.identities.root / f"id-{seed}.json").exists(), "bundle da queimada deve ser apagado"


def test_orchestrator_observe_success_and_failure(orch):
    orch._pairs = {"direct": {"seed": 1, "uses": 0, "updated": time.time()}}
    orch.identities.save(IdentityBundle(
        seed=1, user_agent="x", browser="chrome", platform="windows",
        viewport_width=1920, viewport_height=1080, locale="pt-BR",
        languages=["pt-BR"], timezone="America/Sao_Paulo",
        webgl_vendor="v", webgl_renderer="r", created_at=0.0,
    ))

    ok = SearchSession("clickbus", "direct", None, orch.identities.load(1), orch._pairs)
    orch.observe(ok, http_error=False, challenge=False, zero_results=False, timeout=False)
    assert orch._pairs["direct"]["uses"] == 1

    bad = SearchSession("clickbus", "direct", None, orch.identities.load(1), orch._pairs)
    orch.observe(bad, http_error=True, challenge=False, zero_results=False, timeout=False)
    # direct não é punida no pool (não é proxy), mas o detector sobe a suspeita
    assert orch.detector.suspicion.get("direct", 0.0) > 0.0


def test_orchestrator_refresh_pool_force_harvests(orch):
    """force=True desliga o fast path (pool forte) e exige colheita;
    force=False respeita o fast path do ensure_pool."""
    seen = {}
    orch.pool.ensure_pool = lambda min_valid=None, force_harvest=False: (
        seen.update(force_harvest=force_harvest, last_refresh=orch.pool.state.last_refresh) or 0
    )
    orch.pool.state.last_refresh = time.time()  # pool fresco de propósito
    orch.refresh_pool()
    assert seen["force_harvest"] is False, "sem force: fast path do pool forte é respeitado"
    orch.refresh_pool(force=True)
    assert seen["force_harvest"] is True, "force: colheita imediata (fast path desligado)"
    assert seen["last_refresh"] == 0.0, "force zera o last_refresh antes do ensure"

# ── Auditoria de rotação ────────────────────────────────────────────

def test_audit_record_and_tail(tmp_path):
    """Eventos de rotação gravam em JSONL e o tail lê de volta."""
    audit = RotationAudit(path=tmp_path / "events.jsonl")
    audit.record("pair_selected", exit_key="http://1.2.3.4:8080", source="clickbus", identity_seed=4242)
    audit.record("failure", exit_key="http://1.2.3.4:8080", source="clickbus", identity_seed=4242,
                 signals={"challenge": True}, level=1.0)
    events = audit.tail(5)
    assert [e["event"] for e in events] == ["pair_selected", "failure"]
    assert events[0]["identity"] == 4242
    assert events[1]["signals"]["challenge"] is True


def test_audit_gc_rolls_to_old(tmp_path):
    """Passou do teto: o arquivo principal rola pra .old, não apaga histórico."""
    audit = RotationAudit(path=tmp_path / "events.jsonl", max_lines=5)
    for i in range(12):
        audit.record("success", exit_key="direct", source="buser", identity_seed=i)
    old = tmp_path / "events.old.jsonl"
    assert old.exists()
    # arquivo novo existe de novo (recomeçou)
    assert audit.path.exists()


def test_audit_gc_never_raises_on_missing_file(tmp_path):
    audit = RotationAudit(path=tmp_path / "events.jsonl")
    assert audit.tail() == []  # sem arquivo, sem erro


def test_doctor_collect_is_hermetic(monkeypatch):
    """collect() não abre browser/rede: só lê estado dos módulos."""
    import tempfile
    import threading

    from src.scrapers.stealth import doctor
    from src.scrapers.stealth.orchestrator import StealthOrchestrator
    from src.scrapers.stealth.exit_pool import ExitPool
    from src.scrapers.stealth.block_detector import BlockDetector
    from src.scrapers.stealth.identity import IdentityManager
    from src.scrapers.stealth.audit import RotationAudit

    tmp = tempfile.mkdtemp()
    o = StealthOrchestrator.__new__(StealthOrchestrator)
    o.pool = ExitPool(state_file=f"{tmp}/pool.json")
    o.detector = BlockDetector(state_file=f"{tmp}/susp.json")
    o.identities = IdentityManager(root=f"{tmp}/ids")
    o._pairs = {}
    o._flags = {}
    o._lock = threading.Lock()
    # doctor.py importa `orchestrator` (instância) — patcha o nome no módulo doctor
    monkeypatch.setattr(doctor, "orchestrator", o)
    monkeypatch.setattr(doctor, "audit", RotationAudit(path=f"{tmp}/ev.jsonl"))
    rep = doctor.collect()
    assert rep["pool"]["total_registered"] == 0
    assert rep["pool"]["pool_ok"] is False  # 0 < min_valid
    assert rep["overall_ok"] is False


# ── T1: sentinela de drift (bff_drift) ──────────────────────────────

def test_audit_record_bff_drift(tmp_path):
    """T1: o evento bff_drift grava source + shape_hash + missing_keys;
    os gravadores antigos (sem os campos novos) continuam funcionando."""
    aud = RotationAudit(path=tmp_path / "events.jsonl")
    aud.record("bff_drift", exit_key="http://1.2.3.4:8080", source="flixbus",
               shape_hash="abc123", missing_keys=["trips"])
    ev = aud.tail(5)
    assert ev[0]["event"] == "bff_drift"
    assert ev[0]["source"] == "flixbus"
    assert ev[0]["shape_hash"] == "abc123"
    assert ev[0]["missing_keys"] == ["trips"]
    # aditivo: evento antigo sem campos novos — nada quebra, chave ausente
    aud.record("success", exit_key="direct", source="buser")
    assert "shape_hash" not in aud.tail(1)[0]


def test_record_bff_drift_helper(tmp_path, monkeypatch):
    """T1: record_bff_drift (usado pelos scrapers BFF) grava no audit do módulo."""
    import src.scrapers.stealth.audit as audit_mod

    aud = RotationAudit(path=tmp_path / "events.jsonl")
    monkeypatch.setattr(audit_mod, "audit", aud)
    audit_mod.record_bff_drift(source="buson", exit_key="direct",
                               shape_hash="h1", missing_keys=["trips"])
    ev = aud.tail(1)[0]
    assert ev["event"] == "bff_drift" and ev["source"] == "buson"
    assert ev["missing_keys"] == ["trips"] and ev["shape_hash"] == "h1"
    # missing_keys ausente vira lista vazia (o shape_hash já cobre o resto)
    aud2 = RotationAudit(path=tmp_path / "ev2.jsonl")
    monkeypatch.setattr(audit_mod, "audit", aud2)
    audit_mod.record_bff_drift(source="buson", exit_key="direct", shape_hash="h2")
    assert aud2.tail(1)[0]["missing_keys"] == []


def test_record_bff_drift_dedupes_stable_shape_zero(tmp_path, monkeypatch):
    """P1: zero repetido com shape IGUAL e estável (sem chaves faltantes)
    não grava bff_drift novo — evita falso alerta "shape mudou?" e a
    absolvição de 900s do zero_results se estendendo a cada zero legítimo.
    Shape novo ou chave faltando continua gravando (drift de verdade)."""
    import src.scrapers.stealth.audit as audit_mod

    aud = RotationAudit(path=tmp_path / "ev.jsonl")
    monkeypatch.setattr(audit_mod, "audit", aud)
    audit_mod.record_bff_drift(source="clickbus", exit_key="direct", shape_hash="h1")
    assert len(aud.tail(10)) == 1
    # mesmo zero repetido (shape estável) → sem evento novo:
    audit_mod.record_bff_drift(source="clickbus", exit_key="direct", shape_hash="h1")
    assert len(aud.tail(10)) == 1
    # shape mudou → grava de novo:
    audit_mod.record_bff_drift(source="clickbus", exit_key="direct", shape_hash="h2")
    assert len(aud.tail(10)) == 2
    # shape igual mas CHAVE FALTANDO (mudança estrutural) → grava:
    audit_mod.record_bff_drift(source="clickbus", exit_key="direct", shape_hash="h2",
                               missing_keys=["trips"])
    assert len(aud.tail(10)) == 3
    # outra fonte não herdou o estado (dedupe é por fonte):
    audit_mod.record_bff_drift(source="buson", exit_key="direct", shape_hash="h1")
    assert len(aud.tail(10)) == 4


def test_audit_has_recent_event(tmp_path):
    """T1: só o bff_drift RECENTE (dentro da janela) da MESMA fonte absolve."""
    import json

    aud = RotationAudit(path=tmp_path / "events.jsonl")
    aud.record("bff_drift", exit_key="direct", source="clickbus", shape_hash="h", missing_keys=[])
    assert aud.has_recent_event("bff_drift", source="clickbus", within_s=900.0)
    assert not aud.has_recent_event("bff_drift", source="buser", within_s=900.0)
    assert not aud.has_recent_event("success", source="clickbus", within_s=900.0)
    # evento antigo (ts fora da janela) não absolve
    with open(aud.path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time() - 999_999, "event": "bff_drift",
                            "source": "buser", "exit": "direct", "identity": None}) + "\n")
    assert not aud.has_recent_event("bff_drift", source="buser", within_s=900.0)


def test_block_detector_recent_bff_drift(tmp_path):
    """T1: a consulta de atribuição do detector — só a fonte certa conta."""
    from src.scrapers.stealth.block_detector import recent_bff_drift

    aud = RotationAudit(path=tmp_path / "events.jsonl")
    assert not recent_bff_drift(aud, "clickbus")
    aud.record("bff_drift", exit_key="direct", source="clickbus", shape_hash="h", missing_keys=[])
    assert recent_bff_drift(aud, "clickbus")
    assert not recent_bff_drift(aud, "buser")


def test_has_recent_event_tolerates_clock_skew(tmp_path):
    """Um evento cujo ts está levemente NO FUTURO (ajuste de NTP em VM/CI,
    até 1s) ainda conta como recente — protege o par record→has_recent_event
    contra flake em runners (a janela não corta ts 'futuro' de milissegundos)."""
    import json

    aud = RotationAudit(path=tmp_path / "events.jsonl")
    with open(aud.path, "w", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time() + 0.5, "event": "bff_drift",
                            "source": "clickbus", "exit": "direct", "identity": None}) + "\n")
    assert aud.has_recent_event("bff_drift", source="clickbus", within_s=900.0)
    # skew maior que a tolerância (10s no futuro) NÃO conta:
    with open(aud.path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time() + 10, "event": "success",
                            "source": "buser", "exit": "direct", "identity": None}) + "\n")
    assert not aud.has_recent_event("success", source="buser", within_s=900.0)


def _orch_identity(orch, seed: int = 1) -> None:
    """Par direto + identidade salva, padrão dos testes de observe."""
    orch._pairs = {"direct": {"seed": seed, "uses": 0, "cap": 5, "updated": time.time()}}
    orch.identities.save(IdentityBundle(
        seed=seed, user_agent="x", browser="chrome", platform="windows",
        viewport_width=1920, viewport_height=1080, locale="pt-BR",
        languages=["pt-BR"], timezone="America/Sao_Paulo",
        webgl_vendor="v", webgl_renderer="r", created_at=0.0,
    ))


def test_orchestrator_zero_results_blamed_to_drift(orch):
    """T1: bff_drift recente da fonte -> zero_results NÃO sobe a suspeita do IP."""
    import sys

    orch_mod = sys.modules["src.scrapers.stealth.orchestrator"]
    _orch_identity(orch)
    orch_mod.audit.record("bff_drift", exit_key="direct", source="clickbus",
                          shape_hash="h", missing_keys=[])
    sess = SearchSession("clickbus", "direct", None, orch.identities.load(1), orch._pairs)
    orch.observe(sess, http_error=False, challenge=False, zero_results=True, timeout=False)
    assert orch.detector.suspicion.get("direct", 0.0) == 0.0


def test_orchestrator_zero_results_without_drift_still_punishes(orch):
    """T1: sem drift recente, zero_results pune como sempre (0.5 * smoothing)."""
    _orch_identity(orch)
    sess = SearchSession("clickbus", "direct", None, orch.identities.load(1), orch._pairs)
    orch.observe(sess, http_error=False, challenge=False, zero_results=True, timeout=False)
    assert orch.detector.suspicion["direct"] == pytest.approx(0.25)


def test_orchestrator_drift_does_not_absolve_http_error(orch):
    """T1: a drift só absolve o sinal zero — http_error de verdade segue punindo."""
    import sys

    orch_mod = sys.modules["src.scrapers.stealth.orchestrator"]
    _orch_identity(orch)
    orch_mod.audit.record("bff_drift", exit_key="direct", source="clickbus",
                          shape_hash="h", missing_keys=[])
    sess = SearchSession("clickbus", "direct", None, orch.identities.load(1), orch._pairs)
    orch.observe(sess, http_error=True, challenge=False, zero_results=False, timeout=False)
    assert orch.detector.suspicion["direct"] == pytest.approx(0.5)


# ── T2: métricas da busca (path + duration_s) ────────────────────────

def test_session_report_carries_path_and_duration(orch):
    """T2: report(path, duration_s) flui p/ os eventos success/failure da auditoria."""
    import sys

    orch_mod = sys.modules["src.scrapers.stealth.orchestrator"]
    orch.pool.pick = lambda: None  # type: ignore[method-assign]
    sess = orch.begin_search("clickbus")
    sess.report(path="bff")
    succ = [e for e in orch_mod.audit.tail(10) if e.get("event") == "success" and e.get("path") == "bff"]
    assert succ, "busca bff deve gravar success com path='bff'"
    assert succ[0]["source"] == "clickbus"
    assert isinstance(succ[0]["duration_s"], (int, float)) and succ[0]["duration_s"] >= 0.0

    sess2 = orch.begin_search("flixbus")
    sess2.report(zero_results=True, path="browser", duration_s=12.5)
    fail = [e for e in orch_mod.audit.tail(10) if e.get("event") == "failure" and e.get("path") == "browser"]
    assert fail, "busca browser c/ zero deve gravar failure com path='browser'"
    assert fail[0]["duration_s"] == 12.5
    assert fail[0]["signals"]["zero_results"] is True


# ── T13: validação multi-alvo do pool (1 alvo por família BFF) ──────

_VALIDATOR_T1 = "https://www.clickbus.com.br/onibus"
_VALIDATOR_T2 = "https://global.api.flixbus.com/search/autocomplete/cities?q=sao-paulo"
_VALIDATOR_T3 = "https://p10-stops-api-net.prd.plataforma10.com/stops/stops/search?term=sao-paulo&idCountry=4"


class _FakeValidatorResp:
    def __init__(self, status: int = 200) -> None:
        self.status_code = status


def _mock_validator_http(monkeypatch, statuses: dict[str, int], calls: list) -> None:
    """Mock do curl_cffi.requests.get do validador: resposta por alvo."""
    import curl_cffi.requests

    def fake_get(url, **kwargs):
        calls.append(url)
        return _FakeValidatorResp(statuses.get(url, 503))

    monkeypatch.setattr(curl_cffi.requests, "get", fake_get)


def test_pool_validate_multi_target_scores_n_plus(tmp_path, monkeypatch):
    """T13: saída que passa em 2 dos 3 alvos (mín 2) entra e pontua 2/3."""
    pool = _pool(tmp_path)
    calls: list = []
    _mock_validator_http(monkeypatch, {_VALIDATOR_T1: 200, _VALIDATOR_T2: 200, _VALIDATOR_T3: 503}, calls)
    ok = pool.validate(["http://1.2.3.4:3128"], 1)
    assert ok == 1
    rec = pool.state.exits["http://1.2.3.4:3128"]
    assert rec.successes == 2 and rec.failures == 1
    assert rec.score == pytest.approx(2 / 3)
    assert calls == [_VALIDATOR_T1, _VALIDATOR_T2, _VALIDATOR_T3]


def test_pool_validate_rejects_below_min_passes(tmp_path, monkeypatch):
    """T13: só 1 dos 3 alvos (< mín 2) -> a saída NÃO entra no pool."""
    pool = _pool(tmp_path)
    calls: list = []
    _mock_validator_http(monkeypatch, {_VALIDATOR_T1: 503, _VALIDATOR_T2: 200, _VALIDATOR_T3: 503}, calls)
    ok = pool.validate(["http://1.2.3.4:3128"], 1)
    assert ok == 0
    assert "http://1.2.3.4:3128" not in pool.state.exits
    assert len(calls) == 3  # testa as 3 famílias antes de rejeitar


def test_pool_validate_min_passes_configurable(tmp_path, monkeypatch):
    """T13: N configurável — com min 3, só quem passa em todas pontua (score 1.0)."""
    from src.config import settings

    monkeypatch.setattr(settings.stealth, "validator_min_passes", 3)
    pool = _pool(tmp_path)
    calls: list = []
    _mock_validator_http(monkeypatch, {_VALIDATOR_T1: 200, _VALIDATOR_T2: 200, _VALIDATOR_T3: 200}, calls)
    assert pool.validate(["http://1.2.3.4:3128"], 1) == 1
    rec = pool.state.exits["http://1.2.3.4:3128"]
    assert rec.successes == 3 and rec.failures == 0
    assert rec.score == 1.0


def test_pool_validate_quick_uses_first_target_only(tmp_path, monkeypatch):
    """T13: quick (renovação) continua de olho no 1º alvo — não reclassifica
    as outras famílias; 1 alvo passado já pontua."""
    pool = _pool(tmp_path)
    calls: list = []
    _mock_validator_http(monkeypatch, {_VALIDATOR_T1: 200, _VALIDATOR_T2: 503, _VALIDATOR_T3: 503}, calls)
    assert pool.validate(["http://1.2.3.4:3128"], 1, quick=True) == 1
    assert calls == [_VALIDATOR_T1]
    rec = pool.state.exits["http://1.2.3.4:3128"]
    assert rec.successes == 1 and rec.failures == 0


def test_pool_validate_legacy_single_target(tmp_path, monkeypatch):
    """T13: validator_urls vazio -> fallback no alvo único legado
    (validator_url); min_passes clampa em 1."""
    from src.config import settings

    monkeypatch.setattr(settings.stealth, "validator_urls", [])
    monkeypatch.setattr(settings.stealth, "validator_url", _VALIDATOR_T1)
    pool = _pool(tmp_path)
    calls: list = []
    _mock_validator_http(monkeypatch, {_VALIDATOR_T1: 200}, calls)
    assert pool.validate(["http://1.2.3.4:3128"], 1) == 1
    assert calls == [_VALIDATOR_T1]
    rec = pool.state.exits["http://1.2.3.4:3128"]
    assert rec.successes == 1 and rec.failures == 0


# ── T1/T2: seção de saúde das fontes no doctor ───────────────────────

def test_doctor_sources_health_section(monkeypatch):
    """T1/T2: 'Saúde das fontes' do collect() — % de fallback por fonte +
    últimos bff_drift (fonte + chaves faltantes), lidos do JSONL."""
    import tempfile
    import threading

    from src.scrapers.stealth import doctor
    from src.scrapers.stealth.orchestrator import StealthOrchestrator
    from src.scrapers.stealth.exit_pool import ExitPool
    from src.scrapers.stealth.block_detector import BlockDetector
    from src.scrapers.stealth.identity import IdentityManager
    from src.scrapers.stealth.audit import RotationAudit

    tmp = tempfile.mkdtemp()
    o = StealthOrchestrator.__new__(StealthOrchestrator)
    o.pool = ExitPool(state_file=f"{tmp}/pool.json")
    o.detector = BlockDetector(state_file=f"{tmp}/susp.json")
    o.identities = IdentityManager(root=f"{tmp}/ids")
    o._pairs = {}
    o._flags = {}
    o._lock = threading.Lock()
    audit = RotationAudit(path=f"{tmp}/ev.jsonl")
    monkeypatch.setattr(doctor, "orchestrator", o)
    monkeypatch.setattr(doctor, "audit", audit)

    # evento legado (sem path) não entra na seção
    audit.record("success", exit_key="direct", source="clickbus")
    # T2: métricas por caminho
    audit.record("success", exit_key="direct", source="clickbus", path="bff", duration_s=1.2)
    audit.record("failure", exit_key="direct", source="clickbus", path="browser", duration_s=40.0)
    audit.record("failure", exit_key="direct", source="flixbus", path="browser", duration_s=30.0)
    # T1: drift
    audit.record("bff_drift", exit_key="direct", source="flixbus", shape_hash="h1", missing_keys=["trips"])

    rep = doctor.collect()
    sh = rep["sources_health"]
    assert sh["fallback_by_source"]["clickbus"]["fallback_pct"] == 50.0
    assert sh["fallback_by_source"]["clickbus"]["searches"] == 2
    assert sh["fallback_by_source"]["flixbus"]["fallback_pct"] == 100.0
    assert sh["last_bff_drift"]["flixbus"]["missing_keys"] == ["trips"]
    assert sh["last_bff_drift"]["flixbus"]["shape_hash"] == "h1"
    assert sh["drift_events_in_window"] == 1
    # print_report sobrevive à seção nova
    doctor.print_report(rep)


# ── Caminho browser (fallback Camoufox): modelo fpgen em caminho não-ASCII ──

def _fake_fpgen_model(tmp_path, *, with_dat=False, corrupt_dat=False, missing_zst=False,
                      pin_expected=None, pin_sha="0" * 64):
    """Modelo fpgen sintético (em tmp) + pin do camoufox — sem tocar o venv real."""
    import hashlib
    import json

    import zstandard

    data = tmp_path / "fpgen" / "data"
    data.mkdir(parents=True)
    payload = b"VALUES-DAT-PAYLOAD-" + b"x" * 64
    zst_blobs = {
        "fingerprint-network.json.zst": zstandard.ZstdCompressor().compress(b"network"),
        "values.json.zst": zstandard.ZstdCompressor().compress(b"values-json"),
        "values.dat.zst": zstandard.ZstdCompressor().compress(payload),
    }
    for name, blob in zst_blobs.items():
        if not missing_zst:
            (data / name).write_bytes(blob)
    pin = tmp_path / "fpgen-model.json"
    pin.write_text(json.dumps({
        "tag": "model-test",
        "sha256": pin_sha,
        "decompressed_sha256": {"values.dat": (
            pin_expected if pin_expected is not None else hashlib.sha256(payload).hexdigest())},
    }), encoding="utf-8")
    (data / ".pinned-model").write_text(pin_sha + "\n", encoding="utf-8")
    if with_dat:
        (data / "values.dat").write_bytes(payload if not corrupt_dat else b"corrompido")
    return data, pin, payload


def test_camoufox_fpgen_repair_selective(tmp_path):
    """C1: descomprime SOMENTE values.dat (os 3 .zst ficam intactos — exigência
    do guard is_pinned do camoufox); o hash é assertado contra o pin; idempotente."""
    import hashlib

    from src.scrapers.stealth.camoufox_fpgen import repair_values_dat

    data, pin, payload = _fake_fpgen_model(tmp_path)
    res = repair_values_dat(data_dir=data, pin_path=pin)
    assert res["status"] == "repaired"
    assert (data / "values.dat").read_bytes() == payload
    assert res["sha256"] == hashlib.sha256(payload).hexdigest()
    for name in ("fingerprint-network.json.zst", "values.dat.zst", "values.json.zst"):
        assert (data / name).exists()

    # idempotente: values.dat já correto → não reescreve nada
    res2 = repair_values_dat(data_dir=data, pin_path=pin)
    assert res2["status"] == "ok"

    # hash divergente → reescreve do .zst (o .zst continua intacto)
    (data / "values.dat").write_bytes(b"lixo")
    res3 = repair_values_dat(data_dir=data, pin_path=pin)
    assert res3["status"] == "repaired"
    assert (data / "values.dat").read_bytes() == payload


def test_camoufox_fpgen_repair_pin_mismatch_raises(tmp_path):
    """Assert do hash fixo: descompresso != valor do pin → para sem deixar
    arquivo (escrita atômica: só substitui quando o hash confere)."""
    from src.scrapers.stealth.camoufox_fpgen import repair_values_dat

    data, pin, _ = _fake_fpgen_model(tmp_path, pin_expected="f" * 64)
    with pytest.raises(ValueError, match="pin do camoufox"):
        repair_values_dat(data_dir=data, pin_path=pin)
    assert not (data / "values.dat").exists()


def test_camoufox_fpgen_repair_missing_model(tmp_path):
    """Sem .zst nem .dat → model_incomplete (aponta p/ uv sync / fpgen fetch)."""
    from src.scrapers.stealth.camoufox_fpgen import repair_values_dat

    data, pin, _ = _fake_fpgen_model(tmp_path, missing_zst=True)
    res = repair_values_dat(data_dir=data, pin_path=pin)
    assert res["status"] == "model_incomplete"
    assert "fpgen fetch" in res["error"]


def test_camoufox_fpgen_repair_no_fpgen(tmp_path, monkeypatch):
    """fpgen ausente (resolução real None) → error honesto, sem exception."""
    import src.scrapers.stealth.camoufox_fpgen as cf

    monkeypatch.setattr(cf, "_fpgen_data_dir", lambda: None)
    res = cf.repair_values_dat()
    assert res["status"] == "error"


def test_collect_browser_fallback_states(tmp_path, monkeypatch):
    """C2: a seção JSON do doctor cobre os estados reais — hermetic (caminhos
    sintéticos, probe do indexed_zstd desligado, cache de binário vazio)."""
    import src.scrapers.stealth.camoufox_fpgen as cf

    empty_cache = tmp_path / "bin-cache"  # não existe → binário ausente
    kwargs = dict(binary_cache_dir=empty_cache, probe_indexed_zstd=False)

    # needs_repair: .zst em ordem, values.dat ausente (o estado que quebra a dev)
    data, pin, _ = _fake_fpgen_model(tmp_path)
    rep = cf.collect_browser_fallback(data_dir=data, pin_path=pin, **kwargs)
    assert rep["status"] == "needs_repair"
    assert rep["fpgen"]["values_dat"]["state"] == "missing"
    assert rep["fpgen"]["pinned"] is True
    assert "camoufox_fpgen" in rep["hint"]
    assert rep["browser_binary"]["installed"] is False

    # ok: pós-reparo (values.dat com o hash do pin)
    cf.repair_values_dat(data_dir=data, pin_path=pin)
    rep = cf.collect_browser_fallback(data_dir=data, pin_path=pin, **kwargs)
    assert rep["status"] == "ok"
    assert rep["fpgen"]["values_dat"]["state"] == "ok"

    # hash_mismatch: values.dat corrompido
    (data / "values.dat").write_bytes(b"lixo")
    rep = cf.collect_browser_fallback(data_dir=data, pin_path=pin, **kwargs)
    assert rep["status"] == "hash_mismatch"

    # model_incomplete: dir sem .zst nem .dat
    bare = tmp_path / "bare"
    bare.mkdir()
    rep = cf.collect_browser_fallback(data_dir=bare, pin_path=pin, **kwargs)
    assert rep["status"] == "model_incomplete"

    # camoufox_missing: a deteção de versão é monkeypatchada
    monkeypatch.setattr(cf, "_camoufox_version", lambda: (False, None))
    rep = cf.collect_browser_fallback(data_dir=bare, pin_path=pin, **kwargs)
    assert rep["status"] == "camoufox_missing"
    assert rep["camoufox"]["installed"] is False


def test_collect_browser_fallback_probe_ok_reclassifies(tmp_path, monkeypatch):
    """Guarda contra false-positive (revisão adversarial): em máquina onde o
    indexed_zstd ABRE o .zst (caminho ASCII / fora do Windows, probe ok=True),
    'values.dat ausente + .zst presentes' é o estado PINADO normal — a seção
    reporta ok, não needs_repair."""
    import src.scrapers.stealth.camoufox_fpgen as cf

    empty_cache = tmp_path / "bin-cache"
    data, pin, _ = _fake_fpgen_model(tmp_path)  # .zst em ordem, values.dat ausente
    monkeypatch.setattr(
        cf, "_probe_indexed_zstd",
        lambda zst: {"attempted": True, "ok": True, "error": None},
    )
    rep = cf.collect_browser_fallback(
        data_dir=data, pin_path=pin, binary_cache_dir=empty_cache,
    )
    assert rep["status"] == "ok"
    assert rep["fpgen"]["status"] == "ok"
    assert "estado normal" in rep["fpgen"]["note"]
    # controle: SEM probe (hermetic, como o teste acima) segue needs_repair
    rep2 = cf.collect_browser_fallback(
        data_dir=data, pin_path=pin, binary_cache_dir=empty_cache,
        probe_indexed_zstd=False,
    )
    assert rep2["status"] == "needs_repair"


def test_doctor_browser_fallback_section(monkeypatch):
    """C2: collect() carrega a seção browser_fallback (JSON) e o print_report
    (texto) sobrevive — mesmo padrão dos testes de seção do doctor."""
    import tempfile
    import threading

    from src.scrapers.stealth import doctor
    from src.scrapers.stealth.orchestrator import StealthOrchestrator
    from src.scrapers.stealth.exit_pool import ExitPool
    from src.scrapers.stealth.block_detector import BlockDetector
    from src.scrapers.stealth.identity import IdentityManager
    from src.scrapers.stealth.audit import RotationAudit

    tmp = tempfile.mkdtemp()
    o = StealthOrchestrator.__new__(StealthOrchestrator)
    o.pool = ExitPool(state_file=f"{tmp}/pool.json")
    o.detector = BlockDetector(state_file=f"{tmp}/susp.json")
    o.identities = IdentityManager(root=f"{tmp}/ids")
    o._pairs = {}
    o._flags = {}
    o._lock = threading.Lock()
    monkeypatch.setattr(doctor, "orchestrator", o)
    monkeypatch.setattr(doctor, "audit", RotationAudit(path=f"{tmp}/ev.jsonl"))

    fake_section = {
        "camoufox": {"installed": True, "version": "0.5.9"},
        "browser_binary": {"installed": True, "active_version": "158.0.1", "path": "x"},
        "fpgen": {"installed": True, "pinned": True, "status": "needs_repair",
                  "values_dat": {"state": "missing"}, "hint": "rode o fix"},
        "indexed_zstd_probe": {"attempted": True, "ok": False,
                               "error": "ValueError: Unable to create a ZSTDSeekContext"},
        "status": "needs_repair",
        "cause": "caminho não-ASCII",
        "hint": "rode o fix",
    }
    monkeypatch.setattr(doctor, "collect_browser_fallback", lambda: fake_section)
    rep = doctor.collect()
    assert rep["browser_fallback"] == fake_section
    # a seção não contamina o overall_ok (política de pool): aqui é False por pool vazio
    assert rep["overall_ok"] is False
    doctor.print_report(rep)
