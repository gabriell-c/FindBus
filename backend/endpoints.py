"""FindBus API — rotas FastAPI (split do item 20).

As rotas /api/* que antes viviam em backend/main.py: search (POST +
streaming SSE), sources, prices (history/calendar/round-trip), watches
(CRUD), health e cities/search. O app, os middlewares (CORS + security
DE-2/T30) e a instância city_repo continuam em backend/main.py; a lógica
do pipeline vive em backend/pipeline.py.

Referências diferidas (zero mudança de comportamento): helpers de
métrica patcháveis (``_last_success_per_source``/
``_success_rate_per_source``/``_audit_metrics_per_source``), a constante
patchável ``CALENDAR_FANOUT_DEADLINE_S`` e o ``city_repo`` resolvem via o
facade ``backend.main`` em tempo de CHAMADA — a suíte patcheia
``monkeypatch.setattr(main, ...)``. Os decoradores usam ``main.app``
(main define a app ANTES de importar este módulo; ver a docstring de
backend/pipeline.py sobre o ciclo de import).

O logger mantém o nome "backend.main": as linhas de log não mudam.
"""
import asyncio
import contextlib
import logging
from datetime import date, datetime, timedelta, UTC
from typing import Any

from fastapi import HTTPException, Query
from fastapi.responses import StreamingResponse

import src.cache.sqlite_cache as cache_module
from src import utc
from src.config import settings
from src.scrapers.stealth.audit import RotationAudit

from backend.pipeline import (
    PROVIDER_NAMES,
    ROUND_TRIP_WINDOW_DAYS,
    WATCHES_MAX,
    SearchRequest,
    WatchRequest,
    _api_sources_summary,
    _build_search_response,
    _fanout_day_searches,
    _min_route_price,
    _price_history_city_key,
    _resolve_cities_or_404,
    _sse_frame,
    _sse_start_payload,
)

# Facade do item 20: ver docstring do backend/pipeline.py.
import backend.main as main

#: Intervalo do HEARTBEAT do stream SSE (2027-01): a cada N segundos de
#: conexão OCIOSA, o gerador emite um comentário SSE (": ping\\n\\n" — linhas
#: iniciadas com ":" são ignoradas por todo parser de SSE; o EventSource do
#: front não vê nada, e o contrato start/partial/done/error é inalterado).
#: Motivo: o proxy do dev (`next dev`) corta stream/POST ocioso em ~30s
#: (ERR_INCOMPLETE_CHUNKED_ENCODING no stream; 500 no POST fallback) — com
#: pool de saídas fraco, uma busca inteira passa de 30s SEM nenhum partial,
#: e sem o ping o stream morre antes da `done`. 15s fica com folga no
#: teto do proxy. Monkeypatchável nos testes.
SSE_PING_INTERVAL_S: float = 15.0

# Logger com o nome do módulo antigo (main): logs e caplog intactos.
logger = logging.getLogger("backend.main")


@main.app.post("/api/search")
async def search_trips(
    req: SearchRequest,
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    sort: str = Query("price"),
    filterCompany: str | None = Query(None)
):
    """POST original (rollback): contrato 200 + dict — validações/erros como
    {"error": ...} (o webapp consome a chave 'error'). O corpo da busca foi
    extraído para _build_search_response, compartilhado com o streaming."""
    try:
        return await _build_search_response(
            req.origin, req.destination, req.date, req.return_date,
            req.providers, page, pageSize, sort, filterCompany,
            passengers=req.passengers,
        )
    except HTTPException:
        raise
    except Exception:
        # Q2/BE-1: detalhe completo só no log (logger.exception traz o
        # traceback); o cliente recebe mensagem genérica estática — str(e)
        # vazaria paths locais/SQL para fora do app (CLAUDE.md §16).
        # Status 200 + shape {"error": ...} preservados de propósito: o
        # webapp consome este contrato (checa a chave "error"); mudar para
        # 500 seria breaking e exigiria alinhar o front-end junto.
        logger.exception("Fatal error in /api/search")
        return {"error": "Falha interna na busca. Tente novamente."}


