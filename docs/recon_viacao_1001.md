# Recon Viação 1001 (Auto Viação 1001) — BFF descoberta (onda R1)

Data: 2027-01-02 · Status: **BFF VIÁVEL — plataforma JCA/Wemobi com API JSON pública e validada viva**
Domínio real: **`https://www.autoviacao1001.com.br`** (a dica `viacao1001.com.br` não existe —
DNS NXDOMAIN; `1001.com.br` resolve mas é um Drupal genérico "seja bem-vindo", sem relação com a
operadora; o domínio verdadeiro saiu de uma pesquisa "Viação 1001 ônibus" →
`Home [www.autoviacao1001.com.br]`)

Operadora: **Auto Viação 1001** (interior SP + longas). O site é o white-label **JCA "Wemobi"**
(`wemobi`/`vendasjca`) — a mesma classe de plataforma que o Buson/BusBud. Irmãos na plataforma
(mapa `siteName→companyId` do bundle): `cometa` (id 7), `rapidoribeirao` (id 6), `catarinense`
(id 3), `expressodosul` (id 4), **`1001` (id 2)**.

## O que o front realmente chama (descoberta offline)

O site é AEM (Adobe Experience Manager — `/etc.clientlibs`, root `/content/jca/viacao1001/pt-br`).
O bundle `clientlib-site.min.js` (2,2 MB) carrega uma config oculta por inputs hidden na home
(todos com valores abaixo, extraídos de `autoviacao1001_home.html`):

```html
<input id="siteName" value="1001"/>
<input id="rootPath" value="/content/jca/viacao1001/pt-br"/>
<input id="baseUrl" value="https://api.jcatlm.com.br"/>          <!-- API EXT -->
<input id="baseGiroUrl" value="https://api-clubegiro.vendasjca.com.br"/>
<input id="aemEnvironmentServices" value="EXT"/>                  <!-- modo EXT: API direta -->
<input id="clientId" value="52a68031-74aa-4635-9eb0-448f699d5be5"/>
<input id="malgaApiKey" value="9024204b-44b3-4f5c-be6d-ed19f5cfd7ca"/> <!-- checkout Malga (cartão) -->
```

Mapeamento de endpoints do bundle (`targetConfig.EXT`):

| uso | endpoint |
|---|---|
| autocomplete origem | `GET /place/v1/searchOrigin` |
| autocomplete destino | `GET /place/v1/searchDestination?originId=<id>` |
| **busca de rotas** | `POST /route/v1/getRoutes` |
| veículos do trecho | `GET /vehicle/v1/getVehicles` |
| lock de poltrona | `POST /seat/v1/transactSeat` |
| checkout | `POST /sale/v1/confirmsale` (Pix: `/sale/v2/create-async-sale`) |
| token de sessão | `POST /hub/v1/tokens` |
| **oauth** | `POST /oauth/v3/login` (`grant_type: client_credentials`) |
| itinerário | `GET /itinerary/v1/getitinerary` (`{service, date}`) |

## A cadeia viva (todas confirmadas com sonda, 02/01/2027)

### 1. Bootstrapping de autorização (site, sem login)

```
GET https://www.autoviacao1001.com.br/content/jca/viacao1001/pt-br/jcr:content.authorization.json
→ 200  {"result": {"authorizationId": "<base64>"}}
```

Servlet AEM que emite o `authorizationId` de uso — o front guarda em
`sessionStorage.authorizationId`.

### 2. OAuth client_credentials (a única etapa autenticada)

```
POST https://api.jcatlm.com.br/oauth/v3/login
body:  {"grant_type":"client_credentials"}
heads: Authorization: <authorizationId>   x-site-company-id: 2
→ 201  {"access_token": "<uuid>", "expires_in": 3600, ...}
```

Sem usuário, sem senha, sem e-mail: `client_credentials` puro. O token vale **3600 s** →
cache de processo com TTL (mesmo padrão do guest bootstrap do napi, `napi_shared.GuestSessionCache`)
resolve 99% das buscas; 401 → re-login (1 req extra).

### 3. Lugares (autocomplete é CLIENT-side)

```
GET /place/v1/searchOrigin                      (heads: client_id, access_token, x-site-company-id: 2)
→ 200  {"success": true, "result": [ 358 lugares ]}   # a lista COMPLETA; o `q` é ignorado pelo servidor
GET /place/v1/searchDestination?originId=18977        # 18977 = Sorocaba
→ 200  {"success": true, "result": [ 32 destinos alcançáveis de Sorocaba ]}
```

Cada lugar: `{"id": 18977, "address": "Sorocaba, State of São Paulo, Brazil", "state": "SP", ...}`.
Cidades têm `id` **negativo** (Sorocaba `18977` é terminal; Campinas `-81` é nível cidade;
SP `-1`; BH `5410`). O filtro de autocomplete (`q=`) **não funciona no servidor** — a lista é
estática por operador e o cliente filtra. → **cache de disco com TTL ~30 d** (padrão
`qpx_cidades_cache.json` do QueroPassagem).

### 4. A busca (o alvo do BFF)

