import asyncio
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
    "Use a API em backend/main.py + webapp, ou os subcomandos de operacao:\n"
    "  findbus doctor  -> diagnostico do sistema anti-deteccao\n"
    "  findbus prewarm -> pre-aquece o pool de saidas (com --force, refresh imediato)\n"
    "  findbus prime   -> pre-estoca as top rotas no cache SQLite (data = amanha; "
    "--smart p/ rotas do historico real)\n"
    "  findbus status  -> status operacional agregado: pool, cache por fonte, fontes,\n"
    "                     alertas bff_drift e capacidade diaria estimada (--json)\n"
    "  findbus report  -> relatorio da auditoria do stealth (challenges, identidades,\n"
    "                     sucessos/falhas, pool; default 7 dias, --md p/ Markdown)\n"
    "  findbus cities  -> diff do catalogo local vs IBGE (--check; --refresh regenera)\n"
    "  findbus wipe    -> apaga o estado local (data/stealth_state/, data/browser_profile/, "
    "caches *.db, dumps *.html, logs *.log e malhas_cache.json)"
)

BASE_DIR = Path(__file__).resolve().parent.parent

# UTC-1: toda a obtenção de "data de calendário local" passa pelo relógio
# central do FindBus (src/utc) — um único ponto de monkeypatch em testes.
from src.utc import data_hoje_brt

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


# ---------------------------------------------------------------- PR-1
# `findbus prime`: pré-estoca as top rotas no cache SQLite via o MESMO
# pipeline do /api/search (backend.safe_search -> scraper.search() com cache).

# Pares (origem, destino) predefinidos — o mesmo nome que
# CityRepository.resolve() entende. Data padrão do prime: AMANHÃ.
PRIME_DEFAULT_ROUTES: tuple[tuple[str, str], ...] = (
    ("São Paulo", "Rio de Janeiro"),
    ("São Paulo", "Curitiba"),
    ("São Paulo", "Belo Horizonte"),
    ("São Paulo", "Fortaleza"),
    ("São Paulo", "Porto Alegre"),
)


def _parse_prime_routes(raw: str) -> list[tuple[str, str]]:
    """'São Paulo -> Rio de Janeiro, Curitiba -> Belo Horizonte' → [(o, d), ...].

    Pares separados por vírgula; setor '->' entre origem e destino (strip
    aplicado). Pares malformados são avisados e pulados (nunca abortam o
    restante da lista).
    """
    pairs: list[tuple[str, str]] = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "->" not in chunk:
            log.warning("prime: par inválido %r (use 'Origem -> Destino') — pulando", chunk)
            continue
        origin, _, destination = chunk.partition("->")
        pairs.append((origin.strip(), destination.strip()))
    return pairs


