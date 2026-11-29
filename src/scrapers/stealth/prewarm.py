"""PREWARM — aquece o pool de saídas fora do caminho crítico da busca.

A 1ª busca do dia é a única que paga a colheita + validação de proxies
grátis (teto de 90s em ``ExitPool.ensure_pool``). Rodar isto antes da
busca (via CLI ou ``python -m src.scrapers.stealth.prewarm``) move o
custo para um passo explícito, e em dias seguintes a chamada é quase
instantânea (só revalidação rápida de 2-3 saídas, quando vencida a
janela de refresh).
"""
from __future__ import annotations

import argparse
import logging
import threading
import time

log = logging.getLogger(__name__)


def prewarm_pool(force: bool = False, timeout_s: float = 150.0) -> int:
    """Aquece o pool de saídas e devolve o total de saídas válidas disponíveis.

    Com ``force=False`` respeita a janela de refresh do pool — se ela ainda
    não venceu, retorna em milissegundos. O refresh roda numa thread
    demônio com timeout amigável: se exceder ``timeout_s`` o chamador não
    fica preso (o harvest termina em segundo plano) e a busca segue com as
    saídas já disponíveis. Nunca lança — falha vira log.warning e retorno
    do estado atual do pool (0 se nem o orquestrador carregou).
    """
    try:
        from src.scrapers.stealth.orchestrator import orchestrator
    except Exception as e:
        log.warning(f"Prewarm: não carregou o orquestrador ({e}) — pulando aquecimento")
        return 0

    result: list[int] = []
    errors: list[Exception] = []

    def _run() -> None:
        try:
            result.append(orchestrator.refresh_pool(force=force))
        except Exception as e:
            errors.append(e)

    t0 = time.time()
    worker = threading.Thread(target=_run, name="stealth-prewarm", daemon=True)
    worker.start()
    worker.join(timeout_s)
    if errors:
        log.warning(f"Prewarm: refresh_pool falhou ({errors[0]}) — a busca segue com o pool atual")
        return 0
    if worker.is_alive():
        n = orchestrator.pool.available_count()
        log.warning(f"Prewarm: excedeu o timeout de {timeout_s:.0f}s — {n} saídas disponíveis "
                   f"por enquanto; o refresh termina em segundo plano")
        return n
    n = result[0]
    log.info(f"Prewarm: {n} saídas válidas no pool ({time.time() - t0:.1f}s, force={force})")
    return n


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Aquece o pool de saídas do stealth antes da busca."
    )
    parser.add_argument("--force", action="store_true",
                        help="Força colheita imediata (ignora a janela de refresh do pool)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    n = prewarm_pool(force=args.force)
    print(f"Prewarm concluído: {n} saídas válidas disponíveis no pool")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