```
POST /route/v1/getRoutes
body: {"origin": 18977, "destination": 5410, "departureDate": "2027-01-09",
       "availability": true, "SalePlatform": "SITES-UTP"}
heads: client_id, access_token, x-site-company-id: 2, version: 2, Content-Type: application/json
→ 200  {"success": true, "result": {
         "origin": ..., "destination": ..., "date": "2027-01-09",
         "servicesList": [ 4 trechos ], "lowestPrice": ...}}
```

Shape de um serviço (trecho) — **horário + preço + cia + classe + assentos**:

```json
{
  "serviceId": "73541", "routeId": 6206, "brandId": 7, "group": "VIACA",
  "originId": 18977, "originDesc": "Sorocaba",
  "destinationId": 5410, "destinationDesc": "Belo Horizonte - Terminal Rodoviário",
  "departureDate": "2027-01-09T07:00:00", "arrivalDate": "2027-01-09T19:10:00",
  "duration": {"hours": 12, "minutes": 10, "seconds": 0},
  "price": 288.56, "priceWithDiscount": null, "class": "CAMA",
  "company": "VIACAO COMETA S A", "companyId": 7, "cnpj": "...",
  "freeSeats": 0, "totalSeats": 8, "sell": false, "km": 634.1,
  "connection": null,
  "tokens": ["eyJ...HS256 (JWT de lock de poltrona — não fabricável, só vem da busca)"]
}
```

Contratos de tipo do .NET (evidenciados pelos 400s de validação):
- `origin`/`destination` = **Int32** (string → `400 "could not be converted to System.Int32"`);
- `departureDate` = **System.DateTime** (`"2027-01-09"` ok; `"09/01/2027"` → 400);
- rota sem serviço → `400 {"result": "{\"status\":400,\"message\":\"Trecho não disponível\"}"}`
  (erro de **negócio**, não de auth — a sonda Sorocaba→Campinas `-81` caiu exatamente aqui:
  1001 não opera esse par pela plataforma; os 32 destinos de Sorocaba são longas + GRU).

**Sonda viva decisiva** (Sorocaba→BH, 2027-01-09): 4 trechos reais, classe CAMA e
SEMILEITO PREMIUM, R$ 173,36–R$ 409,99, cia do grupo (VIACAO COMETA), horários de saída/chegada,
`freeSeats`/`totalSeats` e `sell`. **Resolve o mesmo gap do CR-1 do QueroPassagem: a BFF expõe
horários raspáveis.**

### 5. Deep-link de booking (aditivo)

```
https://www.autoviacao1001.com.br/disponibilidade?data_ida=DDMMYYYY&origem_id=<id>&destino_id=<id>&num_psgr=1&num_chda=0&num_chds=0
```

(`#searchResultPath` = `/disponibilidade`, `formatDate` → DDMMYYYY — ver `getRouteUrl` no bundle).

## Anti-bot

**Nenhum anti-bot** no caminho: sem DataDome/Cloudflare/captcha/WS-challenge na API nem no site
(analytics de telemetria: Adobe Launch + Tealeaf — não bloqueia). O "segredo" é apenas o
`access_token` OAuth (3600 s) + headers estáticos (`client_id`/`x-site-company-id`). TLS válido em
`api.jcatlm.com.br` (sem `-k`). A API é .NET Core (traceId no body de erro, `tools.ietf.org`
RFC7231). Ritmo: reusar o `pacer`/`stealth` da casa em rede real, mas o caminho BFF não gasta par
de saída (HTTP direto).

## Decisões de implementação (para o próximo item da onda)

- **Módulo novo** `src/scrapers/viacao1001_bff.py` (padrão BFF da casa, curl_cffi, zero dep nova):
  - `jca_oauth()` — `authorization.json` + `POST /oauth/v3/login` com **cache de processo
    TTL 3600 s** (padrão `napi_shared.GuestSessionCache`; 401/403 → re-login, 1 retry);
  - `load_jca_places(operator="1001")` — `searchOrigin` + `searchDestination?originId=…` em cache
    de disco TTL 30 d (padrão `qpx_cidades_cache.json`); lookup local por substring no
    `address` (o `q` do servidor não filtra);
  - `search_jca(origin_id, dest_id, date)` — `POST /route/v1/getRoutes` c/ headers
    `{client_id, access_token, x-site-company-id, version: 2}` + `bff_limits` (O1: timeout teto
    comum) → parse dos `servicesList[]` p/ `TripSegment` (origem/destino/terminal,
    `departure`/`arrival` ISO, `price` BRL = `price` (desconto: usar `priceWithDiscount` quando
    não-nulo? → confirmar: o campo `discountValue` existe; recomendação = `priceWithDiscount ?? price`,
    mesmo critério "total do passageiro" do QPX), `class_` → `seat_class`, `company`,
    `km`, `amenities=[]` (não exposto — fica `None`), deep-link
    `build_viacao1001_url` → `/disponibilidade?...`);
  - `shape_fingerprint` via fábrica O18 (`make_shape_fingerprint`/`make_bff_missing_keys`);
  - tratamento explícito: 400 "Trecho não disponível" = `[]` honesto (rota não operada),
    **não** `bff_drift`; 401/403 com token em mãos = re-login; 4xx de shape inesperado =
    `record_bff_drift` (T1).
