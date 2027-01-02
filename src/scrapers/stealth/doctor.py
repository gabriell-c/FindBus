"""``findbus stealth doctor`` — diagnóstico do sistema anti-detecção.

Um comando que responde as perguntas operacionais em vez de você abrir 5
JSONs: pool de saídas tem quantas vivas? identidade em uso está queimada?
IP direto está limpo? últimas rotações aconteceram e saíram por quê?

Uso:
    python -m src.scrapers.stealth.doctor
    python -m src.scrapers.stealth.doctor --json
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
import time

from src.config import settings
from src.scrapers.stealth.audit import audit
from src.scrapers.stealth.camoufox_fpgen import collect_browser_fallback
from src.scrapers.stealth.orchestrator import orchestrator


def collect() -> dict:
    """Monta o snapshot de diagnóstico (não abre browser, não toca rede)."""
    import time as _time

    cfg = settings.stealth
    pool = orchestrator.pool
    det = orchestrator.detector
    now_ok = True
    now = _time.time()

    exits = [e for e in pool.state.exits.values()]
    available = [e for e in exits if e.is_available(now) and e.score >= 0.5]
    blacklisted = [e for e in exits if e.blacklist_until > 0]
    cooldowns = [e for e in exits if e.cooldown_until > 0 and e.key not in blacklisted]

    # saídas "vivinhas" (score bom + não em punição)
    healthy = [e for e in available]

    suspect_exits = [k for k, v in det.suspicion.items() if v >= cfg.suspicious_threshold]
    direct_suspect = det.is_suspect("direct")

    # identidades: quantas ativas (bundle no disco) e pares em uso
    from src.scrapers.stealth.identity import IdentityManager
    im = IdentityManager()
    identities_on_disk = [p for p in glob.glob(str(im.root / "id-*.json"))]
    active_pairs = {k: v["seed"] for k, v in orchestrator._pairs.items()}

    recent = audit.tail(8)
    n_events = len(recent)

    # T1/T2: saúde das fontes — % de buscas que caíram no fallback (browser)
    # por fonte + últimos bff_drift (fonte + chaves faltantes), lidos do
    # JSONL da auditoria (mesmo padrão do collect: nada de rede/browser).
    events = audit.tail(500)
    by_source: dict[str, dict] = {}
    for e in events:
        if e.get("event") not in ("success", "failure") or not e.get("path"):
            continue
        src = str(e.get("source") or "unknown")
        counts = by_source.setdefault(src, {"bff": 0, "browser": 0, "other": 0})
        p = e.get("path")
        counts[p if p in ("bff", "browser") else "other"] += 1
    fallback_by_source: dict[str, dict] = {}
    for src, counts in by_source.items():
        total = sum(counts.values())
        fallback_by_source[src] = {
            "searches": total,
            "bff": counts["bff"],
            "browser": counts["browser"],
            "fallback_pct": round(100.0 * counts["browser"] / total, 1) if total else None,
        }
    last_drift: dict[str, dict] = {}
    drift_count = 0
    for e in events:  # tail é cronológico: o último de cada fonte vence
        if e.get("event") != "bff_drift":
            continue
        drift_count += 1
        last_drift[str(e.get("source") or "unknown")] = {
            "ts": e.get("ts"),
            "shape_hash": e.get("shape_hash"),
            "missing_keys": e.get("missing_keys") or [],
        }

    pool_ok = len(healthy) >= cfg.min_valid_pool
    if not pool_ok:
        now_ok = False

    rep = {
        "pool": {
            "total_registered": len(exits),
            "available_healthy": len(healthy),
            "min_valid_target": cfg.min_valid_pool,
            "pool_ok": pool_ok,
            "in_cooldown": len(cooldowns),
            "blacklisted": len(blacklisted),
            "best": sorted(healthy, key=lambda e: (-e.score, e.last_latency_s))[:3],
            "last_refresh_age_s": round(time.time() - pool.state.last_refresh, 1),
        },
        "identities": {
            "bundles_on_disk": len(identities_on_disk),
            "active_pairs": active_pairs,
        },
        "direct_ip": {
            "suspect": direct_suspect,
            "score": det.suspicion.get("direct", 0.0),
            "note": ("IP direto sob suspeita — pool todo indisponível ou bloqueado; "
                     "considerar VPN grátis" if direct_suspect else "IP direto dentro do limiar"),
        },
        "sources_health": {
            "fallback_by_source": fallback_by_source,
            "last_bff_drift": last_drift,
            "drift_events_in_window": drift_count,
        },
        "suspect_exits": suspect_exits,
        "recent_events": recent,
        "event_count_last_n": n_events,
        "overall_ok": now_ok,
    }
    # Caminho browser (fallback BFF -> Camoufox): estado real do fpgen/binário,
    # 100% hermetic (só lê disco — não abre browser, não toca rede). Não entra
    # no overall_ok: numa máquina sem browser instalado o pool segue operacional.
    rep["browser_fallback"] = collect_browser_fallback()
    return rep


def print_report(rep: dict) -> None:
    print("=" * 60)
    print("FindBus - stealth doctor")
    print("=" * 60)

    p = rep["pool"]
    mark = "[OK]" if p["pool_ok"] else "[!!]"
    print(f"\n{mark} POOL DE SAIDAS: {p['available_healthy']} vivas "
          f"(minimo {p['min_valid_target']}) | {p['total_registered']} registradas | "
          f"{p['in_cooldown']} em cooldown | {p['blacklisted']} na blacklist")
    for e in p["best"]:
        lat = f"{e.last_latency_s:.1f}s" if e.last_latency_s else "-"
        print(f"   - {e.key}  score={e.score:.2f} lat={lat}")

    i = rep["identities"]
    print(f"\nIDENTIDADES: {i['bundles_on_disk']} bundles no disco | "
          f"{len(i['active_pairs'])} pares (saida->seed) ativos")
    for k, v in list(i["active_pairs"].items())[:5]:
        print(f"   - {k} -> seed {v}")

    d = rep["direct_ip"]
    mark = "[!!]" if d["suspect"] else "[OK]"
    print(f"\n{mark} IP DIRETO: {'sob suspeita' if d['suspect'] else 'dentro do limiar'} "
          f"(score {d['score']})")

    if rep["suspect_exits"]:
        print(f"\nSaidas suspeitas: {', '.join(rep['suspect_exits'][:5])}")

    ev = rep["recent_events"]
    print(f"\nULTIMOS EVENTOS DE ROTACAO ({len(ev)}):")
    for e in ev:
        flag = "ok " if e["event"] in ("success", "pair_selected") else "!! "
        print(f"   {flag}{e['event']:<15} {str(e.get('source','-')):<10} "
              f"{str(e.get('exit') or '-'):<24} id={e.get('identity') or '-'}")

    # T1/T2: saúde das fontes — % de buscas no fallback (browser) + últimos
    # bff_drift (fonte + chaves faltantes), lidos do JSONL da auditoria.
    sh = rep.get("sources_health") or {}
    fallback = sh.get("fallback_by_source") or {}
    last_drift = sh.get("last_bff_drift") or {}
    print("\nSAUDE DAS FONTES (fallback BFF -> browser + ultimos drifts):")
    if not fallback and not last_drift:
        print("   (ainda sem eventos de busca/drift — a secao popula a partir do uso)")
    for src, m in fallback.items():
        pct = m.get("fallback_pct")
        pct_txt = f"{pct:.1f}%" if pct is not None else "-"
        print(f"   {src:<12} fallback {pct_txt} ({m.get('browser', 0)}/{m.get('searches', 0)} buscas no browser)")
    for src, d in last_drift.items():
        keys = ", ".join(d.get("missing_keys") or []) or "sem chaves faltantes"
        print(f"   bff_drift {src}: hash {str(d.get('shape_hash'))[:16]}... chaves: {keys}")

    # Caminho browser (fallback BFF -> Camoufox): estado real do fpgen/binário
    # nesta máquina (seção 100% hermetic — não abre browser, não toca rede).
    bf = rep.get("browser_fallback") or {}
    if bf:
        cf = bf.get("camoufox") or {}
        br = bf.get("browser_binary") or {}
        fp = bf.get("fpgen") or {}
        vd = fp.get("values_dat") or {}
        ok = bf.get("status") == "ok"
        mark = "[OK]" if ok else "[!!]"
        bin_txt = f"browser {br['active_version']}" if br.get("installed") else "binário de browser ausente (camoufox fetch)"
        print("\nCAMINHO BROWSER (fallback BFF -> Camoufox):")
        print(f"   {mark} {bf.get('status')} | camoufox {cf.get('version') or '?'} | {bin_txt} | "
              f"fpgen pinned={fp.get('pinned')} | values.dat: {vd.get('state') or '-'}")
        if bf.get("cause"):
            print(f"   causa: {bf['cause']}")
        if bf.get("hint"):
            print(f"   dica:  {bf['hint']}")

    print("\n" + "=" * 60)
    print(f"RESUMO: {'sistema operacional' if rep['overall_ok'] else 'POOL FRACO - rode o prewarm com refresh'}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Diagnóstico do sistema stealth")
    ap.add_argument("--json", action="store_true", help="imprime o snapshot em JSON")
    args = ap.parse_args(argv)

    rep = collect()
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
    else:
        print_report(rep)
    return 0 if rep["overall_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