@main.app.get("/api/search/stream")
async def search_stream(
    origin: str = Query(...),
    destination: str = Query(...),
    date: str = Query(...),
    return_date: str | None = Query(None),
    providers: list[str] | None = Query(None),
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    sort: str = Query("price"),
    filterCompany: str | None = Query(None),
    passengers: int = Query(1, ge=1, le=9),
):
    """ST-1: streaming SSE da busca — MESMO pipeline do POST /api/search,
    emitindo eventos à medida que as fontes completam (fase de diretas).

    T10 (aditivo): ``passengers`` (1..9, default 1) segue o contrato do POST
    (chave de cache separada com >1 + repasse às BFFs que aceitam); o shape
    dos eventos partial/done/error é inalterado — o param ausente = 1 pax.

    Contrato exato para o consumidor (webapp/P5):
    - stream = sequência de quadros ``event: <tipo>\\ndata: <json>\\n\\n``
      (``text/event-stream``, UTF-8), sempre terminando em EXATAMENTE um
      evento final: ``done`` (sucesso) OU ``error``.
    - ``start`` (item 2, ADITIVO) → ``{"deadline_s": N}`` — o orçamento
      global da busca em segundos (config.scraping.search_deadline_seconds),
      emitido IMEDIATAMENTE como o 1º quadro do stream (antes de qualquer
      partial), inclusive nos caminhos de erro. Consumidores antigos
      (webapp P5) ignoram o tipo desconhecido — o shape de
      partial/done/error é inalterado.
    - ``partial`` → ``{"source": nome_da_fonte, "routes": [...]}`` — um por
      fonte da fase de diretas, na ORDEM de conclusão (paralelo) ou ordem
      da fila (sequencial). Cada lote usa o MESMO shape contratual das rotas
      do POST, já filtrado (trechos inválidos fora). Pode vir com "routes":
      [] (fonte completou sem trechos válidos). No cache HIT não há partial.
    - ``done`` → payload final IDÊNTICO ao corpo do POST /api/search
      (routes/total/page/pageSize/return_routes/return_total [+message]).
    - ``error`` → ``{"error": mensagem}`` — mesmas validações do POST
      (cidade/data/provider) e mensagem genérica em falha interna.
    """
    async def event_stream() -> Any:
        frames: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        # Item 2: evento de abertura ADITIVO — emitido IMEDIATAMENTE (antes
        # de qualquer partial, ainda com o pipeline parado) com o orçamento
        # global em segundos. Entra no queue ANTES do runner, então é
        # garantido como o 1º quadro do stream (inclusive nos caminhos de
        # erro de validação). partial/done/error seguem inalterados.
        await frames.put(("start", _sse_start_payload()))

        async def on_direct_source_done(name: str, routes: list[dict[str, Any]]) -> None:
            await frames.put(("partial", {"source": name, "routes": routes}))

        async def run_core() -> None:
            try:
                result = await _build_search_response(
                    origin, destination, date, return_date, providers,
                    page, pageSize, sort, filterCompany,
                    on_direct_source_done=on_direct_source_done,
                    passengers=passengers,
                )
                if "error" in result:
                    await frames.put(("error", result))
                else:
                    await frames.put(("done", result))
            except Exception:
                # Q2/BE-1: detalhe só no log; evento error com mensagem genérica
                # (mesmo padrão do POST: nunca vazar str(e) para o cliente).
                logger.exception("Fatal error in /api/search/stream")
                await frames.put(("error", {"error": "Falha interna na busca. Tente novamente."}))
            finally:
                # sentinela EXATAMENTE UMA vez, em todo o caminho (sucesso, erro de
                # validação ou exceção interna) — sem ela o gerador do stream
                # ficaria pendurado no próximo frames.get() (deadlock).
                await frames.put(None)

        runner = asyncio.create_task(run_core())
        try:
            while True:
                # Heartbeat (2027-01): com o pool de saídas fraco uma busca
                # leva min(e) e a conexão pode ficar SEM frames por 30s+ —
                # o proxy do dev (next dev) corta stream ocioso em ~30s
                # (ERR_INCOMPLETE_CHUNKED_ENCODING) e o POST fallback morre
                # no teto de 30s dele (500). Emite um COMENTÁRIO SSE
                # (linhas ": ..." são ignoradas por todo parser de SSE —
                # EventSource do front não vê nada; o contrato
                # start/partial/done/error é inalterado) a cada
                # SSE_PING_INTERVAL_S de conexão ociosa.
                try:
                    item = await asyncio.wait_for(frames.get(), timeout=SSE_PING_INTERVAL_S)
                except TimeoutError:  # UP041: alias do asyncio.TimeoutError (py3.11+)
                    yield ": ping\n\n"
                    continue
                if item is None:
                    break
                event, payload = item
                yield _sse_frame(event, payload)
        finally:
            # Client cortou o stream → não deixa a busca rodando escondida.
            if not runner.done():
                runner.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await runner

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@main.app.get("/api/sources")
def sources() -> dict[str, Any]:
    """ST-3: status por fonte — estático (config) + métricas reais quando o
    estado existe.

    - ``enabled``/``priority``: config/default_settings.yaml (sempre disponível);
    - ``last_success``: ISO UTC da última linha do cache SQLite por fonte
      (null se a fonte nunca estocou nada);
    - ``success_rate``: taxa recente da auditoria do stealth (null quando
      data/stealth_state/rotation_events.jsonl não existe — honesto, não
      inventado);
    - ``path_bff_ratio``/``p50_latency_s`` (T2, aditivo): fração de
      resoluções por BFF direta e mediana de latência da mesma janela
      recente da auditoria (null quando a fonte tem eventos sem
      ``path``/``duration_s`` ou sem estado);
    - ``summary``: contagem total/habilitada (o resumo que ficou FORA do
      /api/health minimal).
    """
    # helpers via main (facade): a suíte substitui estes nomes em backend.main
    last_success = main._last_success_per_source()
    success_rates = main._success_rate_per_source()
    audit_metrics = main._audit_metrics_per_source()
    sources_out: list[dict[str, Any]] = []
    for name in PROVIDER_NAMES:
        cfg = getattr(settings.sources, name)
        metrics = audit_metrics.get(name) or {}
        sources_out.append({
            "name": name,
            "enabled": bool(cfg.enabled),
            "priority": cfg.priority,
            "last_success": last_success.get(name),
            "success_rate": success_rates.get(name),
            "path_bff_ratio": metrics.get("path_bff_ratio"),
            "p50_latency_s": metrics.get("p50_latency_s"),
        })
    return {"summary": _api_sources_summary(), "sources": sources_out}


