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

Item 18 (fábrica da sentinela): o boilerplate ``shape_fingerprint`` +
``bff_missing_keys`` (~140 linhas duplicadas nos 7 módulos BFF) virou
fábrica — ``make_shape_fingerprint`` / ``make_bff_missing_keys`` recebem o
extrator de amostra local (específico do shape da fonte) e a tabela de
chaves esperadas; o módulo monta as duas funções com 1 linha cada. O hash
emitido p/ o MESMO payload NÃO muda (mesmo extrator -> mesmo hash).
``busbud_bff.py`` segue o padrão de reexport: reexporta as funções do
``buson_bff`` (mesma plataforma napi v3, shape idêntico).
"""
from __future__ import annotations

import hashlib
import json
from typing import Callable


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


def first_dict_sample(data: dict | None, key: str) -> dict | None:
    """Amostra genérica: 1º dict da lista de topo ``data[key]``.

    É o shape que a maioria das BFFs compartilha (``trips``/``servicos``/
    ``itens`` — 1º elemento do array). BFFs com amostra mais específica
    (resultados aninhados do FlixBus, searchItems do BlaBlaCar) mantêm o
    extrator local e só delegam o hash/missing_keys pras fábricas.
    """
    for item in (data or {}).get(key) or []:
        if isinstance(item, dict):
            return item
    return None


def make_shape_fingerprint(sample: Callable[[dict], object | None]) -> Callable[[dict], str]:
    """Fábrica do lado "hash" da sentinela (T1/item 18).

    ``sample`` é o extrator do módulo (1 viagem/serviço/resultado por
    payload). O módulo aplica: ``shape_fingerprint =
    make_shape_fingerprint(_first_trip_sample)`` — a assinatura exportada
    continua ``dict -> str`` e o hash emitido p/ o MESMO payload é o MESMO
    (o mesmo ``shape_fingerprint(payload, sample(payload))`` de sempre).
    """
    def _module_shape_fingerprint(payload: dict) -> str:
        return shape_fingerprint(payload, sample(payload))

    _module_shape_fingerprint.__doc__ = "Hash estável do shape (sentinela de drift T1)."
    _module_shape_fingerprint.__name__ = "shape_fingerprint"
    return _module_shape_fingerprint


def make_bff_missing_keys(expected_top_keys: tuple[str, ...]) -> Callable[[dict], list[str]]:
    """Fábrica do lado "missing_keys" da sentinela (T1/item 18).

    Payload não-dict → TODAS as chaves esperadas; dict → as chaves de topo
    esperadas que faltam. O módulo aplica: ``bff_missing_keys =
    make_bff_missing_keys(_EXPECTED_TOP_KEYS)`` — mesma assinatura
    (``dict -> list[str]``) e MESMO resultado da versão manual anterior.
    """
    def _module_bff_missing_keys(payload: dict) -> list[str]:
        if not isinstance(payload, dict):
            return list(expected_top_keys)
        return [k for k in expected_top_keys if k not in payload]

    _module_bff_missing_keys.__doc__ = "T1: chaves de topo esperadas ausentes no payload."
    _module_bff_missing_keys.__name__ = "bff_missing_keys"
    return _module_bff_missing_keys
