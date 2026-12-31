# Privacidade & LGPD — FindBus

> Versão curta e leiga: página `/privacidade` da webapp (`webapp/pages/privacidade.tsx`).
> Este documento é a versão completa (aviso + política de retenção + modo de baixo
> rastreamento). Nada aqui é enviado a servidor — tudo é local.

---

## 1. Aviso de privacidade

**O FindBus é local-first: as buscas rodam na sua máquina.** A webapp não usa
cookies, não rastreia e não envia seus dados a nenhum servidor; não existe
cadastro, então não coletamos nome, e-mail, telefone ou localização. Os
resultados exibidos são **raspados de sites públicos** das operadoras
(ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson, BlaBlaCar) — o
projeto não publica nem armazena dados que não estejam já no site público de
cada operadora.

### O que é gerado no seu computador (só em `data/` do repositório)

| Item | Caminho | O que é |
|---|---|---|
| Cache de preços/horários | `data/scraper_cache.db` (+ `*.db` em `data/`) | Resultados das operadoras, com TTL de 6h (`scraping.cache_ttl_hours`) |
| Estado anti-detecção | `data/stealth_state/` | Pool de saídas IP (`pool.json`), identidades sintéticas de navegador (`identities/`), pares IP↔identidade, suspeitas e o log de rotações (`rotation_events.jsonl`) — **sem nenhum dado seu** |
| Perfis de navegador | `data/browser_profile/` | Cookies das OTAs por fonte, para acelerar buscas repetidas |
| Artefatos de debug | `data/*.html`, `data/*.log` | Dumps de página/log de depuração dos scrapers (gerados em sessões de desenvolvimento) |
| Cache de coleta | `data/malhas_cache.json` | Cache das malhas IBGE usado pelos scripts one-shot de `backend/scripts/` (sem uso no fluxo normal da busca) |

### Por quê e para onde vai

- **Por quê:** para coletar passagens nas operadoras sem ser bloqueado.
- **Para onde:** nada sai para servidor nosso (não existe servidor nosso).
- **Atenção — IP público:** quando o pool de **proxies grátis** está ativo,
  **o seu IP público é visível para os relés** de terceiros (e para as APIs
  de colheita de listas — `proxyscrape`/`monosans`), que podem registrá-lo.
  Não encaminhe dados sensíveis por esse caminho; o FindBus trafega apenas
  buscas de passagem por sites públicos. Você pode desligar o pool de
  proxies e sair pela sua própria conexão (ver §3).
- **CAPTCHA opcional:** se você configurar `stealth.captcha_solver: "2captcha"`
  + env `CAPTCHA_API_KEY`, os desafios de CAPTCHA são enviados a esse
  processador terceiro (apenas URL/sitekey da página de challenge). Sem a
  chave, o fluxo não sai da sua máquina.

### Base legal (LGPD)

Legítimo interesse do titular na busca local de preços, com minimização:
nenhum dado de contato é tratado, e os preços/horários das operadoras não
são dados pessoais.

### Como apagar tudo

```bash
findbus wipe          # pede confirmação; ou findbus wipe --yes
```

O comando apaga `data/stealth_state/`, `data/browser_profile/`, os caches
`*.db` em `data/`, os artefatos de debug `data/*.html` e `data/*.log` e
`data/malhas_cache.json` (cache de malhas IBGE dos scripts de coleta) —
**nada fica em nuvem, o esquecimento é imediato e local** (LGPD art. 18 —
direitos de acesso e eliminação: acesso = ler os arquivos locais em `data/`;
eliminação = `findbus wipe`).

Fallback manual, sem o comando:

```bash
rm -rf data/stealth_state data/browser_profile data/*.db data/*.html data/*.log data/malhas_cache.json   # Linux/macOS
# Windows (PowerShell):
Remove-Item -Recurse -Force data\stealth_state, data\browser_profile; Remove-Item -Force data\*.db, data\*.html, data\*.log, data\malhas_cache.json
```

---

## 2. Política de retenção (resumida)

- **Cache de resultados** (`data/*.db`): TTL de **6h** por entrada
  (`scraping.cache_ttl_hours`); entradas expiradas são removidas
  automaticamente (purge).
- **Estado anti-detecção** (`data/stealth_state/`): saídas mortas de proxy
  expiram em **48h** (`stealth.max_pool_age_hours`); o log de eventos rola a
  cada 5.000 linhas (`rotation_events.old.jsonl` permanece até o wipe).
  **Recomenda-se TTL global de ~30 dias**: apagar o diretório a cada 30 dias
  sem uso (`findbus wipe`) — identidade/pares/suspeitas sem essa rotação
  acumulam indefinidamente.
- **Perfis de navegador** (`data/browser_profile/`): cookies das OTAs, **sem
  expiração automática** — recomendar apagar a cada ~30 dias (ou ao trocar de
  máquina/fonte de coleta), por meio do `findbus wipe`.
- **Artefatos de coleta/debug** (`data/*.html`, `data/*.log`,
  `data/malhas_cache.json`): sem expiração técnica — varridos pelo
  `findbus wipe` (o `malhas_cache.json` é consumido apenas pelos scripts
  one-shot de `backend/scripts/`).
- **O que é permanente (e por quê):**
  - `data/cidades_brazil.json` e `config/` — dados públicos versionados no
    repositório, sem dados pessoais: não há retenção a tratar.
  - O log de auditoria rolado (`rotation_events.old.jsonl`) e as identidades/
    pares/suspeitas — permanecem **até** o `findbus wipe` para preservar o
    audit trail da rotação; são a única parte que precisa de limpeza
    periódica por política (não por expiração técnica).
- **Direitos do titular (LGPD art. 18):** acesso = os arquivos locais acima;
  eliminação = apagar os itens listados (ou `findbus wipe`). Como nada é
  enviado a nuvem, o esquecimento é imediato e local.

---

## 3. Modo de baixo rastreamento ("direct")

O pool de proxies grátis é a única parte que expõe o seu IP público a
terceiros. Para não usá-lo, desligue o stealth e saia pelo seu próprio IP:

```yaml
# config/default_settings.yaml
stealth:
  enabled: false   # modo "direct": sem pool de proxy e sem identidades sintéticas
```

- **Como funciona:** `begin_search` devolve a sessão de saída `"direct"`
  (sem proxy, sem identidade) — a busca sai pela sua própria conexão; o
  ritmo humano do pacer continua valendo. `findbus prewarm` passa a não
  ser necessário (não há pool para aquecer).
- **Trade-off:** as operadoras passam a ver o seu IP residencial direto —
  o risco de **bloqueio do seu IP** é maior, em troca de **zero exposição
  a relés de terceiros** e de menos estado gerado em `data/` (sem
  `pool.json`, sem pares). Escolha por perfil de uso: `direct` para uso
  pontual/baixo volume; stealth completo para volume alto.
- Com `stealth.enabled: false`, a retenção também encolhe: ficam só o cache
  `*.db` (TTL 6h) e os cookies do browser profile (se a coleta usar browser)
  — `findbus wipe` continua cobrindo tudo.
