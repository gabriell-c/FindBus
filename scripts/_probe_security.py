"""Probe de segurança local: input validation da API (não é teste permanente).

Pressupõe a API no ar em http://127.0.0.1:8000 (ver README, seção "Uso").
Uma chamada que nem chega no servidor (URLError = API fora do ar / porta
errada) é FALHA EXPLÍCITA (exit 1) — nunca "pass" silencioso: sonda com a
API desligada seria falso-verde. Qualquer resposta HTTP (inclusive erro)
prova que o servidor está respondendo.
"""
import json
import sys
import urllib.error
import urllib.request

API_URL = "http://127.0.0.1:8000/api/search"


def post(payload, label):
    """Devolve True se a API respondeu (qualquer status HTTP), False se
    a chamada nem chegou no servidor (URLError)."""
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            out = r.read().decode()[:140]
            print(f"{label}: HTTP {r.status} -> {out}")
            return True
    except urllib.error.HTTPError as e:
        print(f"{label}: HTTP {e.code} -> {e.read().decode()[:140]}")
        return True
    except urllib.error.URLError as e:
        detail = str(e.reason) if getattr(e, "reason", None) is not None else str(e)
        print(f"{label}: FALHA — API inacessível em {API_URL} ({detail[:80]})")
        return False
    except Exception as e:
        print(f"{label}: FALHA — {type(e).__name__}: {str(e)[:80]}")
        return False


CASES = [
    ({"origin": "São Paulo", "destination": "Curitiba", "date": "99/99/9999"}, "data inválida"),
    ({"origin": "São Paulo", "destination": "Curitiba", "date": "xxxx"}, "data não-ISO"),
    ({"origin": "", "destination": "", "date": "2026-12-29"}, "campos vazios"),
    ({"origin": 'São Paulo"script', "destination": "Curitiba", "date": "2026-12-29"}, "injeção no nome"),
    ({"origin": "São Paulo", "destination": "Curitiba", "date": "2026-12-29", "pageSize": 999999}, "pageSize > teto"),
]

reached = {label: post(payload, label) for payload, label in CASES}

unreached = [label for label, ok in reached.items() if not ok]
if unreached:
    print(f"\n[FAIL] {len(unreached)}/{len(CASES)} caso(s) não chegaram na API: {unreached}")
    print("       Suba a API primeiro: uv run uvicorn backend.main:app --port 8000")
    sys.exit(1)

print(f"\n[OK] API acessível — {len(CASES)} casos de input validados")