@main.app.get("/api/searches")
def recent_searches(limit: int = Query(50)) -> list[dict[str, Any]]:
    """M1/M2: histórico EFÊMERO das buscas finalizadas — o ring buffer em
    memória do pipeline (o MESMO _build_search_response do POST /api/search
    e do GET /api/search/stream), MAIS NOVO para o mais antigo.

    Devolve a LISTA nua (o parser do webapp exige array — a lição D1:
    wrapper de object faria o ``Array.isArray`` falhar e o painel se
    esconderia para sempre no fallback silencioso T20).

    Cada entrada carrega o status por FONTE da fase de diretas
    (ok/zero/erro/timeout/pulada + n_rotas + duracao_s) — a resposta à
    dúvida "achei 1 resultado: os outros falharam ou de fato não tinha?".
    ``cache_hit=true`` ⇒ atendida do cache local (nenhuma operadora
    chamada; por_fonte []). ``erro`` ⇒ msg de validação ou falha interna
    (as MESMAS que o POST/stream devolvem). Hubs contam no ``n_total``,
    não no por_fonte.

    Postura LOCAL (mesma filosofia T7 — documentada, o painel do webapp
    mostra a linha "vazio"): o buffer é EFÊMERO por design — some no
    restart/reload da API (zero dados em disco; findbus wipe e .gitignore
    intactos; nenhuma busca da CLI entra aqui — processo próprio).
    Sempre 200; buffer vazio → [] honesto. ``limit`` é
    clampado a [1, SEARCH_LOG_MAXLEN] no handler (o teto atual do buffer,
    lido da facade — a suíte patcheia; 200 para qualquer int, não-int
    vira 422 do FastAPI, inescapável e documentado).

    Auth: MESMAS regras dos demais /api — o caminho NÃO está em OPEN_PATHS
    (com FINDBUS_API_KEY ativa, X-API-Key obrigatório: ferramenta local de
    monitoramento, não rota aberta).
    """
    limit = max(1, min(limit, main.SEARCH_LOG_MAXLEN))
    return list(main.search_log())[:limit]


