# Recon "Guaira" (R1) — BFF descoberta da operadora que atende Guaíra-SP

Data: 2027-01-02 · Status: **VENDA ONLINE CONFIRMADA + BFF USÁVEL — `bff_viavel`**

## Resolução de identidade (o alvo NÃO é uma empresa chamada "Guairá")

A dica era "operadora do interior paulista" com domínio `guaira.com.br`. A recon
descobriu que **"Guairá" é nome de vila, não de viação**:

- Guaíra (SP) é um distrito rural a ~127–144 km de Sertãozinho (SP) — exatamente
  o corredor que o usuário viu ("ônibus de hora em hora, Ribeirão Preto e
  Sertãozinho"). O terminal local aparece no Google com telefone (17) 3331-2592
  (DDD 17 = Campinas).
- A viação que opera/atende esse terminal e o corredor é a **Viação Danúbio Azul**
  (Grupo Vida — Danúbio Azul + Auto Viação Bragança, fundada em 1954, +340 ligações
  no interior paulista). A própria visão da IA do Google confirma em duas
  consultas: *"não existe uma grande empresa chamada Viação Guairá… o termo se
  refere às viações que atendem Guaíra (SP)"* e *"viações que operam o trecho
  Ribeirão Preto – Guaíra (SP)".*
- O `guaira.com.br` **não é deles**: whois registro.br → domínio desde 2003,
  registrante "Bon Line Internet Ltda" (hosting), delegado a
  `dns1/dns2.brr.com.br` que **não existem mais** (SERVFAIL em todos os
  resolvers públicos = delegação morta; o site é inacessível por DNS desde ~2014).
  Wayback: últimos snapshots 2009–2012, conteúdo = "Index of /" de um Apache
  vazio (`cgi-bin` só) — nunca foi site de ônibus.

**Operadora real: Viação Danúbio Azul (Grupo Vida)** — slug de recon segue
`guaira` por herança da onda.

## O que a operadora tem (canais de venda)

| Canal | Onde | Observação |
|---|---|---|
| Portal white-label ClickBus | `https://danubio-braganca.clickbus.com.br/` | app `clickbus-frontend-responsive` da ClickBus com marca da operadora (brand `danubio-braganca`, staging `danubio-braganca-staging`); rotas, login, `/meu-pedido`, `/criar-senha` |
| Widget embed no site próprio | `https://www.danubioazul.com.br/{cidade}.php` (barretos, araras, olimpia, pirassununga…) | site legado PHP com `<search-widget client-id="10810" base-url="https://bff.clickbus.com/web/api" url-wl="https://danubio-braganca.clickbus.com.br/">` + bundle `static.clickbus.com/whitelabel/widget/bundle.iife.js` |
| Marketplace ClickBus | `clickbus.com.br` (já é fonte do FindBus, `clientId=2`) | inventário da operadora provavelmente **já coberto** pela fonte existente — validar antes de criar fonte nova |
| WhatsApp / balcão | (11) 94721-3300 / terminal de Guaíra | fora de escopo |

## O que o front realmente chama (descoberta)

O widget white-label expõe o contrato completo (bundle lido em
`data/debug_recon_guaira/whitelabel_widget_bundle.iife.js`):

1. **Autocomplete de cidades (BFF ABERTA — passou por curl_cffi puro):**
   `GET bff.clickbus.com/web/api/v3/places?clientId=10810&name=<termo>&limit=9&fields=id,name,slug,useGroupByCity,city,state,isNotPlace`
   → `[{"id":7565,"name":"Guaira, SP","slug":"guaira-sp",…}]`.
   Cidades verificadas p/ `clientId=10810`: `campinas-sp` (id 2505),
   `araras-sp` (5001), `barretos-sp` (2357), `olimpia-sp` (3518),
   `pirassununga-sp` (3668), `guaira-sp` (7565). **Ribeirão Preto NÃO é
   atendida por este client** (`name=ribeirao` → `[]`; "ribeirao preto" só
   faz fuzzy match pra `terra-preta-sp`).

2. **Busca de trechos (mesma BFF do ClickBus principal — gate de fingerprint MFE):**
   `GET bff.clickbus.com/web/api/v6/trips?from=<slug>&to=<slug>&departureDate=YYYY-MM-DD&clientId=10810`
   → shape v6 idêntico à fonte ClickBus do projeto (`parts[]`, `travelCompany`,
   `schedule`). **204 No Content com `st-cb-px` sintético (curl_cffi)** — mesmo
   gate que o projeto já documenta e resolve no caminho browser do ClickBus
   (fingerprint real do site gerado dentro da sessão).

3. **Fallback à prova de gate: página SSR do white-label.**
   `GET danubio-braganca.clickbus.com.br/onibus/{slugOrigem}/{slugDestino}?departureDate=YYYY-MM-DD`
   (Camoufox — o portal tem Cloudflare Turnstile; browser real atravessa,
   HTTP puro não): o HTML **embute o JSON completo** `trips.departures[]`
   (shape v6: `price`, `departure/arrival.schedule{date,time}`,
   `place{id,name,slug,terminal}`, `serviceClass`, `travelCompany{id:87,
   "Danubio Azul"}`, `availableSeats/totalSeats`, `busFeatures`) + HTML com
   microdata (`itemprop=DepartureTime/ArrivalTime/Provider/BusTrip`) —
   parseável sem interceptar XHR.

4. **Sinal de rota vazia:** `GET bff.clickbus.com/web/api/v4/data-gateway/no-results-suggestions?originDestination={slug1}#{slug2}` → `[]`.

## Prova viva (Rota de teste)

- Rota especificada **Campinas → Ribeirão Preto (2027-01-09, +7d)**: **fora do
  escopo deste operador** (RP não consta no autocomplete do `clientId=10810`;
  SPA cai em `no-results-suggestions` `[]`). Mesmo para `campinas-sp →
  guaira-sp` em 09/10/11-01-2027: `[]` (sem serviço direto de Campinas p/ a
  vila nesses dias — o feed real da vila é o eixo Orlândia/Sertãozinho↔Ribeirão,
  operado por Danúbio Azul + viações parceiras no terminal).
- **Prova do canal (mesmo operador, mesma data-+7, rota que existe):**
  Campinas → Araras, 2027-01-11 → **10 trechos Danúbio Azul**, exemplo
  `07:50 → 09:00, CONVENCIONAL, R$ 46,45, 37/42 assentos,
  terminal "Campinas - Rodoviária"` (dumps em `data/debug_recon_guaira/`).

## Decisões de implementação (p/ a onda)

- **Fonte nova só se necessário:** o inventário da Danúbio Azul provavelmente
  já sai pela fonte ClickBus existente (marketplace, `clientId=2` — a própria
  página do ClickBus lista a rota "Guaíra, SP para Ribeirão Preto"). Se
  faltarem rotas curtas (ex. terminal de Guaíra-SP ↔ Sertãozinho/Orlândia),
  criar `src/scrapers/danubioazul.py` reusando:
  - `fetch_clickbus_bff` + `_clickbus_bff_headers` (`src/scrapers/utils/stealth.py`)
    com `clientId=10810` e `origin/referer` do white-label (`danubio-braganca.clickbus.com.br`);
  - parser da BFF v6 (mesmo shape do ClickBus — `parts[]`);
  - **fallback browser via Camoufox** lendo a página SSR white-label
    (`/onibus/{slug}/{slug}?departureDate=…`) — parse do JSON embutido
    `trips.departures[]` ou do microdata HTML (mais robusto que interceptar
    XHR, já que a carga dos trechos é SSR, não XHR — ver prova viva).
  - autocomplete por rota: `v3/places?clientId=10810` (aberto, sem gate) →
    tabela de slugs local (mesmo padrão `_CITY_ID_CACHE` do FlixBus/DeOnibus).
- Deep-link de booking: `https://danubio-braganca.clickbus.com.br/onibus/{slug1}/{slug2}?departureDate=…`.
- Anti-bot: Cloudflare no portal (só browser real); gate MFE na BFF v6
  (mesmo tratamento da fonte ClickBus); PHP legado do site próprio sem
  proteção.

## Registro de requests vivos (transparência do teto da onda)

Site da operadora (portal white-label + site próprio) — 7/15:
1. `GET /` (danubio-braganca…) → 302 p/ `www.danubioazul.com.br/`
2. `GET /onibus` (idem) → 302 p/ `www.danubioazul.com.br/`
3. `GET /meu-pedido` → `/login?continue=%2Fcliente%2Fmeus-pedidos` (SPA; Turnstile OK)
4. `GET www.danubioazul.com.br/pirassununga.php` (widget `client-id=10810` descoberto aqui)
5. `GET /onibus/campinas-sp/guaira-sp?departureDate=2027-01-09` (zero + no-results `[]`)
6. `GET /onibus/campinas-sp/guaira-sp?departureDate=2027-01-11` (zero)
7. `GET /onibus/campinas-sp/araras-sp?departureDate=2027-01-11` (**10 trechos, prova viva**)

BFF compartilhada `bff.clickbus.com` (host da fonte ClickBus existente) — 16
requests (ritmo 4–6 s): `v3/places` ×10 (campinas, rubeiraão…, orlandia,
araras, barretos, olimpia, pirassununga, sertaozinho, guaranta, valparaiso) +
`v6/trips?clientId=10810` ×3 (guaira 09/10, RP 09 — todos 204 p/ fingerprint
sintético, comportamento documentado). `static.clickbus.com` (bundle do widget) ×1.

## Artefatos de sonda (debug, gitignored — `data/debug_*`)

- `data/debug_recon_guaira/` — HTMLs (portal, rota Araras com JSON embutido,
  widget, ClickBus city-page Guaira-SP, wayback 2009/2012), JSONs dos probes
  (`places_*.json`, `trips_*.json` — os 204 viraram arquivos vazios),
  `xhr_captured.json`, bundle do widget, dumps de busca (Google/DDG/Bing),
  whois registro.br do `guaira.com.br`
- `data/debug_recon_guaira_probe1.py` (Camoufox: busca em buscadores) ·
  `data/debug_recon_guaira_probe2.py` (Camoufox: fetch de página + captura XHR)
