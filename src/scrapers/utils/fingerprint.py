"""Shape fingerprint dos payloads das BFFs — base da sentinela de drift (T1).

Cada módulo ``*_bff.py`` exporta ``shape_fingerprint(payload)`` com a MESMA
assinatura (``dict -> str``): hash estável do shape do payload — chaves de
topo + 1 amostra de viagem (o "quartel" do shape muda se a BFF renomear um
campo ou trocar a forma de uma viagem). A sentinela (T1) consome esses
exports e compara contra a linha de base gravada.

Regras do hash:

- mesmo payload -> mesmo hash (JSON canônico: ``sort_keys``, sem
  timestamps, sem ordem de dict; deterministico entre processos);
- chave nova/ausente no topo -> hash MUDA (as chaves de topo entram no
  hash, não só os valores);
- 1 amostra de viagem incluída -> mudança de shape de trip também quebra.
"""
from __future__ import annotations

import hashlib
import json


def canonical_json(value: object) -> str:
    """JSON estável: chaves ordenadas, separadores compactos, ``str`` p/ o exótico."""
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), default=str,
    )


def shape_fingerprint(payload: dict, sample: object = None) -> str:
    """SHA-256 estável do shape: chaves de topo (ordenadas) + amostra de 1 viagem.

    ``payload`` não-dict vira ``{}`` (a sentinela trata "payload estranho"
    como shape vazio, não como exceção). ``sample=None`` sai do hash.
    """
    if not isinstance(payload, dict):
        payload = {}
    top_keys = sorted(str(key) for key in payload.keys())
    blob = canonical_json({"top_keys": top_keys, "sample": sample})
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