@main.app.get("/api/events")
def audit_events(limit: int = Query(50)) -> list[dict[str, Any]]:
    """M1/M3: cauda do JSONL de auditoria do stealth
    (``data/stealth_state/rotation_events.jsonl``) — eventos de rotação
    (pair_selected/success/failure/direct_retry/identity_retired/refresh/
    bff_drift), MAIS NOVO primeiro, devolvidos VERBATIM (pass-through do
    json por linha: campo opcional ausente segue ausente, honesto).
    Lista nua (o parser do webapp exige array — mesma lição D1 do M2).

    REUSA o leitor EXISTENTE da casa — ``RotationAudit.tail`` (a MESMA
    cauda que ``findbus doctor``/``/api/sources`` consomem): so-leitura,
    SEM lock de escrita; arquivo ausente → [] honesto; linha ilegível é
    pulada (nunca 500). O ``findbus report`` usa outro leitor (re-lê +
    sorteia main e .old) — custoso e com o .old fora da janela; para uma
    cauda AO VIVO o certo é o tail do próprio audit. Só o arquivo
    principal entra: o rolamento p/ .old (GC de 5000 linhas) fica FORA da
    cauda (mesma janela da success_rate de /api/sources). O caminho vem da
    facade (``main._AUDIT_EVENTS_PATH`` — a suíte monkeypatcha p/
    tmp_path, padrão T31); o singleton ``audit`` de caminho fixo NÂO entra
    aqui.

    Postura LOCAL (T7): leitura de arquivo local — nenhum rede, pacer,
    proxy ou identidade. Sempre 200; arquivo ausente → [] honesto.
    ``limit`` clampado a [1, 200] no handler (teto do contrato).

    Auth: MESMAS regras dos demais /api (o caminho NÃO está em OPEN_PATHS).
    """
    limit = max(1, min(limit, 200))
    audit = RotationAudit(path=main._AUDIT_EVENTS_PATH)
    return list(reversed(audit.tail(limit)))


