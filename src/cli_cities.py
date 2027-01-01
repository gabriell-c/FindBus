"""``findbus cities --check`` (T27) — diff do catálogo local vs IBGE.

Compara ``data/cidades_brazil.json`` contra a lista atual de municípios do
IBGE (``https://servicodados.ibge.gov.br/api/v1/localidades/municipios``) e
relata, por categoria: sumidos do IBGE / novos no IBGE / renomeados /
UF trocada / ``ibge_id`` ausente / coordenadas ausentes.

Regras da onda:
- ``--check`` roda por padrão e NUNCA toca no JSON (só lê);
- ``--refresh`` é EXPLÍCITO: regenera o catálogo rodando o script já
  existente ``backend/scripts/fetch_cities.py`` (IBGE + malhas cache +
  Nominatim; rede real, processo próprio — nada de fetch novo duplicado);
- fetch do diff reusa o MESMO código do script via importlib por caminho
  (``backend/scripts/`` não é pacote importável) — o módulo só é carregado
  quando o fetch de fato acontece;
- hermetic: o diff é puro (lista local + payload IBGE injetáveis) — os
  testes apontam o fetch p/ fixture, zero rede.

Uso:
    findbus cities --check [--json]
    findbus cities --refresh
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import unicodedata
from pathlib import Path

from src.config import BASE_DIR

DATA_PATH = BASE_DIR / "data" / "cidades_brazil.json"
REFRESH_SCRIPT = BASE_DIR / "backend" / "scripts" / "fetch_cities.py"
#: Teto de exemplos impressos por categoria (o JSON --json traz tudo).
_MAX_EXAMPLES = 25


def _norm_name(name) -> str:
    """Nome comparável: minúsculas, sem acentos, espaços colapsados.

    O IBGE devolve "ALTA FLORESTA D'OESTE"; o catálogo local guarda
    "Alta Floresta D'Oeste" — a comparação precisa ser insensível a
    caixa/acentuação."""
    text = unicodedata.normalize("NFD", str(name or "").lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return " ".join(text.split())


def _ibge_uf(muni: dict) -> str:
    """Sigla de UF de um município do IBGE (caminhos da API v1:
    microrregião → mesorregião → UF, com fallback na cadeia regiao-*
    que o próprio script de fetch já usa)."""
    nested = (muni.get("microrregiao") or {}).get("mesorregiao") or {}
    uf = (nested.get("UF") or {}).get("sigla")
    if uf:
        return str(uf)
    nested2 = (muni.get("regiao-imediata") or {}).get("regiao-intermediaria") or {}
    return str((nested2.get("UF") or {}).get("sigla") or "")


def diff_cities(local: list[dict], ibge: list[dict]) -> dict:
    """Diff puro: catálogo local × payload do IBGE (mesma forma do
    ``fetch_cities.fetch_ibge_municipios``). Tudo por ``ibge_id``; nomes/UF
    insensíveis a caixa e acento (ver :func:`_norm_name`)."""
    local_by_id = {str(c.get("ibge_id")): c for c in local if c.get("ibge_id")}
    ibge_by_id = {str(m.get("id")): m for m in ibge if m.get("id") is not None}

    missing_in_local = [
        {"ibge_id": ibge_id, "name": muni.get("nome"), "uf": _ibge_uf(muni)}
        for ibge_id, muni in sorted(ibge_by_id.items())
        if ibge_id not in local_by_id
    ]
    extra_in_local = [
        {"ibge_id": ibge_id, "name": c.get("name"), "uf": c.get("state")}
        for ibge_id, c in sorted(local_by_id.items())
        if ibge_id not in ibge_by_id
    ]
    renamed = []
    uf_changed = []
    for ibge_id, c in local_by_id.items():
        muni = ibge_by_id.get(ibge_id)
        if muni is None:
            continue
        if _norm_name(c.get("name")) != _norm_name(muni.get("nome")):
            renamed.append({"ibge_id": ibge_id, "local": c.get("name"), "ibge": muni.get("nome")})
        if str(c.get("state") or "").upper() != _ibge_uf(muni).upper():
            uf_changed.append({"ibge_id": ibge_id, "local": c.get("state"), "ibge": _ibge_uf(muni)})

    missing_ibge_id = [c.get("name") for c in local if not c.get("ibge_id")]
    missing_coords = [
        c.get("name") for c in local
        if c.get("ibge_id") and (c.get("lat") is None or c.get("lon") is None)
    ]

    return {
        "local_total": len(local),
        "ibge_total": len(ibge),
        "missing_in_local": missing_in_local,
        "extra_in_local": extra_in_local,
        "renamed": renamed,
        "uf_changed": uf_changed,
        "missing_ibge_id": missing_ibge_id,
        "missing_coords": missing_coords,
    }


def _load_local(data_path: Path) -> list[dict]:
    with open(Path(data_path), encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise ValueError(f"{data_path}: esperado lista de cidades")
    return data


def _fetch_ibge_municipios() -> list[dict]:
    """Fetch do IBGE REUSANDO o código do ``backend/scripts/fetch_cities.py``
    (mesma chamada, mesmo gzip/retries — não duplica a lógica). O script não
    é pacote importável (sem ``__init__.py``), então carrega por caminho;
    só é importado quando o check de fato precisa de rede."""
    if not REFRESH_SCRIPT.exists():
        raise FileNotFoundError(f"script de fetch ausente: {REFRESH_SCRIPT}")
    spec = importlib.util.spec_from_file_location("findbus_fetch_cities", REFRESH_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.fetch_ibge_municipios()


def _run_refresh(python_exe: str, script: Path) -> int:
    """Regenera o catálogo com o script existente (rede real: IBGE +
    malhas cache em data/). Processo próprio, código de saída repassado."""
    print(f"Cities --refresh: rodando {script.name} (IBGE + malhas + Nominatim; "
          "pode demorar na primeira vez — a partir dela usa data/malhas_cache.json).")
    result = subprocess.run([python_exe, str(script)])
    return result.returncode


def _print_report(diff: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(diff, ensure_ascii=False, indent=2))
        return
    print(f"Cities: {diff['local_total']} locais × {diff['ibge_total']} IBGE")

    def section(title: str, rows: list) -> None:
        print(f"  {title}: {len(rows)}")
        for row in rows[:_MAX_EXAMPLES]:
            if isinstance(row, dict):
                print(f"    - {row.get('ibge_id')}: {row.get('local') or row.get('name')} "
                      f"-> {row.get('ibge') or row.get('uf') or ''}".strip())
            else:
                print(f"    - {row}")

    section("novos no IBGE (faltando no local)", diff["missing_in_local"])
    section("sumiram do IBGE (excesso local)", diff["extra_in_local"])
    section("renomeados (mesmo id, nome diferente)", diff["renamed"])
    section("UF trocada (mesmo id, sigla diferente)", diff["uf_changed"])
    section("ibge_id ausente no local", diff["missing_ibge_id"])
    section("coordenadas ausentes no local", diff["missing_coords"])
    if len(diff["missing_in_local"]) > _MAX_EXAMPLES or len(diff["extra_in_local"]) > _MAX_EXAMPLES:
        print(f"  (exibições limitadas a {_MAX_EXAMPLES} por categoria — use --json p/ tudo)")


def main(argv: list[str] | None = None, *, data_path: Path | None = None,
         fetch_fn=None, run_refresh_fn=None) -> int:
    """CLI: ``findbus cities --check [--json]`` | ``findbus cities --refresh``.

    ``fetch_fn``/``run_refresh_fn`` injetáveis p/ testes hermetic. Check
    sempre termina 0 (relatório); refresh repassa o código do script."""
    ap = argparse.ArgumentParser(
        prog="findbus cities",
        description="Diff do catálogo local (data/cidades_brazil.json) vs IBGE; "
                    "--refresh regenera o JSON com o script existente.",
    )
    ap.add_argument("--check", action="store_true", default=True,
                   help="diff local × IBGE (default quando --refresh não é pedido)")
    ap.add_argument("--json", action="store_true", help="diff completo em JSON")
    ap.add_argument("--refresh", action="store_true",
                   help="regenera o JSON rodando backend/scripts/fetch_cities.py")
    parsed = ap.parse_args(argv)

    if parsed.refresh:
        runner = run_refresh_fn or _run_refresh
        return int(runner(sys.executable, REFRESH_SCRIPT))

    path = Path(data_path) if data_path else DATA_PATH
    local = _load_local(path)
    fetcher = fetch_fn or _fetch_ibge_municipios
    try:
        ibge = fetcher()
    except (OSError, RuntimeError) as exc:
        print(f"Cities --check: IBGE indisponível ({exc}) — nada a diffar offline.")
        return 1
    diff = diff_cities(local, ibge)
    _print_report(diff, parsed.json)
    return 0


if __name__ == "__main__":
    # `python -m src.cli_cities [--check|--refresh]`
    raise SystemExit(main())
