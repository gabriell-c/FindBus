# Recon QueroPassagem — BFF descoberta (T15)

Data: 2027-01-01 · Status: **BFF APROVEITÁVEL — fonte reativada** (`enabled: true`)

## Por que a fonte estava desligada (CR-1)

O scraper legado (`src/scrapers/queropassagem.py`) faz `POST /onibus?search=true`
e parseia o HTML server-rendered. Os cards `dlBuscaPassagemPadrao` expõem só
a **DATA** de partida (`dl-partida="DD/MM/YYYY"`) e o preço — **sem horário
de saída/chegada**. Sem horário não há trecho válido no grafo (fabricar
horário poluiria as rotas), então o parser devolvia `[]` de propósito e a
fonte foi desligada: cada busca gastava slot de pacer + par do orquestrador
por uma fonte que não produzia rota nenhuma.

A pergunta do T15: o front-end do site (SPA) consome um JSON com horários?

## O que o front realmente chama (descoberta offline)

O site é um SPA (Vue) + página de rota SSR (Laravel). A cadeia real, reconstruída
dos bundles (`data/debug_qpx_js/`) e confirmada em 1 sonda viva:

1. **Cidades (estática):** `GET /js/cidades-busca/mgds_cidades_busca_org1.js`
   → JSON array de ~8.7k entradas. Cada `tipo:"cidade"` tem `nome_pesquisa`
   (`"sao paulo, sp - todos"`), slug (`url`) e `filhos[]` (terminais).
   É a tabela de lookup que o BFF resolve.

2. **Página de rota (SSR):** `GET /onibus/{slug1}-para-{slug2}?ida=DD-MM-YYYY`
   → HTML que embute o atributo `data-original-searches` = base64 de um array
   JSON de **JWTs HS256 assinados pelo servidor** (impossíveis de fabricar).
   Payload de cada token:
   `{"gds":N,"from":<id>,"to":<id>,"date":"YYYY-MM-DD","from_is_city":..,"to_is_city":..}`.
   `gds` cresce (1,3,6,9…) = nº de conexões aceitas; o menor (1) é a busca direta.

3. **BFF JSON (o alvo):** `GET /search/{jwt}` →
   `{"itens":[ … ], "source":1}`. Cada item traz **horário + preço**:

   ```json
   {
     "company": {"name": "Expresso do Sul", "logo": "…", "rating": "8,3"},
     "from": "São Paulo, SP - Rodoviária do Tietê",
     "to":   "Rio de Janeiro, RJ - Novo Rio",
     "departure": "2027-01-02 00:05:00",
     "arrival":   "2027-01-02 06:35:00",
     "seatClass": "LEITO CAMA",
     "price": 199.99, "tax": 39.99, "insurance": 17.95,
     "availableSeats": 7,
     "amenities": [{"title": "Ar-condicionado"}, …]
   }
   ```

   Sonda viva: 226 itens para SP→Rio em 2027-01-02, com saída/chegada/empresa/
   classe/por-assento. **Isso resolve o CR-1: a BFF expõe horários raspáveis.**

## Decisões de implementação

- **Módulo novo** `src/scrapers/queropassagem_bff.py`:
  `load_qpx_city_list` (caches de processo + disco `data/qpx_cidades_cache.json`,
  TTL 30d) · `resolve_qpx_route` (match por `nome_pesquina`, slug = `filhos[0].url`
  = terminal principal, padrão verificado Tietê/Novo-Rio) · `fetch_qpx_bff`
  (página de rota → JWT de menor `gds` → `GET /search`) · `parse_qpx_bff`.
- **Orquestração BFF-first** no `queropassagem.py` (mesmo idiom de `buson.py`):
  BFF ok → trechos + `session.report(path="bff")`; BFF zerou → evento
  `bff_drift` (T1: `shape_fingerprint` + `bff_missing_keys`) + fallback; BFF
  indisponível → POST HTML legado (hoje `[]`).
- **Preço no grafo = `price + tax`.** `tax` é obrigatória (TAC/embarque);
  `insurance` é add-on opcional (~R$18) e fica de fora, senão inflaria toda a
  comparação de mais-barato.
- **Só trechos cujo `departure` cai no dia buscado** (chegada pode ser +1 dia);
  duplicatas por `(empresa, saída, chegada, preço, classe)`.
- **Deep-link de booking** (aditivo): `build_queropassagem_url` →
  `/onibus/{slug1}-para-{slug2}?ida=DD-MM-YYYY` (a página que emite o JWT).
  Saiu do conjunto P6 "sem URL" em `src/utils/booking_urls.py`.
- **Config reativada** (`enabled: true`, `priority: 4`) com comentário atualizado.

## Zero rede nos testes

`tests/test_queropassagem_bff.py` é hermetico: o `_http` do módulo BFF é o ponto
único de rede (mockado) e a amostra `QPX_SEARCH_SAMPLE` é o payload real
encurtado. A cache de disco é isolada para `tempfile` (não toca
`data/qpx_cidades_cache.json` real). A orquestração usa sessão de saída direta
(`proxy_url=None`) para que o POST legado caia no `urllib.request.urlopen`
mockado e não na rede.

## Registro de requests vivos (transparência do teto de sonda)

Fase de recon (teto da onda: 2 sondas de DADOS por alvo — as de assets
estáticos do recon offline contam à parte):
1. `GET /onibus/sao-paulo-tiete-sp-para-rio-de-janeiro-novo-rio-rj?ida=02-01-2027` → 200 (emite os JWTs; sonda de dados 1)
2. `GET /search/<wrapper-base64>` → 404 (tentativa com o token errado — o
   front usa os JWTs de `data-original-searches`, não o `data-mainfo`)
3. `GET /search/<jwt-gds1>` → 200, 226 itens (sonda de dados 2)

Assets estáticos (recon offline): home, `/onibus`, bundles
(`common/manifest/vendor/user-data/rodoviario_*/compra_busca`),
`mgds_cidades_busca_org1.js` — todos em `data/debug_qpx_js/`.

Pós-implementação (prova viva da produção): 1 sequência
`lista + pagina de rota + /search` (SP→Rio de amanhã) — 226 trechos válidos.

## Artefatos de sonda (debug, gitignored)

- `data/debug_qpx_home.html`, `data/debug_qpx_route.html` — páginas vivas
- `data/debug_qpx_js/` — bundles + lista de cidades (`mgds_org1.js`)
- `data/debug_qpx_search.json`, `data/debug_qpx_search_sample.txt` — JSON `/search`
- `data/debug_t15_probe*.py` — scripts de sonda
