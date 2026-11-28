"""Sistema anti-detecção do FindBus: saídas IP grátis + identidades sintéticas + rotação.

Camadas (todas 100% grátis, construídas do zero):
- ``exit_pool``: pool de proxies grátis colhidos, validados e pontuados (EXIT MANAGER)
- ``identity``: geração de fingerprints sintéticos consistentes (IDENTITY MANAGER)
- ``block_detector``: detecção de bloqueio por sinais + score EWMA por IP
- ``orchestrator``: cérebro — pares (saída, identidade), cooldowns, rotação
"""
from src.scrapers.stealth.orchestrator import SearchSession, StealthOrchestrator, orchestrator

__all__ = ["SearchSession", "StealthOrchestrator", "orchestrator"]
