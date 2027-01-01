"""T5/T28: `findbus status` — status operacional agregado, sem servidor.

Hermetic: cache e auditoria apontam p/ tmp_path (mesmos caminhos reais do
módulo, injetáveis); o doctor é mockado (snapshot fixo); a matemática da
capacidade diária (T28) é re-derivada da config em testes — nada de valor
hardcodado que envelheça quando o yaml mudar.
"""
import json
from datetime import datetime, UTC

import pytest

from src import cli_status
from src.cache.sqlite_cache import ScraperCache
from src.config import settings
from src.scrapers.stealth.audit import RotationAudit

NOW = 1_800_000_000.0


def _seed_cache(tmp_path, rows):
    """Cache tmp com entradas de cache controladas por timestamp.

    ``rows``: (source, n, max_ts, min_ts) por fonte."""
    cache = ScraperCache(6, db_path=tmp_path / "s.db")
    for source, n, max_ts, min_ts in rows:
        for i in range(n):
            # PK do cache inclui (source, origin, destination, travel_date):
            # origem distinta por linha senão tudo colapsa em 1 linha.
            ts = min_ts + (max_ts - min_ts) * i / (n - 1) if n > 1 else max_ts
            cache.conn.execute(
                "INSERT OR REPLACE INTO cache (source, origin, destination, travel_date, data, timestamp) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (source, f"o{i}", "d", "2027-01-01", "[]", ts),
            )
    cache.conn.commit()
    return cache


def _doctor(pool_ok=True, drift_window=0):
    return {
        "pool": {"total_registered": 10, "available_healthy": 8,
                 "min_valid_target": 4, "pool_ok": pool_ok,
                 "in_cooldown": 0, "blacklisted": 0, "best": [],
                 "last_refresh_age_s": 0.0},
        "identities": {"bundles_on_disk": 12, "active_pairs": {}},
        "direct_ip": {"suspect": False, "score": 0.0, "note": "ok"},
        "sources_health": {"fallback_by_source": {}, "last_bff_drift": {},
                           "drift_events_in_window": drift_window},
        "suspect_exits": [], "recent_events": [], "event_count_last_n": 0,
        "overall_ok": pool_ok,
    }


# ---------------------------------------------------------------- cache


def test_cache_freshness_fresh_and_stale(tmp_path):
    cache = _seed_cache(tmp_path, [
        ("clickbus", 2, NOW - 100, NOW - 5000),     # dentro do TTL de 6h
        ("buser", 1, NOW - 30000, NOW - 30000),      # fora do TTL de 6h (21600s)
    ])
    out = cli_status.cache_freshness(cache.db_path, now=NOW)
    assert out["ttl_hours"] == 6
    assert out["total_entries"] == 3
    assert out["per_source"]["clickbus"]["fresh"] is True
    assert out["per_source"]["clickbus"]["entries"] == 2
    assert out["per_source"]["clickbus"]["max_age_s"] == pytest.approx(5000.0, abs=0.1)
    assert out["per_source"]["buser"]["fresh"] is False
    # last_success é o ISO UTC do MAX(ts)
    assert out["per_source"]["buser"]["last_success"] == \
        datetime.fromtimestamp(NOW - 30000, tz=UTC).isoformat()
    cache.close()


def test_cache_freshness_missing_db_is_honest(tmp_path):
    out = cli_status.cache_freshness(tmp_path / "inexistente.db", now=NOW)
    assert out["per_source"] == {} and out["total_entries"] == 0


# ---------------------------------------------------------------- sucessos


def test_source_success_rates_recent_window(tmp_path):
    audit = RotationAudit(path=tmp_path / "ev.jsonl")
    for _ in range(4):
        audit.record("success", exit_key="direct", source="a")
    audit.record("failure", exit_key="direct", source="a")
    assert cli_status.source_success_rates(tmp_path / "ev.jsonl") == {"a": 0.8}


def test_source_success_rates_window_caps_at_20(tmp_path):
    """Mesma janela do leitor do /api/sources: os 20 mais novos por fonte
    (aqui, 10 success + 10 failure = 0.5 — os 10 success mais antigos
    ficam FORA da janela)."""
    audit = RotationAudit(path=tmp_path / "ev.jsonl")
    for _ in range(10):
        audit.record("success", exit_key="direct", source="b")
    for _ in range(10):
        audit.record("failure", exit_key="direct", source="b")
    assert cli_status.source_success_rates(tmp_path / "ev.jsonl") == {"b": 0.5}


def test_source_success_rates_no_file_is_honest(tmp_path):
    assert cli_status.source_success_rates(tmp_path / "nao-existe.jsonl") == {}


def test_recent_bff_drift_tail_and_limit(tmp_path):
    audit = RotationAudit(path=tmp_path / "ev.jsonl")
    for i in range(3):
        audit.record("bff_drift", exit_key="1.2.3.4:8080", source="f",
                     shape_hash=f"h{i}", missing_keys=[f"k{i}"])
    drifts = cli_status.recent_bff_drift(tmp_path / "ev.jsonl", limit=2)
    assert len(drifts) == 2
    assert drifts[-1]["shape_hash"] == "h2" and drifts[-1]["missing_keys"] == ["k2"]
    assert cli_status.recent_bff_drift(tmp_path / "ev.jsonl") and \
        [d["shape_hash"] for d in cli_status.recent_bff_drift(tmp_path / "ev.jsonl")] == ["h0", "h1", "h2"]


# ---------------------------------------------------------------- T28


