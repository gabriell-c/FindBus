# Recon Expresso do Sul — BFF descoberta (onda R1)

Data: 2027-01-02 · Status: **VEREDITO: `bff_viavel`** — venda online com API JSON
completa (`api.jcatlm.com.br`), sem challenge anti-bot, auth em 2 passos com
`client_credentials` público (zero credencial de usuário).

## Validação do domínio (a dica era plausível)

`expressodosul.com.br` **existe e é o site certo** (resolução `13.227.110.41`,
AWS Global Accelerator + CloudFront + ALB; server `Apache`). O domínio é a skin
white-label da **JCA Holding** (site AEM/Adobe, clientlibs `jca-v2`/`wemobi`):
o grupo opera 5 marcas no mesmo back (`1001`, `Catarinense`, `ExpressodoSul`,
`RápidoRibeirao`, `Cometa` — `companyEmpresas` hardcoded no bundle, ids
`2/3/4/6/7`). A mesma descoberta que fez o Buson/BusBud (plataforma white-label):
**uma API, vários sites**.

Evidência no HTML da home: inputs ocultos `#siteName="expressodosul"`,
`#baseUrl="https://api.jcatlm.com.br"`, `#clientId="52a68031-74aa-4635-9eb0-448f699d5be5"`,
`#rootPath="/content/jca/expresso-sul/pt-br"` (`data/debug_recon_expresso_do_sul/home.html`).

E-commerce completo no site: `/resultado-de-busca`, `/poltrona`, `/pagamento`,
`/minhas-compras`, wallet, remarcacao — **há venda online de fato**
(`/resultado-de-busca` responde 200; SPA lê os parâmetros de deep-link no
client-side).

## O que o front realmente chama (descoberta offline do bundle)

Bundle principal: `GET /etc.clientlibs/jca-v2/clientlibs/clientlib-site.min.js`
(2.2 MB, 56.7k linhas; dump em `jca-v2_site.min.js`). Dentro dele o
`targetConfig` tem **dois alvos**: `AEM` (exports legado
`jcr:content.jcaholding_*.json`) e `EXT` (REST em `#baseUrl` =
`https://api.jcatlm.com.br`). O front usa `EXT` para tudo.

### Cadeia de auth (2 requests, TTL 3600s)

1. `GET {site}/content/jca/expresso-sul/pt-br/jcr:content.authorization.json?clear=1`
   → `{"success":true,"result":{"authorizationId":"…"}}` (export AEM **público**;
   id assinado pelo servidor — mesma classe de confiança que o JWT do QPX).
2. `POST https://api.jcatlm.com.br/oauth/v3/login`
   body `{"grant_type":"client_credentials"}`, headers:
   `Authorization: <authorizationId>` (**cru, sem "Bearer"**),
   `x-site-company-id: 4` (ExpressodoSul) →
   `{"access_token":"6fad…","token_type":"access_token","expires_in":3600}` (HTTP 201).

Todos os chamadas EXT levam os headers `client_id` (o `#clientId`),
`access_token` (header próprio, não Authorization) e `x-site-company-id`.
`getRoutes`/`getVehicles` adicionam `version: "2"`.

### Endpoints de dados (a BFF em si)

| Uso | Chamada | Shape |
|---|---|---|
| Cidades (autocomplete de ORIGEM) | `GET /place/v1/searchOrigin` | `result[]` = **358 locais**: `{id, city, state, address, latitude, longitude, typeOfBoarding ("Terminal Rodoviario" / "Ponto Externo" / "Localidade de Grupo"), providerId}`. Lista estática de todo o grupo — funciona como a tabela de lookup do QPX. |
| Cidades (autocomplete de DESTINO) | `GET /place/v1/searchDestination?originId=<id>` | `result[]` filtrado por origem (ex.: POA → 14 destinos). Sem parâmetro → `result: null`. |
| **Busca de horários/preço** | `POST /route/v1/getRoutes` | ver abaixo |
| Mapa de poltronas | `POST /vehicle/v1/getVehicles` body `{token, SalePlatform}` | `result.seatMap` — o `token` é o JWT por serviço (a cadeia de booking inteira vai nesses tokens; FindBus não precisa — só trechos) |

**`POST /route/v1/getRoutes`** — o alvo:

```json
{"origin": 15921, "destination": 12722, "departureDate": "2027-01-09",
 "availability": true, "SalePlatform": "SITES-UTP"}
```

headers + `version: "2"` → 200, envelope:

