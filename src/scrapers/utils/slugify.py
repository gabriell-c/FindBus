"""Utility functions for slug generation."""
import unicodedata


def slugify_city(name: str) -> str:
    """Convert city name to URL-safe slug (removes accents).

    Examples:
        'São Paulo' -> 'sao-paulo'
        'Ribeirão Preto' -> 'ribeirao-preto'
        'Curitiba' -> 'curitiba'
    """
    normalized = unicodedata.normalize('NFD', name)
    ascii_name = ''.join(c for c in normalized if unicodedata.category(c) != 'Mn')
    return ascii_name.lower().strip().replace(' ', '-')
