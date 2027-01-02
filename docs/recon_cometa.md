# Recon Viação Cometa — BFF descoberta (onda R1, 2027-01)

Data: 2027-01-02 · Status: **BFF VIÁVEL** — venda online completa, API JSON sem anti-bot
no caminho de consulta

> Dica da onda ("operadora de MG") **parcialmente errada**: a Cometa (Grupo Cometa,
> "desde 1973", `viacaocometa.com.br`) é operadora de TRONCO multi-estadual — SP/RJ/
> PR/SC/RS + corredor Sul de Minas. A rota de teste **BH → Itabira NÃO existe no
> sistema dela** (Itabira ausente de todo o catálogo; evidência negativa §5). A
> evidência de shape foi feita na rota real de tronco **BH → São Paulo (+7d)**,
> que devolveu 22 serviços completos em JSON.

## 1. O site (o que o front realmente chama)

Plataforma: **Adobe AEM** (vendor JCA/"wemobi"; `aemEnvironmentServices = EXT`).
O front é SSR + jQuery (bundle `clientlib-site.min.js`, 2,2 MB — recon offline em
`data/debug_recon_cometa/js/`). A cadeia de venda, reconstruída dos bundles e
confirmada em sondas vivas (todas com `curl_cffi` impersonate chrome, zero JS):

1. **Handshake de autorização (SSR, AEM):**
   `GET https://www.viacaocometa.com.br/content/jca/cometa/pt-br/jcr:content.authorization.json?clear=1`
   → `{"result": {"authorizationId": "<blob assinado>"}}`. O blob é um token
   assinado pela plataforma (mesma família dos `originKeyAuthor/Publish`
   `pub.v2.1119315413331587.…` que a home emite em input hidden — base64 de
   `https://author.viacaocometa.com.br` / `https://www.viacaocometa.com.br`).

2. **Token client_credentials (API):**
   `POST https://api.jcatlm.com.br/oauth/v3/login` · corpo `{"grant_type":"client_credentials"}` ·
   headers `Authorization: <authorizationId>` + `x-site-company-id: 7`
   → **201** `{"access_token": "<uuid>"}` (token de sessão, TTL curto — o JS
   re-autoriza com `expires_in`; o BFF deve tratar 401/`"Token invalido"` com
   re-bootstrap, padrão `napi_shared.GuestSessionCache` do Buson/BusBud).
   - `x-site-company-id: 7` = Cometa (tabela do bundle: 2="1001", 3=Catarinense,
     4=ExpressodoSul, 6=RápidoRibeirão, 7=Cometa — os 6 sites são a mesma
     plataforma white-label JCA TLM, como Buson/BusBud).
   - `client_id` público (hidden input da home): `52a68031-74aa-4635-9eb0-448f699d5be5`.

3. **Catálogo de lugares (GET, sem autocomplete de texto):**
   `GET /place/v1/searchOrigin` → `result.placesList` (358 localidades de origem,
   `{id, city, state, lat, lng, …}`; ids numéricos; pseudo-ids negativos =
   grupos "Todos": `-1` São Paulo (Todos), `-81` Campinas (Todos)) +
   `result.ranking` (top 5).
   `GET /place/v1/searchDestination?originId=<id>` → **mesmo shape**, com a lista
   de destinos **dependente da origem escolhida** (matriz de rotas; sem origem →
   `result: null`).

4. **Busca da rota (o alvo):**
   `POST /route/v1/getRoutes` · headers `client_id` + `access_token` +
   `x-site-company-id: 7` + `version: 2` · corpo
   `{"origin": 5410, "destination": -1, "departureDate": "2027-01-09",
     "availability": true, "SalePlatform": "SITES-UTP"}`
   → **200 JSON** `{"success": true, "result": {origin, destination, date,
     lowestPrice, schoolPass, servicesList: [ …22 ] }}` (shape completo em §4).

Headers de API (exatos, do `getSession` do bundle):
`client_id` (lowercase), `access_token` (lowercase), `x-site-company-id`,
`version: "2"`; POSTs com `Content-Type: application/json`.

## 2. Shape da resposta (evidência viva: BH→SP, 2027-01-09)

