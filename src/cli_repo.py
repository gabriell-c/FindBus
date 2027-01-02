"""Singleton lazy de ``CityRepository`` para as entradas da CLI.

O catálogo (``data/cidades_brazil.json``, ~2,3 MB) era carregado UMA VEZ
POR CHAMADA — cada ``findbus watch add`` pagava ~0,6 s de load. Este módulo
expõe ``get_city_repository()``: criação só no PRIMEIRO uso do processo
(lazy), reuso depois (o MESMO instância no ``prime`` → ``watch`` →
``check`` de uma mesma execução, e entre subcomandos do dispatch de
``src/main.py``).

Padrão espelhado do ``backend/main.py:71`` (``city_repo = CityRepository()``
no import da API), com a diferença de ser LAZY: a API já paga o load no
import (servidor vive a vida toda); a CLI só deve pagar quando um
subcomando efetivamente precisa do catálogo (ex.: ``watch list`` não
resolve cidade e segue zerando o custo de import).

Reexporta ``_reset_city_repository()`` para os testes hermeticam a
instância entre suítes (o conftest de sessão não precisa conhecer o
detalhe — cada teste que precisa de reisolamento chama o reset).
"""
from __future__ import annotations

import threading

from src.core.distance import CityRepository

_repo: CityRepository | None = None
_repo_lock = threading.Lock()


def get_city_repository() -> CityRepository:
    """Devolve a instância do processo (cria no 1º uso, reusa depois)."""
    global _repo
    if _repo is None:
        with _repo_lock:
            if _repo is None:
                _repo = CityRepository()
    return _repo


def _reset_city_repository() -> None:
    """Derruba a instância para o próximo ``get_city_repository()``
    reconstruir — hook de teste (hermetic entre suítes)."""
    global _repo
    with _repo_lock:
        _repo = None