```json
{"success": true,
 "result": {"origin": {"id":15921,"city":"PORTO ALEGRE (RODOVIARIA) - RS","state":"RS"},
            "destination": {…}, "date": "2027-01-09T00:00:00",
            "schoolPass": {"isEligible": false, "gratuityType": 17},
            "lowestPrice": 284.99,
            "servicesList": [ … 6 serviços … ]}}
```

Cada serviço (`s3_getroutes.json`):

```json
{"serviceId":"31926","routeId":16331,"brandId":3,"group":"AUTOV",
 "originDesc":"Porto Alegre","destinationDesc":"Curitiba",
 "departureDate":"2027-01-09T09:00:00","arrivalDate":"2027-01-09T22:30:00",
 "duration":{"hours":13,"minutes":30,"seconds":0},
 "class":"CONV. DD","company":"AUTO VIACAO CATARINENSE LTDA","companyId":3,
 "price":284.99,"priceWithDiscount":null,"freeSeats":30,"totalSeats":52,
 "connection":null,"km":749.56,"cnpj":"82647884000135","sell":false,
 "tokens":["eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.…"]}
```

- **Horário + preço + empresa + assentos + km + classe** — trechos completos para o grafo.
- `connection: null` = trecho direto; quando há conexão, o serviço traz o bloco
  `connection` (o front filtra `removeConnections`).
- `tokens[]` = JWTs HS256 **assinados pelo servidor** (payload embute
  Origin/Destination/Service/RouteDate/Price/Class/Company + `Cnpj`) — usados em
  `getVehicles`/`transactSeat`/`confirmsale`. FindBus só lê; a deep-link de
  booking resolve o caminho humano.
- Validação ASP.NET Core honesta: `destination: null` → 400
  `"The JSON value could not be converted to System.Int32. Path: $.destination"`
  (`s2_getroutes.json` no dump do 400).

## Sonda viva (a rota do alvo não é do tronco — trocada por rota real)

Rota pedida pela onda: **POA → Caxias do Sul** — **não existe na rede do
operador**: `searchDestination?originId=15921` lista 14 destinos de POA
(São Paulo, Balneário Camboriú, Belo Horizonte, Biguaçu, Blumenau, Campinas,
Curitiba, Itajaí, Jaraguá do Sul, Joinville, Juiz de Fora, Piçarras,
Ribeirão Preto) — **Caxias do Sul não está** (o grupo faz tronco, não o
circuito curto de RS; os "onibus de 1h em 1h" do usuário continuam fora deste
alvo). Sonda executada na rota real do tronco: **POA → Curitiba, 2027-01-09**:
**6 serviços** (3 de ida 09:00→22:30 e 3 noturnas 19:30→08:00 +
21:15→09:15; CONV. DD R$284.99 / SEMILTO. DD R$289.99 / CAMA R$489.99–509.99),
todos operados pela **Catarinense** (marca-irmã do grupo — a plataforma
agrega a frota do grupo, não só "Expresso do Sul").

## Anti-bot

- Nenhum challenge observado (sem DataDome/Cloudflare/captcha/WS): site atrás
  de CloudFront+ALB, API ASP.NET Core sem rate-wall visível nas 8 chamadas de
  dados.
- A única "porta" é o token `client_credentials` (2 requests por hora, TTL
  3600s) — **zero credencial de usuário**, ideal para cache de processo.
- `availability: true` + `freeSeats` no corpo da resposta (mesma natureza do
  QPX `availableSeats`).

## Decisões de implementação (para a onda R1 — não feitas aqui)

