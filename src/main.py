import io
import sys

# Mensagem exibida quando o CLI é chamado sem subcomando. O fluxo interativo
# (origem/destino/data + fallback sintético) foi removido na Fase 3 do plano
# de expansão: a busca de passagens roda pela API (backend/main.py + webapp).
INTERACTIVE_MODE_REMOVED_MESSAGE = (
    "Modo interativo removido: a busca de passagens nao faz mais parte do CLI (Fase 3).\n"
    "Use a API em backend/main.py + webapp, ou os subcomandos do stealth:\n"
    "  findbus doctor   -> diagnostico do sistema anti-deteccao\n"
    "  findbus prewarm  -> pre-aquece o pool de saidas (com --force, refresh imediato)"
)


def _ensure_utf8_stdout() -> None:
    """Windows: força stdout em UTF-8 quando o console não está.

    Só roda na chamada real do CLI (não na importação do módulo, para não
    substituir o stdout capturado pelo pytest) e só quando o encoding atual
    não é UTF-8 — o novo console do Windows 10+ já é.
    """
    if (getattr(sys.stdout, "encoding", "") or "").lower().startswith("utf-8"):
        return
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is None:
        return
    sys.stdout = io.TextIOWrapper(buffer, encoding="utf-8", errors="replace")


def cli_entrypoint() -> None:
    _ensure_utf8_stdout()
    # Subcomandos operacionais do stealth (não exigem origem/destino/data):
    #   findbus doctor     -> diagnóstico do sistema anti-detecção
    #   findbus prewarm    -> pré-aquece o pool de saídas (com --force, refresh imediato)
    args = sys.argv[1:]
    if args and args[0] in ("doctor", "prewarm"):
        cmd = args[0]
        if cmd == "doctor":
            from src.scrapers.stealth.doctor import main as doctor_main
            sys.exit(doctor_main(args[1:]))
        # prewarm
        force = any(a in ("--force", "-f") for a in args[1:])
        from src.scrapers.stealth.prewarm import prewarm_pool
        n = prewarm_pool(force=force)
        print(f"Prewarm: {n} saídas válidas no pool de saídas"
              f"{' (refresh imediato)' if force else ''}")
        return

    print(INTERACTIVE_MODE_REMOVED_MESSAGE)
    sys.exit(1)


if __name__ == "__main__":
    cli_entrypoint()