Cada item de `servicesList` (amostra real, encurtada —
`data/debug_recon_cometa/api_getRoutes_BH_SP.json`):

```json
{
  "serviceId": "71086", "routeId": 1202, "brandId": 7, "group": "VIACA",
  "originId": 5410,   "originDesc": "Belo Horizonte - Terminal Rodoviario",
  "destinationId": 18697, "destinationDesc": "São Paulo (Rod. Tietê)",
  "lineDate":    "2027-01-09T00:00:00",
  "departureDate": "2027-01-09T06:00:00",
  "arrivalDate":   "2027-01-09T15:30:00",
  "duration": {"hours": 9, "minutes": 30, "seconds": 0},
  "freeSeats": 44, "totalSeats": 46,
  "price": 179.99, "priceWithDiscount": null, "discountValue": null,
  "class": "SEMILEITO PREMIUM",
  "company": "VIACAO COMETA S A", "companyId": 7,
  "connection": null,          // != null = trecho com escala (o UI tem toggle
  "sell": false, "bpe": false, "km": 595.1,
  "tokens": ["eyJ… JWT HS256 (seat+service+preço, para o fluxo de booking)"]
}
```

Estatística da sonda: 22 serviços, todos `VIACAO COMETA S A`, todos diretos
(`connection: null`), 19 com lugares livres, preços R$ 174,99–399,99, classes
`SEMILEITO PREMIUM`(10) / `CAMA`(10) / `SEMILTO. DD` / `EXEC. DD`.
`lowestPrice: 174.99` no top-level. `sale/v1/validatestudent`,
`schoolPass.gratuityType` existem (passagem escolar) — irrelevante p/ FindBus.

**Tudo que o grafo do FindBus precisa está ali**: saída/chegada (ISO BRT),
empresa, preço, classe, lugares, km, e a marcação de escala (`connection`) para
o parser reusar o padrão de "trechos com conexão" da casa.

## 3. Decisões de implementação (para a R1)

- **Módulo novo** `src/scrapers/cometa_bff.py` (padrão O17, reexport via
  `_bff_first_search` do `base.py`):
  - `cometa_auth` — handshake AEM → `oauth/v3/login` (TTL + re-bootstrap em 401,
    cache de processo c/ expiração UTC-epoch, padrão `napi_shared`);
  - `resolve_cometa_place` — mapeia cidade do FindBus → `id` da lista
    `searchOrigin`/`searchDestination` (catálogo **dependente da origem**:
    resolver destino com `originId` já resolvido; pseudo-ids "Todos" por cidade
    quando existirem, senão o terminal principal — padrão Tietê/Novo-Rio da T15);
  - `fetch_cometa_bff` — `POST /route/v1/getRoutes` → trechos
    (`departureDate`/`arrivalDate` BRT-naive, `price`, `class`, `freeSeats`,
    `company`; `connection` != null ⇒ trechos intermediários ou descartar
    conforme a política de escala do grafo); só trechos cujo dia de partida
    cai no dia buscado (guard T4 do FlixBus aplica).
- **Deep-link de booking** (aditivo, `build_cometa_url`): página de busca do
  site (home → modal de busca / `/disponibilidade`) — o booking propriamente
  usa os JWTs de `tokens[]` do `getRoutes` (fluxo de poltrona), fora de escopo
  da R1; a deep-link só precisa apontar para a rota no site.
- **Preço no grafo = `price`** (o `priceWithDiscount`/`discountValue` entram
  quando não-`null`; hoje o site mostra desconto de antecipação na UI, mas a
  sonda veio com `null`).
- **Config**: nova fonte `cometa` (`enabled: true`), 9ª da casa.

## 4. Zero rede nos testes (plano)

`tests/test_cometa_bff.py` hermetico: o `_http` do módulo é o ponto único de
rede (mockado); amostra `COMETA_ROUTES_SAMPLE` = 1 serviço real do dump
(encurtado); handshake/auth mockados com o shape dos 3 dumps.

## 5. Veredito sobre a rota de teste (BH → Itabira)