@main.app.get("/api/prices/history")
def price_history(
    origin: str = Query(..., min_length=1, description="Cidade de origem (mesma resolução do /api/search)"),
    destination: str = Query(..., min_length=1, description="Cidade de destino"),
    days: int = Query(30, ge=1, le=365, description="Janela olhando para trás (dias)"),
) -> dict[str, Any]:
    """T7: histórico de preço LOCAL de uma perna O->D — linhas append-only
    da tabela ``price_history`` no MESMO db do cache
    (``data/scraper_cache.db``; 1 linha por scrape bem-sucedido, gravada
    pelo BaseScraper ao estocar no cache).

    Postura (documentada — o front consome sabendo disso):
    - dado LOCAL, efêmero e de observação: nenhum serviço externo;
    - o cache de busca tem TTL de 6h (``scraping.cache_ttl_hours``) — o
      histórico acumula um ponto por coleta nova, sem re-gravar em hit;
    - tudo é apagável por ``findbus wipe`` (o canal LGPD cobre ``*.db``,
      incluindo este arquivo).

    Auth: mesmas regras dos demais /api — com ``FINDBUS_API_KEY`` ativa, o
    header ``X-API-Key`` é obrigatório aqui (o caminho NÃO está em
    OPEN_PATHS); sem a env, responde normalmente.

    ``ts`` sai em ISO UTC (relógio central); sem linhas na janela →
    ``entries: []`` honesto, não 404 (a rota pode ser inédita localmente).
    """
    origin_key = _price_history_city_key(main.city_repo.resolve(origin), origin)
    dest_key = _price_history_city_key(main.city_repo.resolve(destination), destination)
    since_ts = utc.agora_utc() - days * 86400
    rows = cache_module.cache.price_history_since(origin_key, dest_key, since_ts)
    entries = [
        {
            "source": row["source"],
            "travel_date": row["travel_date"],
            "ts": datetime.fromtimestamp(row["ts"], UTC).isoformat(),
            "min_price_brl": row["min_price_brl"],
            "avg_price_brl": row["avg_price_brl"],
            "n_segments": row["n_segments"],
        }
        for row in rows
    ]
    return {
        "origin": origin,
        "destination": destination,
        "days": days,
        "count": len(entries),
        "entries": entries,
    }


@main.app.get("/api/prices/calendar")
async def prices_calendar(
    origin: str = Query(..., min_length=1, description="Cidade de origem (mesma resolução do /api/search)"),
    destination: str = Query(..., min_length=1, description="Cidade de destino"),
    days: int = Query(7, ge=1, le=14, description="Quantos dias a partir de hoje (teto 14)"),
) -> dict[str, Any]:
    """T8: min-preço por dia da perna O->D para os próximos ``days`` dias
    (teto 14) — fan-out cache-first reutilizando o caminho existente de
    busca (_execute_search, o MESMO do /api/search: cache em memória + cache
    SQLite por fonte; dias frios passam pelo pacer e pelo deadline global).

    Política de estouro (documentada; P3): a grade usa o teto PRÓPRIO de
    fan-out (CALENDAR_FANOUT_DEADLINE_S = 45s — nunca acima do deadline
    global), então a UI do DateGrid não fica segurando o fetch por até 240s:
    se algum dia não terminar no orçamento, a resposta devolve os dias
    prontos e lista os pendentes em ``incomplete`` + ``warning`` — sem erro
    5xx (o cache dos dias prontos segue valendo; re-rode completa).

    Resposta (o array pedido vive em ``calendar``):

    - ``calendar``: ``[{date, min_price_brl, n_routes, from_cache}, ...]`` —
      ``min_price_brl`` = menor preço (diretas + escalas, pós-dedupe) do dia,
      ``null`` quando o dia ficou sem rotas válidas; ``from_cache`` = true
      quando HÁ linha válida no cache SQLite (TTL) de pelo menos uma fonte
      habilitada p/ a perna/data (indicador de cache-first — dia frio vai
      coletar, ainda que parcialmente, mesmo com a flag);
    - ``incomplete``/``warning``: dias que estouraram o fan-out (``[]``/null
      quando tudo completou);
    - ``today`` = DATA de calendário local do viajante (BRT), não o relógio
      UTC central (regra do projeto p/ datas de usuário).

    Auth: mesmas regras dos demais /api (FINDBUS_API_KEY → X-API-Key; o
    caminho NÃO está em OPEN_PATHS).
    """
    origin_city, dest_city = _resolve_cities_or_404(origin, destination)
    today = date.today()
    day_dates = [today + timedelta(days=i) for i in range(days)]

    origin_key = _price_history_city_key(origin_city, origin)
    dest_key = _price_history_city_key(dest_city, destination)
    enabled_sources = [n for n, _ in main.get_enabled_scrapers(None)]
    warm: dict[str, bool] = {
        d.isoformat(): cache_module.cache.has_fresh_entries(
            origin_key, dest_key, d.isoformat(), sources=enabled_sources or None,
        )
        for d in day_dates
    }

    # P3: a grade tem teto PRÓPRIO de fan-out (45s — não os 240s do deadline
    # global): os dias que estourarem viram `incomplete` + aviso, e os
    # prontos já ficaram em cache (o re-rode completa). O combo ida&volta
    # (T9) continua no prazo global — é fluxo de decisão, não barra decorativa.
    # main.CALENDAR_FANOUT_DEADLINE_S (facade): a suíte patcheia o valor em backend.main
    routes_by_day, incomplete, warning = await _fanout_day_searches(
        origin_city, dest_city, day_dates, deadline_s=main.CALENDAR_FANOUT_DEADLINE_S,
    )

    calendar: list[dict[str, Any]] = []
    for d in day_dates:
        routes = routes_by_day.get(d.isoformat(), [])
        min_price = _min_route_price(routes)
        calendar.append({
            "date": d.isoformat(),
            "min_price_brl": round(min_price, 2) if min_price is not None else None,
            "n_routes": len(routes),
            "from_cache": warm.get(d.isoformat(), False),
        })

    return {
        "origin": origin,
        "destination": destination,
        "days": days,
        "calendar": calendar,
        "incomplete": incomplete,
        "warning": warning,
    }


