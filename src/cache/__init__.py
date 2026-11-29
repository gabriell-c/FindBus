"""Pacote de cache: expõe o singleton ``cache`` (ScraperCache global).

Importado de ``.sqlite_cache`` para que ``from src.cache import cache``
continue funcionando; é um re-export proposital (não é import não usado).
"""
from .sqlite_cache import cache

__all__ = ["cache"]
