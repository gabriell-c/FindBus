"""Remove duplicados exatos (nome + UF) de data/cidades_brazil.json.

Idempotente: reexecutar sobre um arquivo já deduplicado não altera nada.
Nunca dedup por nome só — a mesma cidade em UFs diferentes é legítima
(ex.: "São José" em SP e SC).

Regra do grupo (duplicados por nome+UF):
- Ganha o primeiro registro com population preenchida (maior population
  em caso de empate); sem nenhum preenchido, ganha o primeiro na ordem
  do arquivo.
- A ordem dos registros restantes é preservada; só se apaga a linha
  perdedora de cada grupo duplicado.

Uso:
    uv run python scripts/dedup_cities.py          # dedup + reescreve o JSON
    uv run python scripts/dedup_cities.py --check  # só relata (exit 1 se houver)
"""
import json
import sys
from pathlib import Path

CITIES_PATH = Path(__file__).resolve().parent.parent / "data" / "cidades_brazil.json"


def _group_key(record: dict) -> tuple[str, str]:
    """Chave de duplicidade: nome case-insensitivo + UF. Nome vazio → sem dedup."""
    name = str(record.get("name", "")).strip().lower()
    state = str(record.get("state", "")).strip().upper()
    return (name, state)


def _pick_winner(group: list[tuple[int, dict]]) -> tuple[int, dict]:
    """Escolhe o registro do grupo a manter (índice original, registro)."""
    filled = [(idx, rec) for idx, rec in group if rec.get("population") is not None]
    candidates = filled or group
    # max() com empate devolve a primeira ocorrência — ordem do arquivo preservada
    return max(candidates, key=lambda pair: pair[1].get("population") or 0)


def dedup_cities(records: list[dict]) -> tuple[list[dict], list[dict]]:
    """Remove exatos duplicados por (nome, UF). Retorna (mantidos, removidos)."""
    groups: dict[tuple[str, str], list[tuple[int, dict]]] = {}
    for idx, record in enumerate(records):
        key = _group_key(record)
        if not key[0] or not key[1]:
            continue  # registro sem nome/UF não participa de dedup
        groups.setdefault(key, []).append((idx, record))

    losers: set[int] = set()
    for group in groups.values():
        if len(group) < 2:
            continue
        winner_idx, _ = _pick_winner(group)
        losers.update(idx for idx, _ in group if idx != winner_idx)

    kept = [record for idx, record in enumerate(records) if idx not in losers]
    removed = [records[idx] for idx in sorted(losers)]
    return kept, removed


def main(argv: list[str]) -> int:
    check_only = "--check" in argv
    records = json.loads(CITIES_PATH.read_text(encoding="utf-8"))
    kept, removed = dedup_cities(records)

    if not removed:
        print(f"[dedup_cities] {len(records)} cidades, 0 duplicados exatos — nada a fazer.")
        return 0

    print(f"[dedup_cities] {len(removed)} duplicados exatos (nome+UF) removidos: "
          f"{len(records)} -> {len(kept)} cidades.")
    for record in removed:
        print(f"  - {record.get('name')} ({record.get('state')}), "
              f"ibge_id={record.get('ibge_id')}, population={record.get('population')}")

    if check_only:
        print("[dedup_cities] --check: rodar sem --check para aplicar.")
        return 1

    CITIES_PATH.write_text(json.dumps(kept, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[dedup_cities] {CITIES_PATH.name} atualizado.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
