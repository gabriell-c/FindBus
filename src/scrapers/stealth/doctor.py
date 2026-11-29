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

    pool_ok = len(healthy) >= cfg.min_valid_pool
    if not pool_ok:
        now_ok = False

    return {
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
        "suspect_exits": suspect_exits,
        "recent_events": recent,
        "event_count_last_n": n_events,
        "overall_ok": now_ok,
    }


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
