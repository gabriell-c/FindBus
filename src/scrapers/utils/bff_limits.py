"""Teto COMUM de timeout HTTP das BFFs — nunca diverge do orçamento do
``safe_search`` (item de onda: centralizar o teto).

O ``safe_search`` do backend dá ``settings.scraping.timeout_seconds``
(default 45s) POR TENTATIVA, e antes de a BFF rodar o pacer espera o gap
mínimo (3-8s). Se o timeout HTTP da BFF estourasse a janela da tentativa,
o ``asyncio.wait_for`` zeraria a tentativa inteira e o retry seria inútil
(a thread órfã continuaria dormindo — trade-off já documentado no pacer).

Por isso TODO timeout HTTP de BFF (busca one-shot e requests de poll) é
limitado a UM teto comum, lido do MESMO ``settings`` que o safe_search usa
(``scraping.timeout_seconds``): se o yaml mudar o orçamento, o teto das
BFFs acompanha e nunca mais diverge. A margem abaixo reserva espaço pro
pacer dentro da tentativa.

Valores:
- ``BFF_HTTP_TIMEOUT_S`` — teto de 1 chamada HTTP de BFF (segundos).
"""
from src.config import settings

# Gap mínimo do pacer (3-8s) + folga p/ a chamada não estourar a janela da
# tentativa. Reservado do orçamento antes de definir o teto.
_PACER_MARGIN_S = 15.0
# Teto duro: nunca acima do orçamento de sempre do safe_search (45s)...
_MAX_TIMEOUT_S = 45
# ...e nunca abaixo de 10s (uma BFF com timeout < 10s não entrega nada útil).
_MIN_TIMEOUT_S = 10


def _ceiling_from_budget(budget_s: int) -> int:
    """orçamento da tentativa - margem do pacer, clampado a [10, 45]."""
    raw = int(budget_s) - _PACER_MARGIN_S
    return int(min(_MAX_TIMEOUT_S, max(_MIN_TIMEOUT_S, raw)))


# Teto COMUM (única fonte): com o orçamento default de 45s sai 30s. Avaliado
# no import — o settings é carregado 1x no start da app (mesma regra de
# "lido por pedido / sem restart" dos demais consumidores).
BFF_HTTP_TIMEOUT_S = _ceiling_from_budget(int(settings.scraping.timeout_seconds))

__all__ = ["BFF_HTTP_TIMEOUT_S", "_ceiling_from_budget"]