@main.app.get("/api/prices/round-trip")
async def prices_round_trip(
    origin: str = Query(..., min_length=1, description="Cidade de origem (ida)"),
    destination: str = Query(..., min_length=1, description="Cidade de destino (ida)"),
    date: str = Query(..., description="Data de referência YYYY-MM-DD (janela ±3 dias)"),
) -> dict[str, Any]:
    """T9: combo ida&volta mais barato em ±3 dias da data de referência —
    cache-first (zero rede quando as pernas estão quentes no cache).

    Escolha documentada (o mapa da onda permitia bloco na busca ou endpoint):
    o combo exige até 14 buscas por dia (7 de ida O->D + 7 de volta D->O);
    embutir isso em POST /api/search triplicaria a latência do fluxo central
    (P06/P32/SSE teriam que esperar) — o endpoint dedicado preserva o
    contrato do search (regra f) e o webapp chama /api/prices/round-trip só
    quando o usuário pede ida&volta.

    Regras:
    - dia de IDA: referência ±3 dias, sem dia no passado (< hoje sai);
    - dia de VOLTA: mesma janela ±3 dias, estritamente DEPOIS da ida
      (estadia mínima de 1 dia, máxima de 3);
    - cada perna usa a rota MAIS BARATA do dia (diretas + escalas,
      pós-dedupe — MESMO shape contratual das rotas do /api/search);
    - dias incompletos seguem a política do fan-out (devolve prontos +
      aviso); ``combo`` = null quando nenhum par válido com rotas existe
      (dias vazios ou estourados).

    Resposta:

    - ``combo``: ``{"out_date", "back_date", "total_brl", "legs"}`` com
      ``legs`` = [rota da ida, rota da volta] (a rota de volta já tem
      origem/destino invertidos — D->O) | ``null``;
    - ``incomplete``/``warning``: dias que estouraram o fan-out.

    Auth: mesmas regras dos demais /api.
    """
    origin_city, dest_city = _resolve_cities_or_404(origin, destination)
    try:
        reference = datetime.strptime(date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Formato de data inválido. Use YYYY-MM-DD: {date}")

    # o param `date` (query) sombreia a classe; "hoje" vem do datetime (regra
    # do projeto: DATA de calendário local do viajante, não o relógio UTC)
    today = datetime.today().date()
    window = [reference + timedelta(days=delta) for delta in range(-ROUND_TRIP_WINDOW_DAYS, ROUND_TRIP_WINDOW_DAYS + 1)]
    out_days = [d for d in window if d >= today]  # ida: nada no passado
    back_days = [d for d in window if d >= today]  # volta: também nada no passado

    # Fan-out das duas direções em paralelo (o de volta inverte a perna).
    (out_routes, out_incomplete, out_warning), (back_routes, back_incomplete, back_warning) = \
        await asyncio.gather(
            _fanout_day_searches(origin_city, dest_city, out_days),
            _fanout_day_searches(dest_city, origin_city, back_days),
        )

    out_mins = {ds: _min_route_price(rs) for ds, rs in out_routes.items()}
    back_mins = {ds: _min_route_price(rs) for ds, rs in back_routes.items()}

    best: tuple[float, date, date] | None = None
    for out_date in out_days:
        out_price = out_mins.get(out_date.isoformat())
        if out_price is None:
            continue
        for back_date in back_days:
            if back_date <= out_date:
                continue
            back_price = back_mins.get(back_date.isoformat())
            if back_price is None:
                continue
            total = out_price + back_price
            if best is None or total < best[0]:
                best = (total, out_date, back_date)

    combo: dict[str, Any] | None = None
    if best is not None:
        total_brl, out_date, back_date = best
        out_routes_day = out_routes[out_date.isoformat()]
        back_routes_day = back_routes[back_date.isoformat()]
        combo = {
            "out_date": out_date.isoformat(),
            "back_date": back_date.isoformat(),
            "total_brl": round(total_brl, 2),
            "legs": [
                min(out_routes_day, key=lambda r: float(r["price_brl"])),
                min(back_routes_day, key=lambda r: float(r["price_brl"])),
            ],
        }

    incomplete = sorted(set(out_incomplete) | set(back_incomplete))
    warning = " ".join(w for w in (out_warning, back_warning) if w) or None
    return {
        "origin": origin,
        "destination": destination,
        "date": reference.isoformat(),
        "window_days": ROUND_TRIP_WINDOW_DAYS,
        "combo": combo,
        "incomplete": incomplete,
        "warning": warning,
    }


@main.app.get("/api/watches")
def list_watches_endpoint() -> dict[str, Any]:
    """T11: lista os watches de preço (SQLite — MESMO arquivo do cache,
    coberto pelo ``findbus wipe``).

    Cada watch traz o ÚLTIMO PREÇO CONHECIDO da rota+data (a linha mais
    recente de ``price_history``, qualquer fonte) e ``triggered``
    (preço < below_brl; ``null`` quando ainda não há preço conhecido).
    O "check" ativo (rodar a busca e comparar) vive na CLI
    (``findbus watch check``, reusando o pipeline do prime); sem a CLI,
    este endpoint é o check (``last_known_price_brl`` + ``triggered``).

    ``origin``/``destination`` saem como as chaves canônicas do cache
    (``slug_clickbus`` ou nome — MESMA regra de price_history); a CLI/
    front podem reverter o nome via /api/cities/search.

    Auth: mesmas regras dos demais /api (o caminho NÃO está em OPEN_PATHS).
    """
    rows = cache_module.cache.list_watches()
    watches_out: list[dict[str, Any]] = []
    for row in rows:
        last = cache_module.cache.last_price_for(row["origin"], row["destination"], row["travel_date"])
        watches_out.append({
            **row,
            "created_at": datetime.fromtimestamp(row["created_at"], UTC).isoformat(),
            "last_known_price_brl": last,
            "triggered": (last < row["below_brl"]) if last is not None else None,
        })
    return {"watches": watches_out, "count": len(watches_out), "max": WATCHES_MAX}


@main.app.post("/api/watches")
def upsert_watch_endpoint(body: WatchRequest) -> dict[str, Any]:
    """T11: insere/atualiza um watch de preço.

    - sem ``id``: INSERT; mesma (origem, destino, data) já vigiada →
      atualiza o ``below_brl`` (não estoura o teto);
    - com ``id``: UPDATE do watch (404 quando a id não existe);
    - TETO de ``WATCHES_MAX`` (10) vigias: INSERT novo acima do teto →
      409 com mensagem clara;
    - UPDATE (com ``id``) p/ um triplo já vigiado por OUTRO watch → 409
      (``WatchConflict`` da camada de cache — QA C1; antes era 500);
    - cidade fora do catálogo → 404; data fora do formato ou limiar <= 0 → 422.

    Resposta: ``{"created": bool, "watch": {...}}`` (200 em ambos os casos;
    ``created`` distingue insert de upsert).
    """
    from src.cache.sqlite_cache import WatchCapExceeded, WatchConflict

    origin_city, dest_city = _resolve_cities_or_404(body.origin, body.destination)
    try:
        travel_date = datetime.strptime(body.travel_date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Formato de data inválido. Use YYYY-MM-DD: {body.travel_date}")
    date_str = travel_date.isoformat()
    origin_key = _price_history_city_key(origin_city, body.origin)
    dest_key = _price_history_city_key(dest_city, body.destination)

    if body.id is None:
        # Fast-path amigável; a garantia ATÔMICA do teto vive no
        # upsert_watch (N3: check-then-insert concorrente não estoura o
        # teto nem vira IntegrityError).
        already = cache_module.cache.watch_exists(origin_key, dest_key, date_str)
        if not already and cache_module.cache.count_watches() >= WATCHES_MAX:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Teto de {WATCHES_MAX} watches atingido — remova um antes de "
                    f"adicionar (DELETE /api/watches/<id>)."
                ),
            )
    try:
        result = cache_module.cache.upsert_watch(
            origin=origin_key,
            destination=dest_key,
            travel_date=date_str,
            below_brl=float(body.below_brl),
            created_at=utc.agora_utc(),
            watch_id=body.id,
            max_watches=None if body.id is not None else WATCHES_MAX,
        )
    except WatchCapExceeded as e:
        # N3: estouro concorrente (dois POSTs cruzaram o check-then-insert)
        # — o mesmo 409 do fast-path, agora atômico.
        raise HTTPException(
            status_code=409,
            detail=(
                f"Teto de {e.max_watches} watches atingido — remova um antes de "
                f"adicionar (DELETE /api/watches/<id>)."
            ),
        )
    except WatchConflict as e:
        raise HTTPException(
            status_code=409,
            detail=(
                f"O triplo {origin_key!r} -> {dest_key!r} em {date_str} já é vigiado "
                f"pelo watch {e.other_watch_id} — não é possível mover o watch "
                f"{body.id} para ele. Remova um dos dois (DELETE /api/watches/<id>) "
                f"antes de editar."
            ),
        )
    if result is None:
        raise HTTPException(status_code=404, detail=f"Watch com id {body.id} não existe")
    watch_id, was_insert = result
    row = next(w for w in cache_module.cache.list_watches() if w["id"] == watch_id)
    return {"created": was_insert, "watch": row}