- **Config**: nova fonte em `config/default_settings.yaml` (`enabled: true`), comentário
  referenciando este recon; a operadora "1001" aparece no grafo como cia do **grupo JCA**
  (Cometa etc. podem sair no `servicesList` — manter `company` real do serviço, não a do site).
- **Escopo honesto**: a plataforma cobre as rotas **longas** do grupo 1001; as linhas curtas
  de interior SP (Sorocaba→Campinas) **não existem** nesse par pela API — a sonda devolve o
  400 de negócio limpo. Fonte ainda vale (cobertura de longas SP + grupo), mas quem esperar
  curtas de interior SP não deve.
- **Risco de plataforma white-label**: `client_id`/`x-site-company-id`/base estão no HTML —
  mudam por AEM sem aviso. Drift de shape + fingerprint (T1) cobre; `doctor` pode ganhar a
  sonda `authorization.json` (1 req) depois.
- **Testes hermeticos** (zero rede no gate): mockar o `http` do módulo (ponto único de rede,
  padrão QPX/BFFs) + fixture `tests/fixtures/jca_getroutes_sorocaba_bh.json` (payload real
  encurtado, 4 serviços) + fixture de oauth/places.

## Registro de requests vivos (teto da onda ~15 — 15 usados, em ritmo espaçado, 02/01/2027)

Site `www.autoviacao1001.com.br` (7):
1. `GET /` → 200 (home; inputs hidden — `autoviacao1001_home.html`)
2. `GET /etc.clientlibs/wemobi/clientlibs/clientlib-site/ticket-store.min.js` → 200
3. `GET …/site-search-modal.min.js` → 200
4. `GET …/jca-v2/clientlibs/clientlib-site.min.js` → 200, 2,2 MB (o bundle da descoberta)
5. `GET …/jca-v2/clientlibs/clientlib-base.min.js` → 200, 0 bytes
6. `GET …/jca-v2/clientlibs/clientlib-site/init.min.js` → 200
7. `GET /content/jca/viacao1001/pt-br/jcr:content.authorization.json` → 200 (dados 1)

Plataforma `api.jcatlm.com.br` (8):
8. `POST /oauth/v3/login` → 201 (dados 2 — token 3600 s)
9. `GET /place/v1/searchOrigin?q=sorocaba` → 200, 358 (dados 3)
10. `GET /place/v1/searchDestination?q=campinas` → 200, `result: null` (o `q` não filtra — dado 4)
11. `GET /place/v1/searchDestination?originId=18977` → 200, 32 destinos (dados 5)
12. `POST /route/v1/getRoutes` Sorocaba(18977)→BH(5410) 2027-01-09 → 200, 4 trechos (dados 6 — **a prova**)
13. `POST /route/v1/getRoutes` (origens em string) → 400 validação (evidência de tipo)
14. `POST /route/v1/getRoutes` (`"09/01/2027"`) → 400 validação (evidência de tipo)
15. `POST /route/v1/getRoutes` Sorocaba→Campinas(-81) → 400 "Trecho não disponível" (dados 7 — rota do alvo)

Provas offline que não contam: DNS de 3 domínios, 1001.com.br ( Drupal genérico), busca Bing
(`"Viação 1001"` → `autoviacao1001.com.br`), greps locais dos bundles/HTML acima.

## Artefatos de sonda (debug, gitignored — `data/debug_*`)

- `data/debug_recon_viacao_1001/autoviacao1001_home.html` — home viva (inputs hidden da config)
- `data/debug_recon_viacao_1001/av1001_clientlib-site.min.js` — bundle de 2,2 MB (minado)
- `data/debug_recon_viacao_1001/av1001_authorization.json` / `av1001_oauth_login.json` — boot
- `data/debug_recon_viacao_1001/av1001_place_origin.json` (358),
  `av1001_place_dest_sorocaba.json` (32) — listas de lugares
- `data/debug_recon_viacao_1001/av1001_getroutes_int_ids_belo_hor.json` — **payload de busca vivo**
- `data/debug_recon_viacao_1001/av1001_getroutes_campinas.json` — 400 "Trecho não disponível"
- `data/debug_recon_viacao_1001/probe_jca_api.py` — script de sonda (stdlib, pacer 3 s)

## VEREDITO

**`bff_viavel`** — cadeia completa de BFF descoberta, viva e sem anti-bot:
`authorization.json` (site) → `POST /oauth/v3/login` (client_credentials, 3600 s) →
`/place/v1/*` (lugares) → `POST /route/v1/getRoutes` (JSON com horários + preço + cia + classe +
assentos, shape idêntico ao que o grafo precisa). Rota de teste Sorocaba→Campinas **não é
operada** pela plataforma 1001 (400 de negócio limpo); Sorocaba→BH provou os 4 trechos.
Caminho recomendado: BFF-first (curl_cffi) c/ cache de token TTL 3600 s + cache de lugares
30 d; fallback Camoufox intacto; deep-link de booking em `/disponibilidade`.
