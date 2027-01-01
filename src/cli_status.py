"""``findbus status`` (T5) — um comando que agrega o estado operacional,
SEM subir servidor e ZERO rede:

- pool do stealth (reaproveita ``doctor.collect()`` — só lê JSON local);
- frescor do cache por fonte: MAX(ts) vs TTL em ``data/scraper_cache.db``
  (leitura read-only) + contagem de entradas + idade máxima;
- fontes habilitadas + taxa de sucesso recente: MESMAS fontes de dados do
  leitor do ``GET /api/sources`` do backend (config + cache + auditoria do
  stealth), isoladas neste módulo para o comando funcionar SEM o extra
  ``backend`` (mesma postura do ``findbus doctor``);
- alertas recentes: últimos eventos ``bff_drift`` (sentinela T1);
- estimativa de capacidade diária por fonte (T28): aritmética pura da
  config (teto/hora × horas ativas — menos a janela muda e o café — e o
  teto de rotação do pool ``pair_max_uses × tamanho``), ver
  :func:`daily_capacity`.

Uso:
    findbus status
    findbus status --json
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from src.config import BASE_DIR, settings
from src import utc

_AUDIT_DIR = BASE_DIR / "data" / "stealth_state"
_AUDIT_EVENTS_PATH = _AUDIT_DIR / "rotation_events.jsonl"

# Janela da taxa recente — MESMA do leitor do /api/sources
# (backend/main.py::_success_rate_per_source; espelha, não importa).
_SUCCESS_RATE_WINDOW = 20


# ---------------------------------------------------------------- seção: pool
def _doctor_report() -> dict:
    """Snapshot do pool/identidades/alertas (reuso do doctor — zero rede)."""
    from src.scrapers.stealth.doctor import collect
    return collect()


# ---------------------------------------------------------------- seção: cache
def cache_freshness(db_path: Path | None = None, *, now: float | None = None,
                    ttl_hours: float | None = None) -> dict:
    """Frescor do cache SQLite POR FONTE — leitura read-only num connection
    próprio (o app pode ter o arquivo aberto; a API pública do cache não
    expõe agregados, mesma postura do backend/main.py::_last_success_per_source).

    - ``db_path`` None → o cache da aplicação (``data/scraper_cache.db``);
    - por fonte: ``entries`` (contagem), ``last_success`` (ISO UTC de MAX(ts)),
      ``fresh`` (MAX(ts) + TTL >= agora) e ``max_age_s`` (agora - MIN(ts), a
      idade máxima da entrada mais antiga da fonte);
    - arquivo inexistente / ilegível / sem linhas → ``per_source`` vazio
      (honesto, sem inventar estado).
    """
    if db_path is None:
        import src.cache.sqlite_cache as cache_module
        db_path = Path(cache_module.cache.db_path)
    if now is None:
        now = utc.agora_utc()
    if ttl_hours is None:
        ttl_hours = settings.scraping.cache_ttl_hours
    ttl_s = ttl_hours * 3600.0

    out: dict = {
        "db": str(db_path),
        "ttl_hours": ttl_hours,
        "total_entries": 0,
        "per_source": {},
    }
    db_path = Path(db_path)
    if not db_path.exists():
        return out
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return out
    try:
        rows = conn.execute(
            "SELECT source, COUNT(*), MAX(timestamp), MIN(timestamp) "
            "FROM cache GROUP BY source"
        ).fetchall()
    except sqlite3.Error:
        return out
    finally:
        conn.close()
    per_source: dict[str, dict] = {}
    for source, n, max_ts, min_ts in rows:
        max_ts = float(max_ts)
        min_ts = float(min_ts)
        per_source[str(source)] = {
            "entries": int(n),
            "last_success": utc.utc_from_ts(max_ts).isoformat(),
            "fresh": max_ts + ttl_s >= now,
            "max_age_s": round(now - min_ts, 1),
        }
        out["total_entries"] += int(n)
    out["per_source"] = per_source
    return out


# -------------------------------------------------- seção: fontes / sucesso
def _audit_reader(audit_path: Path | None):
    """Leitor de auditoria: None → o real do projeto; senão um em ``path``
    (testes hermetic). Construído por chamado (não singleton): o status é
    pontual e não deve reescrever estado."""
    from src.scrapers.stealth.audit import RotationAudit
    return RotationAudit() if audit_path is None else RotationAudit(path=Path(audit_path))


def source_success_rates(audit_path: Path | None = None) -> dict[str, float]:
    """Taxa de sucesso RECENTE por fonte — espelho do leitor do
    ``GET /api/sources`` (mesma fonte de dados: os últimos
    ``_SUCCESS_RATE_WINDOW`` eventos success/failure por fonte do JSONL da
    auditoria). Isolado de ``backend``: o status roda sem o extra backend.

    Sem arquivo / sem eventos → {} (honesto, igual ao endpoint)."""
    reader = _audit_reader(audit_path)
    tail_events = reader.tail(reader.max_lines)
    counts: dict[str, dict[str, int]] = {}
    for event in reversed(tail_events):
        kind = event.get("event")
        if kind not in ("success", "failure"):
            continue
        source = event.get("source")
        if not isinstance(source, str):
            continue
        slot = counts.setdefault(source, {"success": 0, "failure": 0, "seen": 0})
        if slot["seen"] >= _SUCCESS_RATE_WINDOW:
            continue
        slot["seen"] += 1
        slot[kind] += 1
    return {
        source: round(slot["success"] / (slot["success"] + slot["failure"]), 3)
        for source, slot in counts.items()
        if slot["success"] + slot["failure"]
    }


def recent_bff_drift(audit_path: Path | None = None, limit: int = 5) -> list[dict]:
    """Últimos eventos ``bff_drift`` (sentinela T1) — seção de alertas do
    status. Cronológico, os mais novos no fim; no máximo ``limit``.
    Nenhum evento → [] (honesto)."""
    reader = _audit_reader(audit_path)
    drifts = [
        {
            "ts": e.get("ts"),
            "source": e.get("source"),
            "shape_hash": e.get("shape_hash"),
            "missing_keys": e.get("missing_keys") or [],
        }
        for e in reader.tail(500)
        if e.get("event") == "bff_drift"
    ]
    return drifts[-limit:]


# ---------------------------------------------------------------- seção: T28
def _quiet_hours_window_h(scraping) -> float:
    """Duração (h) da janela muda por dia — 0 quando desligada (start == end),
    correta inclusive p/ janela que cruza a meia-noite (ex.: 22 → 4 = 6h)."""
    start, end = scraping.quiet_hours_start, scraping.quiet_hours_end
    if start == end:
        return 0.0
    return (end - start) % 24


def daily_capacity(pool_report: dict, n_enabled_sources: int, *,
                   scraping=None, stealth_cfg=None) -> dict:
    """T28: estimativa de capacidade DIÁRIA por fonte — aritmética pura da
    config + estado do pool (zero rede; é ESTIMATIVA, documentada):

    - ``rate_per_hour_eff``: o pacer permite ``min(teto/hora, ritmo com
      pausa de café)`` buscas/hora POR FONTE — o ritmo com café é
      ``coffee_break_every`` buscas a cada ciclo de
      ``(N-1)×gap_médio + pausa_média`` (gap = média dos limites humano
      3-8s; pausa = média dos limites do café);
    - ``pacer_day``: ``rate_per_hour_eff`` × horas ativas (24 − janela muda);
    - ``rotation_day`` (GLOBAL, compartilhado por todas as fontes):
      ``pool_total × pair_max_uses`` (pool_total = saídas VIVAS do doctor,
      C2 — blacklisted/expiradas não rendem busca) — usos de pares até
      queimar o pool inteiro (cada par (saída, identidade) rende
      pair_max_uses buscas; o orquestrador gera nova identidade, então o
      fator limitador é o pool VIVO — ``findbus prewarm`` o renova); a
      fatia por fonte é a divisão uniforme entre as fontes habilitadas;
    - ``capacity_day`` por fonte = ``min(pacer_day, fatia da rotação)``.
    """
    if scraping is None:
        scraping = settings.scraping
    if stealth_cfg is None:
        stealth_cfg = settings.stealth

    active_hours = 24.0 - _quiet_hours_window_h(scraping)
    burst = max(1, int(scraping.coffee_break_every))
    avg_gap_s = (scraping.human_delay_min_seconds + scraping.human_delay_max_seconds) / 2.0
    avg_break_s = (scraping.coffee_break_min_minutes + scraping.coffee_break_max_minutes) / 2.0 * 60.0
    cycle_s = (burst - 1) * avg_gap_s + avg_break_s
    rate_no_cap = burst * 3600.0 / cycle_s if cycle_s > 0 else float("inf")
    rate_per_hour = min(float(scraping.max_searches_per_hour), rate_no_cap)
    pacer_day = rate_per_hour * active_hours

    # C2: capacidade de rotação só vale p/ saídas VIVAS — total_registered
    # contava também as blacklisted/expiradas (com 4/7 fora, a estimativa
    # saía ~3.5x inflada). O doctor devolve os dois campos.
    pool_total = int(pool_report.get("pool", {}).get("available_healthy") or 0)
    rotation_day = pool_total * int(stealth_cfg.pair_max_uses)
    share = rotation_day // n_enabled_sources if n_enabled_sources else rotation_day

    cfg_names = list(type(settings.sources).model_fields)
    sources_out: dict[str, dict] = {}
    for name in cfg_names:
        src_cfg = getattr(settings.sources, name)
        enabled = bool(src_cfg.enabled)
        sources_out[name] = {
            "enabled": enabled,
            "priority": src_cfg.priority,
            "pacer_day": round(pacer_day, 1) if enabled else 0,
            "rotation_share_day": share if enabled else 0,
            "capacity_day": int(min(pacer_day, share)) if enabled else 0,
        }

    return {
        "inputs": {
            "max_searches_per_hour": scraping.max_searches_per_hour,
            "quiet_window_h": round(_quiet_hours_window_h(scraping), 1),
            "active_hours": round(active_hours, 1),
            "rate_per_hour_eff": round(rate_per_hour, 2),
            "pair_max_uses": int(stealth_cfg.pair_max_uses),
            "pool_total": pool_total,
            "n_enabled_sources": n_enabled_sources,
        },
        "rotation_capacity_day": rotation_day,
        "sources": sources_out,
    }


# ---------------------------------------------------------------- agregado
def collect_status(*, doctor_report: dict | None = None, db_path: Path | None = None,
                   audit_path: Path | None = None, now: float | None = None) -> dict:
    """Monta o status agregado (T5 + T28). Tudo local: JSONs de estado,
    SQLite read-only e config — nenhum servidor, nenhuma rede."""
    if doctor_report is None:
        doctor_report = _doctor_report()
    cache = cache_freshness(db_path, now=now)
    rates = source_success_rates(audit_path)
    drifts = recent_bff_drift(audit_path)
    if now is None:
        now = utc.agora_utc()

    last_success = {src: m["last_success"] for src, m in cache["per_source"].items()}
    n_enabled = 0
    sources_out: list[dict] = []
    for name in type(settings.sources).model_fields:
        cfg = getattr(settings.sources, name)
        n_enabled += int(cfg.enabled)
        sources_out.append({
            "name": name,
            "enabled": bool(cfg.enabled),
            "priority": cfg.priority,
            "success_rate": rates.get(name),
            "last_success": last_success.get(name),
        })

    capacity = daily_capacity(doctor_report, n_enabled)
    drift_window = int(doctor_report.get("sources_health", {}).get("drift_events_in_window") or 0)

    # Resumo "nada novo / X mudou": só fatos derivados (pool, cache, drift, taxa).
    findings: list[str] = []
    pool = doctor_report.get("pool", {})
    if not pool.get("pool_ok", True):
        findings.append(
            f"pool fraco: {pool.get('available_healthy')} < minimo {pool.get('min_valid_target')} — rode 'findbus prewarm'"
        )
    for src, m in cache["per_source"].items():
        if not m["fresh"]:
            age_h = round(m["max_age_s"] / 3600.0, 1)
            findings.append(f"cache de {src} expirado (entrada mais antiga com {age_h}h — TTL {cache['ttl_hours']}h)")
    low = {s: r for s, r in rates.items() if r < 0.5}
    for src in sorted(low):
        findings.append(f"success_rate de {src} abaixo de 50% ({round(100 * low[src])}%)")
    if drift_window > 0:
        nomes = ", ".join(sorted({str(d.get("source") or "?") for d in drifts})) or "fontes da janela"
        findings.append(f"{drift_window} evento(s) bff_drift na janela de auditoria ({nomes}) — shape das BFFs mudou?")

    summary = "nada novo" if not findings else (
        f"{len(findings)} item(ns) mudou/precisa de atenção: " + "; ".join(findings)
    )
    return {
        "generated_at": utc.utc_from_ts(now).isoformat(),
        "stealth": doctor_report,
        "cache": cache,
        "sources": sources_out,
        "alerts": {"recent_bff_drift": drifts, "drift_events_in_window": drift_window},
        "capacity_day": capacity,
        "summary": summary,
        "findings": findings,
    }


# ---------------------------------------------------------------- saída
def print_report(rep: dict) -> None:
    print("=" * 62)
    print("FindBus - status operacional (sem servidor, sem rede)")
    print("=" * 62)

    pool = (rep.get("stealth") or {}).get("pool", {})
    mark = "[OK]" if pool.get("pool_ok") else "[!!]"
    print(f"\n{mark} POOL: {pool.get('available_healthy')} vivas "
          f"(minimo {pool.get('min_valid_target')}) | {pool.get('total_registered')} registradas | "
          f"{pool.get('in_cooldown')} em cooldown | {pool.get('blacklisted')} na blacklist")

    cache = rep["cache"]
    print(f"\nCACHE (TTL {cache['ttl_hours']}h, {cache['total_entries']} entrada(s)):")
    if not cache["per_source"]:
        print("   (sem cache local — primeira busca ou wipe recente)")
    for src in sorted(cache["per_source"]):
        m = cache["per_source"][src]
        fmark = "[OK]" if m["fresh"] else "[!!]"
        age_h = round(m["max_age_s"] / 3600.0, 1)
        print(f"   {fmark} {src:<14} {m['entries']} entrada(s) | ultima: {m['last_success']} | "
              f"idade max {age_h}h | {'fresca' if m['fresh'] else 'EXPIRADA'}")

    print("\nFONTES (config + taxa recente da auditoria + ultima no cache):")
    for row in rep["sources"]:
        cfg_m = "[on]" if row["enabled"] else "[off]"
        rate = row["success_rate"]
        rate_txt = f"{round(100 * rate)}%" if rate is not None else "-"
        last = row["last_success"] or "-"
        print(f"   {cfg_m} p{row['priority']} {row['name']:<14} success {rate_txt:<5} | ultima: {last}")

    alerts = rep["alerts"]
    print(f"\nALERTAS: {alerts['drift_events_in_window']} bff_drift na janela da auditoria")
    for d in alerts["recent_bff_drift"]:
        keys = ", ".join(d.get("missing_keys") or []) or "sem chaves faltantes"
        print(f"   bff_drift {d.get('source')}: {str(d.get('shape_hash'))[:16]}... — {keys}")

    cap = rep["capacity_day"]
    inp = cap["inputs"]
    print(f"\nCAPACIDADE DIARIA (T28, estimativa: teto {inp['max_searches_per_hour']}/h por fonte, "
          f"{inp['active_hours']}h ativas/janela muda {inp['quiet_window_h']}h, café incluso; "
          f"rotação pool {inp['pool_total']} x {inp['pair_max_uses']} usos)")
    for name, m in cap["sources"].items():
        if not m["enabled"]:
            continue
        print(f"   {name:<14} pacer {m['pacer_day']}/d | rotação {m['rotation_share_day']}/d | "
              f"capacidade ~{m['capacity_day']}/d")

    print("\n" + "=" * 62)
    print(f"RESUMO: {rep['summary']}")


def main(argv: list[str] | None = None) -> int:
    """CLI: ``findbus status [--json]``. Sempre 0 (relatório; o que "trava"
    o sistema é o doctor, não o status)."""
    ap = argparse.ArgumentParser(
        prog="findbus status",
        description="Status operacional agregado: pool, cache por fonte, fontes + "
                    "taxa de sucesso, alertas bff_drift e capacidade diária (T28).",
    )
    ap.add_argument("--json", action="store_true",
                   help="imprime o snapshot em JSON (p/ automação)")
    args = ap.parse_args(argv)

    rep = collect_status()
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
    else:
        print_report(rep)
    return 0


if __name__ == "__main__":
    # `python -m src.cli_status [--json]`
    raise SystemExit(main())
