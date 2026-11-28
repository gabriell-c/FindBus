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


# ── Block detector ───────────────────────────────────────────────────

def test_detect_challenge_markers():
    assert detect_challenge("<html>Just a moment...</html>")
    assert detect_challenge("cf-chl-bypass present")
    assert not detect_challenge("<html>normal results</html>")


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


# ── Orquestrador (sem rede) ──────────────────────────────────────────

class _NoopPacer:
    def wait_for_slot(self, source):
        return None


@pytest.fixture
def orch(tmp_path, monkeypatch):
    """Orquestrador hermetico: state files, pacer e pool sem rede."""
    import sys
    import src.scrapers.stealth.orchestrator  # garante import
    from src.scrapers.stealth.identity import IdentityManager

    orch_mod = sys.modules["src.scrapers.stealth.orchestrator"]
    o = StealthOrchestrator()
    o.pool = ExitPool(state_file=tmp_path / "pool.json")
    o.detector = BlockDetector(state_file=tmp_path / "susp.json")
    o.identities = IdentityManager(root=tmp_path / "ids")
    monkeypatch.setattr(orch_mod, "_PAIRS_FILE", tmp_path / "pairs.json")
    monkeypatch.setattr(orch_mod, "pacer", _NoopPacer())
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