@main.app.delete("/api/watches/{watch_id}")
def delete_watch_endpoint(watch_id: int) -> dict[str, Any]:
    """T11: remove o watch por id (404 quando não existe)."""
    if not cache_module.cache.delete_watch(watch_id):
        raise HTTPException(status_code=404, detail=f"Watch com id {watch_id} não existe")
    return {"deleted": watch_id}


@main.app.get("/api/health")
def health() -> dict[str, str]:
    """W-1/ST-3: sonda de liveness (webapp/CI). 200 + {"status": "ok"} —
    MINIMAL de propósito (decisão P1/P4): a sonda do webapp assera exatamente
    esse shape. O resumo das fontes ficou em GET /api/sources."""
    return {"status": "ok"}


@main.app.get("/api/cities/search")
def search_cities(q: str = Query(..., min_length=1, description="Search query")):
    """Fuzzy search for cities with typo tolerance and popularity ranking.
    Returns top 8 matches, prioritizing well-known cities.

    O(1)+fuzzy curto: o CityRepository pré-computa índices de nome/alias no
    load e memoiza o ranking por query (PF-4/PF-5) — antes cada tecla do
    autocomplete refazia 5.500 comparações difflib no event loop.
    """
    return [
        {"name": c.name, "state": c.state, "score": score, "method": method}
        for c, score, method in main.city_repo.search(q)
    ]