Itabira **não existe** no sistema Cometa — evidências (3 negativas):
1. `searchOrigin` (358 localidades, 35 em MG): sem Itabira;
2. `searchDestination?originId=5410` (BH → 76 destinos em 5 UFs): sem Itabira;
3. `searchDestination?originId=-1` (SP → 118 destinos; só 11 em MG — corredor
   Sul de Minas: BH, JF, Poços de Caldas, São Lourenço, Passa Quatro,
   Soledade de Minas, Andrelândia, Caxambu, Conceição do Rio Verde,
   Cruzília, Itanhandu): sem Itabira.

Cometa cobre **tronco** (BH↔SP↔RJ↔PR/SC + eixo Sul de Minas); a cidade de
Itabira não está no seu sistema — provavelmente atendida por operadores
regionais (fora da onda R1). Isso não afasta o veredito: a fonte é viável para
as rotas de tronco que ela atende.

## 6. Anti-bot / observações

- **API `api.jcatlm.com.br`: nenhum challenge** — as 14 sondas saíram de
  `curl_cffi` impersonate chrome puro; respostas JSON diretas; `Server: ****`
  (header mascarado pelo WAF, sem assinatura DataDome/Cloudflare visível).
- O **site** (viacaocometa.com.br) tem `g-recaptcha` no HTML e Tealeaf/Adobe
  RUM, mas o handshake `authorization.json` respondeu 200 sem JS — o captcha só
  entra em fluxo de bloqueio, não no caminho BFF.
- **Ritmo**: as sondas usaram pausas de 8 s (teto ~15 da onda; 14 gastas — §7).
- Plataforma white-label: os 6 sites (1001/Catarinense/ExpressodoSul/
  RápidoRibeirão/Cometa + ?) compartilham a mesma API — se um dia
  "RápidoRibeirão" virar fonte, é o **mesmo módulo BFF com outro
  `x-site-company-id`/`client_id`** (mesma família do Buson/BusBud).

## Registro de requests vivos (transparência do teto de sonda)

Teto da onda: ~15 requests reais — **14 gastas** (ritmo 8 s entre cada):
1. `GET /` (home SSR, sonda 1)
2. `GET …/jcr:content.authorization.json?clear=1` (sonda 3)
3. `POST /oauth/v3/login` (sonda 3)
4. `GET /place/v1/searchOrigin` (sonda 3)
5. `GET /place/v1/searchDestination` (sem params → `result: null` — sonda 3)
6-8. auth + oauth + `GET /place/v1/searchDestination?originId=5410` (sonda 4)
9-11. auth + oauth + `POST /route/v1/getRoutes` BH→SP +7d (sonda 5)
12-14. auth + oauth + `GET /place/v1/searchDestination?originId=-1` (sonda 6)

Assets estáticos (recon offline, contam à parte): 3 bundles JS em
`data/debug_recon_cometa/js/` (`clientlib-site.min.js` 2,2 MB é o mapa inteiro
das rotas de API — §1 saiu daqui).

## Artefatos de sonda (debug, gitignored)

- `data/debug_recon_cometa/home.html` — home viva
- `data/debug_recon_cometa/js/` — bundles (`clientlib-site.min.js` etc.)
- `data/debug_recon_cometa/api_authorization.json`, `api_oauth.json`
- `data/debug_recon_cometa/api_place_v1_searchOrigin.json` (358 origens)
- `data/debug_recon_cometa/api_searchDestination_BH.json`, `…_SP.json`
- `data/debug_recon_cometa/api_getRoutes_BH_SP.json` — **22 serviços reais**
- `data/debug_recon_cometa/probe{1..5}_*.py` — scripts de sonda

## VEREDITO: **bff_viavel**

Cadeia BFF completa (auth SSR → oauth client_credentials → GET places → POST
getRoutes) funciona com HTTP puro (`curl_cffi`), sem anti-bot no caminho,
JSON com horário de saída/chegada, preço, classe, lugares, empresa, km e
marcação de escala — todos os campos do grafo do FindBus. Venda online real
(confirmação Pix/cartão/NuPay/wallet, remarcação, reembolso no site).
Caveats: token com TTL curto (re-bootstrap, padrão da casa), catálogo de
destinos depende da origem, BH→Itabira fora da malha da operadora.