def _prime_run(routes: list[tuple[str, str]], travel_date, force: bool) -> int:
    """PR-1: roda o pipeline por FONTE (só a perna O->D; as pernas de hub
    continuam sendo descobertas pelo /api/search quando a busca real roda).

    Regras de cache (API pública do ScraperCache):
    - entrada FRESCA → pula a fonte (re-estocar não faria sentido: o
      scraper.search() sairia do cache, sem rede);
    - --force → purga o EXPIRADO antes e reprocessa todas as fontes; a
      entrada ainda fresca continua voltando do cache interno do scraper
      (resultado igual, sem rede), então force re-estoca de fato só o que
      está vencido/ausente;
    - trechos só entram no cache com preço válido (comportamento do pipeline).
    """
    import src.cache.sqlite_cache as cache_module

    try:
        import backend.main as backend_main
    except ImportError as exc:
        print(f"Prime: backend indisponível ({exc}). "
              "Instale o extra de API: uv sync --extra backend (ou pip install -e '.[backend]').")
        return 1

    if force:
        cache_module.cache.purge_expired()
        print("Prime: cache expirado purgado (--force) — reprocessando tudo.")

    # 16: singleton lazy do processo (src/cli_repo) — cada `findbus prime`
    # não repaga os ~0,6 s de load do catálogo de 2,3 MB.
    from src.cli_repo import get_city_repository
    repo = get_city_repository()
    enabled = backend_main.get_enabled_scrapers()
    if not enabled:
        print("Prime: nenhuma fonte habilitada em config/default_settings.yaml — nada para estocar.")
        return 1

    total_routes = len(routes)
    stored = skipped = missing = 0
    for idx, (origin_name, dest_name) in enumerate(routes, 1):
        origin = repo.resolve(origin_name)
        dest = repo.resolve(dest_name)
        print(f"Prime [{idx}/{total_routes}] {origin_name} -> {dest_name} em {travel_date.isoformat()}")
        if origin is None:
            print(f"  origem não encontrada: {origin_name!r} — rota pulada")
            missing += 1
            continue
        if dest is None:
            print(f"  destino não encontrado: {dest_name!r} — rota pulada")
            missing += 1
            continue
        for source_name, scraper in enabled:
            key = scraper._cache_key(origin, dest, travel_date)
            # BE-5/PR-1: checagem por FONTE — a PK do cache inclui source;
            # 'qualquer fonte fresca' (sources=None) deixaria as demais fontes
            # frias e o prime não cumpriria o objetivo de aquecer TODAS.
            fresh = cache_module.cache.has_fresh_entries(*key, sources=[source_name])
            if not force and fresh:
                print(f"  {source_name}: fresco no cache — pulando")
                skipped += 1
                continue
            trips = asyncio.run(backend_main.safe_search(scraper, origin, dest, travel_date))
            if trips:
                print(f"  {source_name}: {len(trips)} trecho(s) no cache" + ("" if fresh else " (estocado)"))
                stored += 1
            else:
                print(f"  {source_name}: sem trechos (falha de scrape ou sem oferta) — nada estocado")
                missing += 1

    print(
        f"Prime concluído: {stored} fonte(s) com trechos, {skipped} pulada(s) (frescas), "
        f"{missing} falha(s)/não encontrada(s). Data: {travel_date.isoformat()}."
    )
    return 0 if missing == 0 else 1


def _run_prime(args: list[str]) -> int:
    """CLI: `findbus prime [--routes 'A -> B,C -> D'] [--date YYYY-MM-DD]
    [--days N] [--smart [--top N]] [--force]`.

    - ``--smart`` (T6): rotas do histórico REAL de uso (tabela price_history
      do cache, por recência) em vez das 5 fixas; sem histórico → fallback
      p/ as fixas (aviso). ``--routes`` manual continua valendo e tem
      precedência sobre o --smart.
    - ``--days N`` (T6): semeia N datas a partir da base (default: amanhã +
      N-1 — ``--days 2`` = amanhã e depois de amanhã).
    """
    import argparse
    from datetime import date as date_cls, timedelta

    parser = argparse.ArgumentParser(
        prog="findbus prime",
        description="Pré-estoca as top rotas no cache SQLite (pipeline do /api/search).",
    )
    parser.add_argument(
        "--routes",
        help="sobrescreve a lista padrão; pares 'Origem -> Destino' separados por vírgula "
             "(ex.: 'São Paulo -> Rio de Janeiro,Curitiba -> Belo Horizonte')",
    )
    parser.add_argument("--date", help="data de viagem YYYY-MM-DD (default: amanhã)")
    parser.add_argument("--days", type=int, default=1,
                       help="quantas datas semeiar a partir da base (default 1; ex.: --days 2)")
    parser.add_argument("--smart", action="store_true",
                       help="T6: rotas do histórico de preço (price_history) em vez das fixas")
    parser.add_argument("--top", type=int, default=5,
                       help="T6: quantas rotas do histórico (--smart; default 5)")
    parser.add_argument("--force", "-f", action="store_true",
                       help="re-estoca: purga o expirado e reprocessa tudo (inclusive entradas frescas)")
    parsed = parser.parse_args(args)

    if parsed.routes:
        routes = _parse_prime_routes(parsed.routes)
        if not routes:
            log.error("prime: --routes não gerou par válido (use 'Origem -> Destino')")
            return 1
    elif parsed.smart:
        import src.cache.sqlite_cache as cache_module
        from src.cli_prime import smart_prime_routes
        routes = smart_prime_routes(cache_module.cache.db_path, top=max(1, parsed.top))
        if not routes:
            print("Prime --smart: sem histórico de preço (price_history vazia/ausente) — "
                  "caindo nas rotas fixas padrão.")
            routes = [p for p in PRIME_DEFAULT_ROUTES]
    else:
        routes = [p for p in PRIME_DEFAULT_ROUTES]

    if parsed.date:
        try:
            base_date = date_cls.fromisoformat(parsed.date)
        except ValueError:
            log.error("prime: --date inválido %r (use YYYY-MM-DD)", parsed.date)
            return 1
    else:
        # UTC-1: "amanhã" vem do relógio central (data de calendário local),
        # não do date.today() direto — dá um ponto de injeção único p/ testes.
        base_date = data_hoje_brt() + timedelta(days=1)  # padrão: amanhã

    days = max(1, parsed.days)
    travel_dates = [base_date + timedelta(days=i) for i in range(days)]
    if days > 1:
        print(f"Prime --days {days}: semeando de {travel_dates[0].isoformat()} a "
              f"{travel_dates[-1].isoformat()}")

    rc = 0
    for travel_date in travel_dates:
        rc = _prime_run(routes, travel_date, parsed.force) or rc
    return rc


