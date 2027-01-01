"""T26: `findbus report` — relatório semanal da auditoria do stealth
(rotation_events.jsonl + rollover .old).

Hermetic: eventos gravados em tmp (JSONL na mão), janela e caminhos
injetáveis; o main aponta o _EVENTS_DIR p/ tmp — nada de data/ real.
"""
import json
import time

import pytest

from src import cli_report, utc
from src.cli_report import build_report, load_events, to_markdown

T0 = 1_800_000_000.0
DAY = 86400.0


def _ev(ts, event, source="clickbus", exit_key="1.2.3.4:8080", **extra):
    e = {"ts": ts, "event": event, "source": source, "exit": exit_key, "identity": 7}
    e.update({k: v for k, v in extra.items() if v is not None})
    return e


def _write_events(tmp_path, events, rollover=False):
    target = tmp_path / ("rotation_events.old.jsonl" if rollover else "rotation_events.jsonl")
    with open(target, "w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    return target


# ---------------------------------------------------------------- agregação


def test_build_report_challenges_by_source_and_exit(tmp_path):
    events = [
        _ev(T0, "success", source="a", exit_key="x1", signals={"challenge": True}),
        _ev(T0 + 1, "failure", source="a", exit_key="x2", signals={"challenge": True}),
        _ev(T0 + 2, "success", source="b", exit_key="direct", signals={"challenge": True}),
        _ev(T0 + 3, "success", source="a", signals={"challenge": False}),
        _ev(T0 + 4, "failure", source="b"),
    ]
    rep = build_report(events, since_ts=T0 - DAY, until_ts=T0 + 2 * DAY)
    assert rep["events_in_period"] == 5
    assert rep["challenges_total"] == 3
    assert rep["challenges_by_source"]["a"] == {"count": 2, "by_exit": {"x1": 1, "x2": 1}}
    assert rep["challenges_by_source"]["b"] == {"count": 1, "by_exit": {"direct": 1}}
    # "a": success(x1) + failure(x2) + success = 2 sucessos, 1 falha
    assert rep["outcomes_by_source"]["a"] == {"success": 2, "failure": 1}
    assert rep["outcomes_by_source"]["b"] == {"success": 1, "failure": 1}
    # ordem: mais challenges primeiro
    assert list(rep["challenges_by_source"]) == ["a", "b"]


def test_build_report_retired_identities(tmp_path):
    events = [
        _ev(T0, "identity_retired", source="flixbus", exit_key="x",
            identity_seed=99, burned_exits=3),
    ]
    # identity_seed vira o campo "identity" (assinatura do record do audit)
    events[0]["identity"] = 99
    rep = build_report(events, since_ts=T0 - DAY, until_ts=T0 + DAY)
    assert rep["identities_retired"] == [
        {"identity_seed": 99, "source": "flixbus", "burned_exits": 3,
         "ts": utc.utc_from_ts(T0).isoformat()}
    ]


def test_build_report_pool_is_distinct_exits(tmp_path):
    events = [
        _ev(T0 + i, "pair_selected", source="a", exit_key="1.2.3.4:8080") for i in range(4)
    ] + [
        _ev(T0 + i, "pair_selected", source="a", exit_key="5.6.7.8:8080") for i in range(2)
    ] + [_ev(T0, "pair_selected", source="a", exit_key="direct")]
    rep = build_report(events, since_ts=T0 - 1, until_ts=T0 + 10)
    assert rep["pool"]["distinct_exits_in_period"] == 2  # "direct" não conta como saída
    assert rep["pool"]["top_exits"][0] == "1.2.3.4:8080 (4)"


def test_build_report_window_filters(tmp_path):
    events = [_ev(T0 - 30 * DAY, "success"), _ev(T0, "failure")]
    rep = build_report(events, since_ts=T0 - 7 * DAY, until_ts=T0 + DAY)
    assert rep["events_in_period"] == 1
    assert rep["outcomes_by_source"]["clickbus"]["failure"] == 1
    # janela vazia
    empty = build_report(events, since_ts=T0 + 100, until_ts=T0 + 200)
    assert empty["events_in_period"] == 0 and empty["challenges_total"] == 0


# ---------------------------------------------------------------- load/rollover


def test_load_events_includes_rollover_and_sorts(tmp_path):
    _write_events(tmp_path, [_ev(T0 + 10, "success")])
    _write_events(tmp_path, [_ev(T0, "failure")], rollover=True)
    events = load_events(tmp_path)
    assert [e["event"] for e in events] == ["failure", "success"]  # .old antes (mais antigo)


def test_load_events_tolerates_bad_lines(tmp_path):
    target = tmp_path / "rotation_events.jsonl"
    target.write_text('{"ts": 1, "event": "success"}\nlixo\n\n{"ts": 2, "event": "failure"}\n',
                     encoding="utf-8")
    events = load_events(tmp_path)
    assert [e["event"] for e in events] == ["success", "failure"]


def test_load_events_no_dir_is_empty(tmp_path):
    assert load_events(tmp_path / "sem-estado") == []


# ---------------------------------------------------------------- markdown


def test_markdown_sections_and_rows(tmp_path):
    events = [
        _ev(T0, "success", source="a", exit_key="x1", signals={"challenge": True}),
        _ev(T0 + 1, "identity_retired", source="b", identity=42, burned_exits=2),
    ]
    md = to_markdown(build_report(events, since_ts=T0 - DAY, until_ts=T0 + DAY))
    assert "## Challenges: 1" in md
    assert "| a | 1 | x1×1 |" in md
    assert "## Identidades aposentadas: 1" in md
    assert "| 42 | b | 2 |" in md
    assert "## Sucessos × falhas por fonte" in md
    assert "## Pool no período" in md


# ---------------------------------------------------------------- main/CLI


def test_main_json_default(monkeypatch, capsys, tmp_path):
    _write_events(tmp_path, [_ev(T0, "success")])
    monkeypatch.setattr(cli_report, "_EVENTS_DIR", tmp_path)
    monkeypatch.setattr(time, "time", lambda: T0 + 7 * DAY)
    rc = cli_report.main(["--weeks", "1"])
    assert rc == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["events_in_period"] == 1 and parsed["period_days"] == 7.0


def test_main_md_output(monkeypatch, capsys, tmp_path):
    _write_events(tmp_path, [_ev(T0, "failure")])
    monkeypatch.setattr(cli_report, "_EVENTS_DIR", tmp_path)
    monkeypatch.setattr(time, "time", lambda: T0 + 7 * DAY)
    assert cli_report.main(["--md"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("# FindBus — relatório de rotação")
    assert "## Sucessos × falhas por fonte" in out


def test_main_invalid_weeks(monkeypatch, tmp_path):
    with pytest.raises(SystemExit):
        cli_report.main(["--weeks", "0"])
