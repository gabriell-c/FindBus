import io
import logging
import os
import shutil
import sys
from pathlib import Path

# Mensagem exibida quando o CLI é chamado sem subcomando. O fluxo interativo
# (origem/destino/data + fallback sintético) foi removido na Fase 3 do plano
# de expansão: a busca de passagens roda pela API (backend/main.py + webapp).
INTERACTIVE_MODE_REMOVED_MESSAGE = (
    "Modo interativo removido: a busca de passagens nao faz mais parte do CLI (Fase 3).\n"
    "Use a API em backend/main.py + webapp, ou os subcomandos do stealth:\n"
    "  findbus doctor   -> diagnostico do sistema anti-deteccao\n"
    "  findbus prewarm  -> pre-aquece o pool de saidas (com --force, refresh imediato)\n"
    "  findbus wipe     -> apaga o estado local (data/stealth_state/, data/browser_profile/, "
    "caches *.db, dumps *.html, logs *.log e malhas_cache.json)"
)

BASE_DIR = Path(__file__).resolve().parent.parent

# `findbus wipe` loga cada remoção (mesmo padrão de basicConfig do prewarm).
WIPE_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

# FINDBUS_LOG_LEVEL: sobrepõe o nível do log do wipe (default INFO).
# Ex.: FINDBUS_LOG_LEVEL=DEBUG findbus wipe. Valores inválidos caem p/ INFO.
DEFAULT_WIPE_LOG_LEVEL = logging.INFO


def _wipe_log_level() -> int:
    raw = os.environ.get("FINDBUS_LOG_LEVEL", "").strip().upper()
    if not raw:
        return DEFAULT_WIPE_LOG_LEVEL
    level = logging.getLevelNamesMapping().get(raw)
    if level is None:
        log.warning("FINDBUS_LOG_LEVEL=%r inválido; usando INFO", raw)
        return DEFAULT_WIPE_LOG_LEVEL
    return level


# Respostas aceitas na confirmação interativa do wipe.
_CONFIRMATION_ANSWERS = ("s", "sim", "y", "yes")

log = logging.getLogger("findbus.wipe")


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


def _default_data_dir() -> Path:
    """Pasta de dados do projeto (alvo do `findbus wipe`).

    Separado de uma constante de módulo para os testes apontarem o wipe
    para um tmp_path sem tocar os dados reais do repositório.
    """
    return BASE_DIR / "data"


def wipe_targets(data_dir: Path) -> list[Path]:
    """Caminhos que o `findbus wipe` remove: estado stealth, perfis de browser,
    caches SQLite (``data/*.db``), dumps de debug HTML (``data/*.html``),
    logs (``data/*.log``) e a malha em cache (``data/malhas_cache.json``).

    Só caminhos existentes entram na lista; o que é versionado
    (``data/cidades_brazil.json``, ``config/``) fica fora por construção.
    """
    targets: list[Path] = [
        data_dir / "stealth_state",
        data_dir / "browser_profile",
        data_dir / "malhas_cache.json",
    ]
    for pattern in ("*.db", "*.html", "*.log"):
        targets.extend(sorted(data_dir.glob(pattern)))
    return [t for t in targets if t.exists()]


def wipe_data(data_dir: Path) -> list[Path]:
    """Apaga o estado local gerado: stealth, perfis de browser, caches
    ``*.db``, dumps ``*.html``, logs ``*.log`` e ``malhas_cache.json``.

    Canal de eliminação dos direitos do titular (LGPD art. 18) — seguro para
    rodar com ``data_dir`` inexistente ou vazio (retorna []). Devolve a lista
    dos caminhos efetivamente removidos.
    """
    removed: list[Path] = []
    for target in wipe_targets(data_dir):
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        log.info("wipe: removido %s", target)
        removed.append(target)
    return removed


def _confirm_wipe(targets: list[Path]) -> bool:
    """Confirmação interativa: lista o que será apagado antes de tocar em algo.

    Sem TTY / stdin fechado (CI, pipe vazio) o input() levanta EOFError —
    trata como CANCELAMENTO (nunca assume 'sim' e apaga tudo sozinho).
    """
    print("findbus wipe vai apagar (estado local; cidades_brazil.json e config/ são mantidos):")
    for target in targets:
        kind = "pasta" if target.is_dir() else "arquivo"
        print(f"  - {target.name} ({kind})")
    try:
        answer = input("Confirma? [s/N] ").strip().lower()
    except EOFError:
        log.warning("wipe: stdin fechado (sem TTY) — confirmando exige --yes")
        return False
    return answer in _CONFIRMATION_ANSWERS


def cli_entrypoint() -> None:
    _ensure_utf8_stdout()
    # Subcomandos operacionais do stealth (não exigem origem/destino/data):
    #   findbus doctor     -> diagnóstico do sistema anti-detecção
    #   findbus prewarm    -> pré-aquece o pool de saídas (com --force, refresh imediato)
    #   findbus wipe       -> apaga o estado local (LGPD: canal de eliminação do titular)
    args = sys.argv[1:]
    if args and args[0] in ("doctor", "prewarm", "wipe"):
        cmd = args[0]
        if cmd == "doctor":
            from src.scrapers.stealth.doctor import main as doctor_main
            sys.exit(doctor_main(args[1:]))
        if cmd == "prewarm":
            force = any(a in ("--force", "-f") for a in args[1:])
            from src.scrapers.stealth.prewarm import prewarm_pool
            n = prewarm_pool(force=force)
            print(f"Prewarm: {n} saídas válidas no pool de saídas"
                  f"{' (refresh imediato)' if force else ''}")
            return
        # cmd == "wipe"
        assume_yes = any(a in ("--yes", "-y") for a in args[1:])
        data_dir = _default_data_dir()
        targets = wipe_targets(data_dir)
        if not targets:
            print("Wipe: nada para apagar — data/ não tem estado local gerado.")
            return
        if not assume_yes and not _confirm_wipe(targets):
            print("Wipe cancelado: nada foi apagado.")
            return
        # FINDBUS_LOG_LEVEL sobrepõe o nível (default INFO) — o setLevel no
        # root (e não só basicConfig, que é no-op com handlers pré-existentes)
        # garante que o valor da env seja efetivo em qualquer contexto.
        level = _wipe_log_level()
        logging.basicConfig(level=level, format=WIPE_LOG_FORMAT)
        logging.getLogger().setLevel(level)
        removed = wipe_data(data_dir)
        print(f"Wipe: {len(removed)} item(ns) removido(s). O estado volta a ser gerado "
              "automaticamente nas próximas buscas (ou use 'findbus prewarm' para aquecer o pool).")
        return

    print(INTERACTIVE_MODE_REMOVED_MESSAGE)
    sys.exit(1)


if __name__ == "__main__":
    cli_entrypoint()