- **Módulo novo** `src/scrapers/jcatlm_bff.py` (curl_cffi, zero dep nova):
  - **handshake de auth com TTL** (padrão O8 do `napi_shared.GuestSessionCache`):
    `authorization.json` + `/oauth/v3/login` por `x-site-company-id`, cache de
    processo ~55min; `access_token` no header próprio `access_token`.
  - **Cidades (cache de processo/disco)**: `GET /place/v1/searchOrigin` (358
    lugares estáticos do grupo — TTL 30d, padrão `_CITY_ID_CACHE` do FlixBus).
    Match por `city` (nomes com sufixo `- Todos` / `Terminal Rodoviario`;
    `typeOfBoarding` discrimina terminal × ponto externo). Destinos por origem
    vêm de `searchDestination?originId=` — mas para o grafo **a busca direta em
    `getRoutes` basta** (a rota de volta do combo resolve a direção).
  - **Parser `getRoutes`**: trechos = `servicesList` c/ `connection == null`
    (conexões ficam fora no 1º recorte, igual ao filtro `removeConnections` do
    front); data-local do serviço no `departureDate` (guard T4/P2 — dia da
    operadora); preço = `price` (+ `priceWithDiscount` quando não nulo — a
    política de desconto fica documentada no parser); duplicatas por
    `(empresa, saída, chegada, classe, preço)`; `shape_fingerprint` das
    chaves do service (padrão T1/O18 `make_shape_fingerprint`).
  - **Deep-link de booking** (aditivo em `src/utils/booking_urls.py`):
    `https://www.expressodosul.com.br/resultado-de-busca?origem_id=<id>&destino_id=<id>&data_ida=<DDMMYYYY>&num_psgr=1`
    (nomes confirmados no bundle: `getPromotionParam('origem_id'|'destino_id'|'data_ida'|'data_volta'|'num_psgr')`;
    `parseDateDeepLinkFormat` aceita 8 dígitos `DDMMYYYY` → ISO).
  - **Knob multi-marca**: `x-site-company-id` (2=1001, 3=Catarinense,
    4=ExpressodoSul, 6=RápidoRibeirão, 7=Cometa) — 1 BFF cobre o tronco do
    grupo em SP/PR/RS/SC/MG; cada white-label do grupo usa o MESMO
    `api.jcatlm.com.br`. Expandir as 5 marcas = 5 linhas de config (mesmo
    módulo, `rootPath`/`clientId` por marca lidos do HTML de cada skin).
- **Fallback browser**: Camoufox + formulário humano da home
  (autocomplete jQuery UI + datepicker + modal de passageiro) — o caminho
  BFF segue sendo o 1º (idiom da casa, `_bff_first_search` de `base.py`).

## Zero rede nos testes

Teste hermetico padrão: mockar o `_http` do módulo (padrão `test_queropassagem_bff.py`);
amostra = `s3_getroutes.json` encurtada (6→2 serviços) + 1 página de
`searchOrigin` (358→6). Cache de auth/disco isolada em `tmp_path`.

## Registro de requests vivos (transparência do teto de sonda)

Teto da onda: ~15. Conte honesto (assets estáticos + handshakes repetidos):
site home (1) · clientlibs (4, incluindo 1 vazio) · `authorization.json` ×3
(6,10,14) · `/oauth/v3/login` ×3 (7,11,15) · `searchOrigin` (8) ·
`searchDestination` sem parâmetro (9, `result: null`) ·
`searchDestination?originId=15921` (12) · `getRoutes` com `destination: null`
(13, 400 esperado — prova do contrato) · `getRoutes` real (16) · página
`/resultado-de-busca` (17). **Total 17** — 2 acima do teto, todos em
handshake/validação de contrato (o handshake é inerte; o custo real de dados
foi 5). Ritmo: pausas 2–3s entre chamadas de dados, zero burst.

## Artefatos de sonda (debug, gitignored — `data/debug_*`)

- `data/debug_recon_expresso_do_sul/home.html` — home viva (inputs ocultos)
- `data/debug_recon_expresso_do_sul/jca-v2_site.min.js` — bundle 2.2 MB (a
  mineração do bundle veio daqui)
- `data/debug_recon_expresso_do_sul/s1_authorization.json`, `s1_oauth.json`,
  `s1_search_origin.json` (358 origens), `s1_getroutes_body.json`
- `data/debug_recon_expresso_do_sul/s2_search_destination.json` (14 destinos de POA),
  `s2_getroutes.json` (o 400 de validação Int32)
- `data/debug_recon_expresso_do_sul/s3_getroutes_body.json`,
  `s3_getroutes.json` (**6 serviços POA→Curitiba 09/01/2027 — a evidência**)
- `data/debug_recon_expresso_do_sul/results_page.html` — `/resultado-de-busca` 200
- `data/debug_recon_expresso_do_sul/probe1_bff.py`, `probe2_routes.py`,
  `probe3_getroutes.py` — scripts de sonda

## VEREDITO: `bff_viavel`

Venda online confirmada; API JSON de 3º mundo completo (cidades →
horários+preço por data); auth 2-passos sem credential de usuário;
anti-bot ausente; trechos com todos os campos do grafo. A única ressalva é
operacional (token por hora, TTL curto) — resolvida com cache de processo.
Bônus para a meta de "cobertura gigantesca": o mesmo `api.jcatlm.com.br`
serve as 5 marcas do grupo JCA (tronco SP/PR/RS/SC/MG) por `x-site-company-id`.