# ---------------------------------------------------------------- fim PR-1


def wipe_targets(data_dir: Path) -> list[Path]:
    """Caminhos que o `findbus wipe` remove: estado stealth, perfis de browser,
    caches SQLite (``data/*.db``), sidecars WAL (``*.db-wal``/``*.db-shm`` —
    14: em journal_mode=WAL um crash pode deixar o -wal com linhas não
    checkpointed; o glob ``*.db`` sozinho não cobria), dumps de debug HTML
    (``data/*.html``), logs (``data/*.log``) e a malha em cache
    (``data/malhas_cache.json``).

    Só caminhos existentes entram na lista; o que é versionado
    (``data/cidades_brazil.json``, ``config/``) fica fora por construção.

    Inventário LGPD (N2): o glob ``data/*.db`` cobre QUALQUER banco legado
    ou órfão (ex.: ``data/search_cache.db``, artefato de 2026 sem
    referência no código) — não é preciso listar arquivos ``.db`` um a
    um; todo ``.db`` em ``data/`` é estado local do titular e sai no wipe.
    """
    targets: list[Path] = [
        data_dir / "stealth_state",
        data_dir / "browser_profile",
        data_dir / "malhas_cache.json",
    ]
    for pattern in ("*.db", "*.db-wal", "*.db-shm", "*.html", "*.log"):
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
    # Subcomandos operacionais (não exigem origem/destino/data):
    #   findbus doctor  -> diagnóstico do sistema anti-detecção
    #   findbus prewarm -> pré-aquece o pool de saídas (com --force, refresh imediato)
    #   findbus prime   -> pré-estoca as top rotas no cache SQLite (PR-1; T6: --smart/--days)
    #   findbus status  -> status operacional agregado (T5: pool/cache/fontes/alertas + T28)
    #   findbus report  -> relatório da auditoria do stealth (T26; default 7 dias, --md)
    #   findbus cities  -> diff do catálogo local vs IBGE (T27; --refresh regenera)
    #   findbus wipe    -> apaga o estado local (LGPD: canal de eliminação do titular)
    args = sys.argv[1:]
    if args and args[0] in ("doctor", "prewarm", "prime", "status", "report", "cities", "watch", "wipe"):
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
        if cmd == "prime":
            sys.exit(_run_prime(args[1:]))
        if cmd == "status":
            from src.cli_status import main as status_main
            sys.exit(status_main(args[1:]))
        if cmd == "report":
            from src.cli_report import main as report_main
            sys.exit(report_main(args[1:]))
        if cmd == "cities":
            from src.cli_cities import main as cities_main
            sys.exit(cities_main(args[1:]))
        if cmd == "watch":
            from src.cli_watch import main as watch_main
            sys.exit(watch_main(args[1:]))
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
