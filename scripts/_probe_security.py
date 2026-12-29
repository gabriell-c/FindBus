"""Probe de segurança local: input validation da API (não é teste permanente)."""
import json
import urllib.error
import urllib.request


def post(payload, label):
    req = urllib.request.Request(
        "http://127.0.0.1:8000/api/search",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            out = r.read().decode()[:140]
            print(f"{label}: HTTP {r.status} -> {out}")
    except urllib.error.HTTPError as e:
        print(f"{label}: HTTP {e.code} -> {e.read().decode()[:140]}")
    except Exception as e:
        print(f"{label}: {type(e).__name__}: {str(e)[:80]}")


post({"origin": "São Paulo", "destination": "Curitiba", "date": "99/99/9999"}, "data inválida")
post({"origin": "São Paulo", "destination": "Curitiba", "date": "xxxx"}, "data não-ISO")
post({"origin": "", "destination": "", "date": "2026-12-29"}, "campos vazios")
post({"origin": 'São Paulo"script', "destination": "Curitiba", "date": "2026-12-29"}, "injeção no nome")
post({"origin": "São Paulo", "destination": "Curitiba", "date": "2026-12-29", "pageSize": 999999}, "pageSize > teto")
