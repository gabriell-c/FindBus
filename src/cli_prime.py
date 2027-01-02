"""T6: ``findbus prime --smart`` — rotas derivadas do histórico REAL de uso.

O histórico de preço (tabela ``price_history`` do cache SQLite, T7) acumula
uma linha por scrape bem-sucedido, com as MESMAS chaves do cache
(``BaseScraper._cache_key``: slugs canônicos, ou o nome quando a cidade não
tem slug). ``--smart`` ordena os pares (origem, destino) por
``peso de recência`` — soma de ``2^(-idade_dias / half_life)`` por linha —
e semeia as top-N no lugar das 5 rotas fixas de ``PRIME_DEFAULT_ROUTES``
(fallback quando não há histórico, documentado no ``findbus prime``).

Zero rede: só a tabela SQLite local. Hermetic: tudo recebe caminhos/relógio
explícitos (testes apontam ``tmp_path``).
"""
from __future__ import annotations

import math
import sqlite3
import time
import unicodedata
from pathlib import Path

#: Meia-vida do peso de recência (dias): uma busca de 30 dias atrás vale
#: metade de uma de hoje.
DEFAULT_HALF_LIFE_DAYS = 30.0
#: Top-N padrão do --smart (mesma "metade" das 5 rotas fixas do PR-1).
DEFAULT_TOP = 5


def _normalize_key(text: str) -> str:
    """Chave de slug comparada em minúsculas, sem acentos (mesma família de
    normalização do CityRepository — reimplementada aqui p/ não depender de
    um privado de outro módulo)."""
    text = unicodedata.normalize("NFD", str(text).lower().strip())
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


def history_route_keys(db_path: Path, top: int = DEFAULT_TOP, *,
                       now: float | None = None,
                       half_life_days: float = DEFAULT_HALF_LIFE_DAYS) -> list[tuple[str, str, float]]:
    """Pares ``(origin, destination, score)`` do histórico de preço, mais
    usados/recientes primeiro (empate: ordem alfabética, determinístico).

    ``origin``/``destination`` são as chaves crúas da tabela (slug canônico
    ou nome — o mesmo que o cache armazena). Banco inexistente, ilegível ou
    sem linhas → ``[]`` (o chamador decide o fallback)."""
    db_path = Path(db_path)
    if not db_path.exists():
        return []
    now = time.time() if now is None else now
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return []
    try:
        rows = conn.execute("SELECT origin, destination, ts FROM price_history").fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    if not rows:
        return []

    weights: dict[tuple[str, str], float] = {}
    for origin, destination, ts in rows:
        age_days = max(0.0, (now - float(ts)) / 86400.0)
        pair = (str(origin), str(destination))
        weights[pair] = weights.get(pair, 0.0) + math.pow(0.5, age_days / half_life_days)
    ranked = sorted(weights.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))
    return [(o, d, round(score, 6)) for (o, d), score in ranked[:top]]


def smart_prime_routes(db_path: Path, top: int = DEFAULT_TOP, *, now: float | None = None,
                       half_life_days: float = DEFAULT_HALF_LIFE_DAYS, repo=None) -> list[tuple[str, str]]:
    """Rotas ``--smart`` em NOMES exibíveis: as chaves do histórico viram o
    nome da cidade quando resolvem no catálogo (``CityRepository`` — via
    alias — ou um índice próprio de slugs, porque o slug canônico
    ``slug_clickbus`` não está SEMPRE nos aliases; ex.: SP =
    "sao-paulo-sp-todos").

    Chave que não resolve em NENHUM lugar fica como está (o prime avisa
    "não encontrada" na rota — comportamento falha-suave do pipeline).
    Sem histórico → ``[]``."""
    keys = history_route_keys(db_path, top=top, now=now, half_life_days=half_life_days)
    if not keys:
        return []
    if repo is None:
        # 16: singleton lazy do processo (src/cli_repo) — não repaga o
        # load do catálogo de 2,3 MB em cada chamada.
        from src.cli_repo import get_city_repository
        repo = get_city_repository()
    slug_index: dict[str, object] = {}
    for city in repo.cities:
        for field in type(city).model_fields:
            if not field.startswith("slug_"):
                continue
            slug = getattr(city, field, None)
            if slug:
                slug_index.setdefault(_normalize_key(slug), city)

    def _display(key: str) -> str:
        city = repo.resolve(key) or slug_index.get(_normalize_key(key))
        return city.name if city is not None else key

    return [(_display(origin), _display(destination)) for origin, destination, _ in keys]