def test_daily_capacity_math_follows_config(tmp_path):
    """A aritmética é re-derivada da config atual (o teste não hardcoda os
    valores do yaml — muda o yaml, a expectativa muda junto)."""
    s, st = settings.scraping, settings.stealth
    doctor = _doctor()
    out = cli_status.daily_capacity(doctor, n_enabled_sources=8)

    active_hours = 24.0 - (s.quiet_hours_end - s.quiet_hours_start) % 24
    assert out["inputs"]["active_hours"] == active_hours
    burst = s.coffee_break_every
    cycle = (burst - 1) * (s.human_delay_min_seconds + s.human_delay_max_seconds) / 2 \
        + (s.coffee_break_min_minutes + s.coffee_break_max_minutes) / 2 * 60
    expected_rate = min(s.max_searches_per_hour, burst * 3600.0 / cycle)
    assert out["inputs"]["rate_per_hour_eff"] == pytest.approx(expected_rate, rel=1e-9)
    expected_pacer_day = expected_rate * active_hours
    # C2: a rotação só conta saídas VIVAS (available_healthy) — as
    # blacklisted/expiradas (total_registered − healthy) não rendem busca.
    rotation_day = doctor["pool"]["available_healthy"] * st.pair_max_uses
    assert out["rotation_capacity_day"] == rotation_day
    share = rotation_day // 8
    for name, row in out["sources"].items():
        if not getattr(settings.sources, name).enabled:
            assert row["enabled"] is False and row["capacity_day"] == 0
            continue
        assert row["pacer_day"] == pytest.approx(expected_pacer_day, abs=0.51)
        assert row["rotation_share_day"] == share
        assert row["capacity_day"] == int(min(expected_pacer_day, share))


def test_daily_capacity_disabled_quiet_window_is_24h():
    """start == end = janela desligada (regra do pacer) → 24h ativas."""
    cfg = settings.scraping.model_copy(update={"quiet_hours_start": 3, "quiet_hours_end": 3})
    out = cli_status.daily_capacity(_doctor(), n_enabled_sources=2, scraping=cfg)
    assert out["inputs"]["active_hours"] == 24.0


def test_daily_capacity_midnight_crossing_window():
    """Janela que cruza a meia-noite (22h → 4h): 6h mudas, 18h ativas."""
    cfg = settings.scraping.model_copy(update={"quiet_hours_start": 22, "quiet_hours_end": 4})
    out = cli_status.daily_capacity(_doctor(), n_enabled_sources=2, scraping=cfg)
    assert out["inputs"]["active_hours"] == 18.0


# ---------------------------------------------------------------- agregado


def test_collect_status_nada_novo(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_status, "_doctor_report", lambda: _doctor())
    cache = _seed_cache(tmp_path, [("clickbus", 1, NOW - 100, NOW - 100)])
    out = cli_status.collect_status(
        doctor_report=_doctor(), db_path=cache.db_path,
        audit_path=tmp_path / "vazio.jsonl", now=NOW,
    )
    assert out["summary"] == "nada novo"
    assert out["findings"] == []
    # C2: pool_total = saídas VIVAS (available_healthy=8 no _doctor), não o
    # total_registered (=10, inclui blacklisted/expiradas).
    assert out["capacity_day"]["inputs"]["pool_total"] == 8
    cache.close()


def test_collect_status_lists_every_change(tmp_path):
    audit = RotationAudit(path=tmp_path / "ev.jsonl")
    for _ in range(3):  # 3 falhas / 1 sucesso → taxa 25% (abaixo de 50%)
        audit.record("failure", exit_key="direct", source="low")
    audit.record("success", exit_key="direct", source="low")
    audit.record("bff_drift", exit_key="x", source="f", shape_hash="h")
    cache = _seed_cache(tmp_path, [("buser", 1, NOW - 999999, NOW - 999999)])
    out = cli_status.collect_status(
        doctor_report=_doctor(pool_ok=False, drift_window=1),
        db_path=cache.db_path, audit_path=tmp_path / "ev.jsonl", now=NOW,
    )
    joined = " | ".join(out["findings"])
    assert "pool fraco" in joined
    assert "cache de buser expirado" in joined
    assert "bff_drift" in joined
    assert out["summary"].startswith("4 item(ns) mudou")
    cache.close()


def test_collect_status_success_rate_low_is_finding(tmp_path):
    audit = RotationAudit(path=tmp_path / "ev.jsonl")
    for _ in range(3):
        audit.record("failure", exit_key="direct", source="x")
    out = cli_status.collect_status(
        doctor_report=_doctor(), db_path=tmp_path / "sem.db",
        audit_path=tmp_path / "ev.jsonl", now=NOW,
    )
    assert any("x abaixo de 50%" in f or "success_rate de x" in f for f in out["findings"])


# ---------------------------------------------------------------- main/--json


def test_main_json_emits_full_snapshot(monkeypatch, capsys):
    monkeypatch.setattr(cli_status, "collect_status", lambda **kw: {
        "summary": "nada novo", "findings": [],
    })
    assert cli_status.main(["--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["summary"] == "nada novo"


def test_main_text_summary_line(monkeypatch, capsys):
    monkeypatch.setattr(cli_status, "collect_status", lambda **kw: _doctor() | {
        "cache": {"db": "-", "ttl_hours": 6, "total_entries": 0, "per_source": {}},
        "sources": [], "alerts": {"recent_bff_drift": [], "drift_events_in_window": 0},
        "capacity_day": {"inputs": {"max_searches_per_hour": 30, "quiet_window_h": 5.0,
                                    "active_hours": 19.0, "rate_per_hour_eff": 30.0,
                                    "pair_max_uses": 5, "pool_total": 0,
                                    "n_enabled_sources": 0},
                         "rotation_capacity_day": 0, "sources": {}},
        "summary": "nada novo", "findings": [],
    })
    assert cli_status.main([]) == 0
    out = capsys.readouterr().out
    assert "RESUMO: nada novo" in out
    assert "CAPACIDADE DIARIA" in out
