"""``findbus report`` (T26) — relatório semanal da auditoria do stealth.

Agrega ``data/stealth_state/rotation_events.jsonl`` **e** o rollover
``rotation_events.old.jsonl`` (o GC da auditoria move, não apaga):
challenges por fonte/saída, identidades aposentadas, sucessos/falhas por
fonte e o tamanho do pool visto no período (saídas distintas observadas —
a auditoria não grava snapshot de pool, então é o melhor proxy local;
documentado).

Uso:
    findbus report                # últimos 7 dias, JSON (padrão, p/ máquina)
    findbus report --md          # mesmo período em Markdown (colar num doc)
    findbus report --weeks 2     # janela de 14 dias
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from src import utc

_EVENTS_DIR = Path(__file__).resolve().parent.parent / "data" / "stealth_state"
_MAIN = _EVENTS_DIR / "rotation_events.jsonl"
_OLD = _EVENTS_DIR / "rotation_events.old.jsonl"


def load_events(audit_dir: Path | None = None) -> list[dict]:
    """Eventos do JSONL principal + rollover ``.old`` (T26: o relatório
    cobre o que o GC rolou também). Hermetic: só arquivo local, em ordem
    cronológica; linhas ilegíveis são puladas (postura da auditoria)."""
    directory = Path(audit_dir) if audit_dir else _EVENTS_DIR
    paths = [directory / _MAIN.name, directory / _OLD.name]
    events: list[dict] = []
    for path in paths:
        if not path.exists():
            continue
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    events.sort(key=lambda e: e.get("ts") or 0.0)
    return events


def build_report(events: list[dict], *, since_ts: float, until_ts: float,
                 period_days: float = 7.0) -> dict:
    """Agrega os eventos da janela ``[since_ts, until_ts]`` (UTC-epoch).

    - ``challenges``: eventos success/failure com ``signals.challenge`` —
      total + contagem por fonte (e por saída dentro de cada fonte);
    - ``identities_retired``: eventos ``identity_retired`` (seed, fonte,
      saídas queimadas, ts ISO);
    - ``outcomes_by_source``: sucessos × falhas por fonte;
    - ``pool``: saídas distintas vistas no período (proxy de tamanho, ver
      docstring do módulo) + as mais movimentadas.
    """
    within = [e for e in events
              if isinstance(e.get("ts"), (int, float)) and since_ts <= float(e["ts"]) <= until_ts]

    challenges: dict[str, dict] = {}
    outcomes: dict[str, dict] = {}
    for e in within:
        kind = e.get("event")
        if kind in ("success", "failure"):
            source = str(e.get("source") or "unknown")
            slot = outcomes.setdefault(source, {"success": 0, "failure": 0})
            slot[kind] += 1
            if (e.get("signals") or {}).get("challenge"):
                exit_key = str(e.get("exit") or "-")
                cslot = challenges.setdefault(source, {"count": 0, "by_exit": {}})
                cslot["count"] += 1
                cslot["by_exit"][exit_key] = cslot["by_exit"].get(exit_key, 0) + 1
    challenges_out = {src: m for src, m in sorted(challenges.items(), key=lambda kv: -kv[1]["count"])}

    retired = [
        {
            "identity_seed": e.get("identity"),
            "source": e.get("source"),
            "burned_exits": e.get("burned_exits"),
            "ts": utc.utc_from_ts(float(e["ts"])).isoformat(),
        }
        for e in within
        if e.get("event") == "identity_retired" and isinstance(e.get("ts"), (int, float))
    ]

    exit_counts: dict[str, int] = {}
    for e in within:
        exit_key = e.get("exit")
        if exit_key and exit_key != "direct":
            exit_counts[str(exit_key)] = exit_counts.get(str(exit_key), 0) + 1
    top_exits = [f"{k} ({v})" for k, v in sorted(exit_counts.items(), key=lambda kv: -kv[1])[:5]]

    return {
        "period_days": period_days,
        "period_start": utc.utc_from_ts(since_ts).isoformat(),
        "period_end": utc.utc_from_ts(until_ts).isoformat(),
        "events_in_period": len(within),
        "challenges_total": sum(m["count"] for m in challenges_out.values()),
        "challenges_by_source": challenges_out,
        "identities_retired": retired,
        "outcomes_by_source": outcomes,
        "pool": {
            "distinct_exits_in_period": len(exit_counts),
            "top_exits": top_exits,
        },
    }


def to_markdown(report: dict) -> str:
    """O mesmo relatório em Markdown (para colar num doc/canal)."""
    lines = [
        f"# FindBus — relatório de rotação ({report['period_days']:g} dias)",
        "",
        f"Período: {report['period_start']} → {report['period_end']} "
        f"({report['events_in_period']} eventos)",
        "",
        f"## Challenges: {report['challenges_total']}",
        "",
        "| fonte | n | por saída |",
        "|---|---|---|",
    ]
    for source, m in report["challenges_by_source"].items():
        by_exit = ", ".join(f"{k}×{v}" for k, v in sorted(m["by_exit"].items(), key=lambda kv: -kv[1]))
        lines.append(f"| {source} | {m['count']} | {by_exit or '-'} |")
    if not report["challenges_by_source"]:
        lines.append("| - | 0 | - |")
    lines += ["", f"## Identidades aposentadas: {len(report['identities_retired'])}", ""]
    if report["identities_retired"]:
        lines += ["| seed | fonte | saídas queimadas | quando (UTC) |", "|---|---|---|---|"]
        lines += [
            f"| {r['identity_seed']} | {r['source']} | {r['burned_exits']} | {r['ts']} |"
            for r in report["identities_retired"]
        ]
    else:
        lines.append("(nenhuma)")
    lines += ["", "## Sucessos × falhas por fonte", "",
               "| fonte | ok | falhas |", "|---|---|---|"]
    for source, m in sorted(report["outcomes_by_source"].items()):
        lines.append(f"| {source} | {m['success']} | {m['failure']} |")
    if not report["outcomes_by_source"]:
        lines.append("| - | 0 | 0 |")
    pool = report["pool"]
    lines += ["", f"## Pool no período: {pool['distinct_exits_in_period']} saídas distintas"]
    if pool["top_exits"]:
        lines.append("Mais movimentadas: " + ", ".join(pool["top_exits"]))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """CLI: ``findbus report [--weeks N] [--md]``. JSON é o padrão (máquina);
    ``--md`` sai em Markdown. Sempre 0 (relatório local)."""
    ap = argparse.ArgumentParser(
        prog="findbus report",
        description="Relatório agregado da auditoria do stealth (challenges, "
                    "identidades aposentadas, sucessos/falhas, pool).",
    )
    ap.add_argument("--weeks", type=float, default=1.0,
                   help="janela em semanas (default 1; aceito 0.5 = 3 dias)")
    ap.add_argument("--md", action="store_true", help="sai em Markdown em vez de JSON")
    parsed = ap.parse_args(argv)
    if parsed.weeks <= 0:
        ap.error("--weeks deve ser > 0")

    now = time.time()
    period_days = parsed.weeks * 7.0
    events = load_events()
    report = build_report(events, since_ts=now - period_days * 86400.0, until_ts=now,
                         period_days=period_days)
    print(to_markdown(report) if parsed.md else json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    # `python -m src.cli_report`
    raise SystemExit(main())
