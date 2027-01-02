"""T11 (metade CLI): ``findbus watch`` — alertas de preço das rotas locais.

Completa a metade API que saiu na onda T11 (GET/POST/DELETE ``/api/watches``
+ tabela ``watches`` no MESMO SQLite do cache, com ``price_history`` — os
dois cobertos pelo ``findbus wipe``):

  findbus watch add ORIGEM DESTINO DATA --below 150
      cria/atualiza um watch (triplo origem/destino/data é único;
      teto de 10 vigias);
  findbus watch list [--json]
      mostra os watches + último preço conhecido + disparou/não;
  findbus watch check [ID...] [--refresh] [--json]
      compara o último preço REGISTRADO com o limiar (exit 1 = algum
      disparou — cron-friendly); ``--refresh`` re-roda a busca cache-first
      (mesmo pipeline do ``findbus prime``; exige o extra backend) antes
      de comparar;
  findbus watch remove ID
      remove o watch.

``add``/``list``/``check`` (sem refresh)/``remove`` usam o cache SQLite
direto — sem servidor. As chaves de cidade seguem a MESMA regra do
``backend.main._price_history_city_key`` (``slug_clickbus`` quando existe,
senão o nome) para o watch achar as linhas de ``price_history``.

Hermetic: tudo recebe o cache/relógio injetáveis (testes apontam
``tmp_path``); zero rede fora do ``--refresh`` (que é o pipeline real do
prime, documentado).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date, datetime, UTC

from src.cache.sqlite_cache import WatchCapExceeded
from src.utc import agora_utc

#: Teto de vigias (MESMO teto do endpoint /api/watches — política única).
WATCHES_MAX = 10

#: Códigos de saída: 0 ok/nenhum disparo; 1 = check com disparo; 2 = uso.
EXIT_TRIGGERED = 1
EXIT_USAGE = 2


def _city_key(city, fallback_name: str) -> str:
    """Chave canônica de cidade p/ a tabela (mesma regra do
    ``backend.main._price_history_city_key`` — reexportada aqui p/ a CLI
    não depender do extra backend)."""
    if city is not None:
        return getattr(city, "slug_clickbus", None) or city.name
    return fallback_name


def _resolve_city(name: str):
    # 16: singleton lazy do processo (src/cli_repo) — cada `watch add`
    # não repaga os ~0,6 s de load do catálogo de 2,3 MB.
    from src.cli_repo import get_city_repository

    return get_city_repository().resolve(name)


def _cache():
    import src.cache.sqlite_cache as cache_module

    return cache_module.cache


def _watches_with_price(cache) -> list[dict]:
    """Watches + último preço conhecido + ``triggered`` (mesma semântica do
    GET /api/watches: min_price da linha MAIS RECENTE de price_history)."""
    out: list[dict] = []
    for row in cache.list_watches():
        last = cache.last_price_for(row["origin"], row["destination"], row["travel_date"])
        out.append({
            **row,
            "created_at": datetime.fromtimestamp(row["created_at"], tz=UTC).isoformat(),
            "last_known_price_brl": last,
            "triggered": (last < row["below_brl"]) if last is not None else None,
        })
    return out


# ---------------------------------------------------------------- subcomandos

def _cmd_add(args: argparse.Namespace) -> int:
    cache = _cache()
    try:
        travel_date = date.fromisoformat(args.date)
    except ValueError:
        print(f"watch add: data inválida {args.date!r} (use YYYY-MM-DD)")
        return EXIT_USAGE
    if args.below <= 0:
        print("watch add: --below deve ser > 0 (R$)")
        return EXIT_USAGE

    origin = _resolve_city(args.origin)
    destination = _resolve_city(args.destination)
    if origin is None or destination is None:
        missing = [n for n, c in ((args.origin, origin), (args.destination, destination)) if c is None]
        print(f"watch add: cidade fora do catálogo: {', '.join(missing)!r} "
              "(veja data/cidades_brazil.json)")
        return EXIT_USAGE

    origin_key = _city_key(origin, args.origin)
    dest_key = _city_key(destination, args.destination)
    date_str = travel_date.isoformat()
    try:
        watch_id, was_insert = cache.upsert_watch(
            origin=origin_key, destination=dest_key, travel_date=date_str,
            below_brl=float(args.below), created_at=agora_utc(),
            max_watches=WATCHES_MAX,
        )
    except WatchCapExceeded:
        # N3: o teto é garantido ATOMICAMENTE no upsert (o pre-check acima é
        # só fast-path — dois `add` concorrentes não estouram o teto).
        print(f"watch add: teto de {WATCHES_MAX} vigias atingido — remova um antes "
              f"(findbus watch remove <id>).")
        return EXIT_USAGE
    verb = "criado" if was_insert else "atualizado"
    print(f"Watch {verb} (id {watch_id}): {origin.name} -> {destination.name} em "
          f"{date_str} abaixo de R$ {args.below:.2f}")
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    rows = _watches_with_price(_cache())
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("Nenhum watch — crie com: findbus watch add ORIGEM DESTINO DATA --below 150")
        return 0
    for row in rows:
        last = row["last_known_price_brl"]
        last_txt = f"R$ {last:.2f}" if last is not None else "sem preço registrado"
        triggered = {True: "DISPAROU", False: "não disparou", None: "—"}[row["triggered"]]
        print(f"[{row['id']}] {row['origin']} -> {row['destination']} em {row['travel_date']}"
              f" | teto R$ {row['below_brl']:.2f} | último: {last_txt} | {triggered}")
    return 0


def _refresh_triple(cache, origin_key: str, dest_key: str, date_str: str) -> bool:
    """--refresh: re-rode a busca cache-first do triplo e registe price_history
    (mesmo pipeline do ``findbus prime`` — exige o extra backend).

    Devolve False quando a rota não resolve no catálogo (fail-soft: os
    demais watches seguem)."""
    try:
        import backend.main as backend_main
    except ImportError as exc:
        print(f"watch check --refresh: backend indisponível ({exc}). "
              "Instale o extra de API: uv sync --extra backend (ou pip install -e '.[backend]').")
        return False

    from src.cli_repo import get_city_repository
    repo = get_city_repository()
    origin = repo.resolve(origin_key)
    destination = repo.resolve(dest_key)
    # A chave pode ser o slug canônico ("sao-paulo-sp") quando a cidade não
    # resolve pelo nome — mesmo índice de slugs do cli_prime (T6).
    if origin is None or destination is None:
        slug_index: dict[str, object] = {}
        for city in repo.cities:
            for field in type(city).model_fields:
                if not field.startswith("slug_"):
                    continue
                slug = getattr(city, field, None)
                if slug:
                    slug_index.setdefault(slug, city)
        origin = origin or slug_index.get(origin_key)
        destination = destination or slug_index.get(dest_key)
    if origin is None or destination is None:
        print(f"  refresh: rota não resolvida no catálogo ({origin_key!r} -> {dest_key!r}) — pulada")
        return False

    travel_date = date.fromisoformat(date_str)
    print(f"watch check: reprocessando {origin_key} -> {dest_key} em {date_str} (cache-first)")
    for source_name, scraper in backend_main.get_enabled_scrapers():
        key = scraper._cache_key(origin, destination, travel_date)
        fresh = cache.has_fresh_entries(*key, sources=[source_name])
        if fresh:
            print(f"  {source_name}: fresco no cache — pulado")
            continue
        asyncio.run(backend_main.safe_search(scraper, origin, destination, travel_date))
    return True


def _cmd_check(args: argparse.Namespace) -> int:
    cache = _cache()
    all_rows = _watches_with_price(cache)

    if args.id:
        wanted = {int(i) for i in args.id}
        rows = [r for r in all_rows if r["id"] in wanted]
        unknown = wanted - {r["id"] for r in rows}
        if unknown:
            print(f"watch check: id(s) inexistente(s): {sorted(unknown)}")
            return EXIT_USAGE
    else:
        rows = all_rows
        if not rows:
            print("Nenhum watch — crie com: findbus watch add ORIGEM DESTINO DATA --below 150")
            return 0

    if args.refresh:
        seen: set[tuple[str, str, str]] = set()
        for row in rows:
            triple = (row["origin"], row["destination"], row["travel_date"])
            if triple in seen:
                continue
            seen.add(triple)
            _refresh_triple(cache, *triple)
        # preços atualizados p/ a comparação:
        by_id = {r["id"]: r for r in _watches_with_price(cache)}
        rows = [by_id[r["id"]] for r in rows]

    triggered = 0
    for row in rows:
        last = row["last_known_price_brl"]
        state = "DISPAROU" if row["triggered"] else ("aguardando preço" if last is None else "não disparou")
        if row["triggered"]:
            triggered += 1
        last_txt = f"R$ {last:.2f}" if last is not None else "n/d"
        print(f"[{row['id']}] {row['origin']} -> {row['destination']} em {row['travel_date']}"
              f" | teto R$ {row['below_brl']:.2f} | último: {last_txt} | {state}")
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    print(f"watch check: {triggered}/{len(rows)} disparou(s)")
    return EXIT_TRIGGERED if triggered else 0


def _cmd_remove(args: argparse.Namespace) -> int:
    if _cache().delete_watch(args.id):
        print(f"Watch {args.id} removido")
        return 0
    print(f"watch remove: id {args.id} não existe")
    return EXIT_USAGE


# ---------------------------------------------------------------- entrypoint

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="findbus watch",
                                    description="Alertas de preço das rotas locais (T11).")
    sub = parser.add_subparsers(dest="action", required=True)

    p_add = sub.add_parser("add", help="cria/atualiza um watch de preço")
    p_add.add_argument("origin")
    p_add.add_argument("destination")
    p_add.add_argument("date", help="data de viagem YYYY-MM-DD")
    p_add.add_argument("--below", type=float, required=True, help="limiar em R$ (dispara quando cair abaixo)")
    p_add.set_defaults(func=_cmd_add)

    p_list = sub.add_parser("list", help="lista os watches + último preço conhecido")
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=_cmd_list)

    p_check = sub.add_parser("check", help="compara último preço registrado c/ o limiar (exit 1 = disparou)")
    p_check.add_argument("id", nargs="*", help="só os ids informados (default: todos)")
    p_check.add_argument("--refresh", action="store_true",
                         help="re-roda a busca cache-first antes de comparar (mesmo pipeline do prime; extra backend)")
    p_check.add_argument("--json", action="store_true")
    p_check.set_defaults(func=_cmd_check)

    p_rm = sub.add_parser("remove", help="remove o watch por id")
    p_rm.add_argument("id", type=int)
    p_rm.set_defaults(func=_cmd_remove)

    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    return int(args.func(args) or 0)
