/**
 * P5/PD-2 — dicionário pt-BR (fonte da verdade das chaves).
 * As chaves cobrem a home (labels, botões, estados, mensagens de erro,
 * link de privacidade) e a página /privacidade.
 *
 * Regra: dados de rota/preços NÃO são traduzidos — a formatação BRL
 * (R$ e vírgula decimal) e a hora/data pt-BR permanecem como estão.
 * Interpolações: {chave} substituída via t(key, { vars }).
 */
export const pt = {
  /* ── seletor de idioma ── */
  'lang.aria': 'Selecionar idioma',
  'lang.pt': 'PT',
  'lang.en': 'EN',

  /* ── header home ── */
  'home.subtitle': 'Passagens de ônibus',
  /* M1 — link do header p/ a página /monitor (3 painéis ao vivo). */
  'home.monitor': 'Monitor',
  'home.monitorAria': 'Abrir o monitor ao vivo das buscas',
  'health.online': 'Sistema online',
  'health.offline': 'API indisponível',
  'health.checking': 'Verificando sistema…',
  'theme.toggleAria': 'Alternar tema',

  /* ── hero ── */
  'hero.kicker': 'Encontre seu caminho',
  'hero.titleA': 'A melhor rota',
  'hero.titleB': 'começa aqui.',
  'hero.subtitle': 'Compare passagens de diversas empresas em segundos. Menos ruído, mais viajem.',

  /* ── card de busca ── */
  'search.kicker': 'Planejar viagem',
  'search.roundTrip': 'Ida & volta',
  'search.origin': 'Origem',
  'search.destination': 'Destino',
  'search.originPlaceholder': 'Ex: São Paulo',
  'search.destinationPlaceholder': 'Ex: Curitiba',
  'search.swapAria': 'Inverter origem e destino',
  'date.departure': 'Data de ida',
  'date.return': 'Data de volta',
  'date.today': 'Hoje',
  'date.tomorrow': 'Amanhã',
  'date.plus7': '+7 dias',
  'date.plus30': '+30 dias',
  'date.select': 'Selecionar data',
  'date.selectWith': 'Selecionar {label}',
  'date.other': 'Outra data',
  'date.close': 'Fechar',
  /* T20 — barra de min-preço por dia dentro da grade (GET /api/prices/calendar) */
  'date.pricesTitle': 'Menor preço por dia',
  'date.pricesAria': 'Menor preço por dia dos próximos 14 dias',
  'date.pricesLoading': 'Carregando preços…',
  'search.returnAfterDeparture': 'A data de volta deve ser posterior à data de ida.',
  /* T10/T18 — nº de passageiros (1..9; default 1 = comportamento antigo). */
  'search.passengers': 'Passageiros',
  'search.passengersAria': 'Número de passageiros',
  'feature.direct': 'Rotas diretas',
  'feature.fast': 'Conexões rápidas',
  'feature.free': 'Busca grátis',
  'feature.operator': 'Compra no site da operadora',
  'search.button': 'Buscar passagens',
  'search.loading': 'Buscando passagens...',
  'search.cancel': 'Cancelar busca',
  'search.errorOriginDestination': 'Por favor, preencha origem e destino.',
  'search.errorDepartureDate': 'Selecione a data de ida.',
  'search.errorReturnBefore': 'A data de volta deve ser posterior à data de ida. Ajuste a data e tente de novo.',

  /* ── resultados ── */
  'results.title': 'Resultados',
  'results.ticket': 'passagem',
  'results.tickets': 'passagens',
  'sort.price': 'Menor preço',
  'sort.priceDesc': 'Maior preço',
  'sort.duration': 'Mais rápida',
  'sort.departure': 'Partida cedo',
  'sort.departureDesc': 'Partida tarde',
  'sort.savings': 'Maior economia',
  'filter.all': 'Todas',
  'page.ariaSort': 'Ordenar resultados',
  'page.ariaCompany': 'Filtrar por empresa',
  'page.label': 'Página',
  'page.of': 'de',
  'page.prev': 'Anterior',
  'page.next': 'Próxima',
  /* T23 — faixa de resumo no topo dos resultados (dados da resposta; R$ não é traduzido) */
  'results.summaryLowest': 'Menor preço: R$ {price}',
  'results.summaryOptions': '{n} opções',
  'results.summaryConnections': '{n} com escala',
  'results.summaryCheapestVia': 'mais barato via {source}',
  'results.summaryAria': 'Resumo da busca',
  /* DASHBOARD — painel de histórico de preço (GET /api/prices/history, T7).
     Só as frases mudam: dados (preço BRL "R$ X,XX" e data dd/mm) nunca são
     traduzidos — interpolados iguais nos dois idiomas. */
  'pricehist.title': 'Preços da rota (últimos {days} dias)',
  'pricehist.aria': 'Menor preço por dia da rota nos últimos {days} dias; menor da janela R$ {min} em {day}',
  'pricehist.loading': 'Carregando histórico de preços…',
  'pricehist.minWindow': 'Menor na janela: R$ {price} ({day})',
  'pricehist.vsMedian': 'vs mediana: {delta}%',
  'pricehist.bestDay': 'Viagem mais barata registrada: {day}',
  'pricehist.trend.up': 'subindo',
  'pricehist.trend.down': 'caindo',
  'pricehist.trend.flat': 'estável',
  'pricehist.posture': 'dados locais das suas buscas',

  /* ── busca progressiva (SSE) ── */
  'loading.title': 'Buscando em tempo real',
  'loading.elapsed': 'decorridos',
  'loading.mayTake': 'pode levar até 5 min (buscando nas operadoras)',
  'loading.progress': '{n} resultados encontrados até agora',
  'loading.awaiting': 'aguardando os primeiros resultados…',
  /* Evento `start` do SSE ({ deadline_s }): previsão "até N min" enquanto
     aguarda o 1º resultado; só aparece quando o backend emite o evento. */
  'loading.awaitingDeadline': 'aguardando os primeiros resultados (previsão: até {n} min)…',

  /* ── seção volta ── */
  'return.title': 'Volta',
  'return.searching': 'Buscando rotas de volta',
  'return.found': 'rota de volta encontrada',
  'return.foundMany': 'rotas de volta encontradas',
  'return.timeoutTitle': 'A busca da volta levou mais de 5 minutos',
  'return.failedTitle': 'Não foi possível buscar a volta',
  'return.canceled': 'Busca cancelada — a volta não foi pesquisada.',
  'return.none': 'Nenhuma rota de volta encontrada',
  'return.noneA': 'Não encontramos passagens de',
  'return.noneB': 'para',
  'return.noneC': 'em',

  /* ── erros ── */
  'error.header': 'Não foi possível completar a busca',
  'error.timeout': 'A busca levou mais de 5 minutos e foi cancelada. Tente novamente.',
  'error.network': 'Não foi possível conectar à API. Verifique se o servidor local está no ar (porta 8000) e tente novamente.',
  'error.server': 'Falha ao buscar passagens no servidor. Tente novamente em instantes.',
  'error.generic': 'Erro ao buscar passagens. Tente novamente.',

  /* ── estados vazios / cancelado ── */
  'empty.canceled': 'Busca cancelada',
  'empty.none': 'Sem resultados',
  'empty.canceledTitleA': 'Nada foi concluído',
  'empty.canceledTitleB': 'por enquanto',
  'empty.noneTitleA': 'Nada por aqui',
  'empty.noneTitleB': '— ainda',
  'empty.canceledBody': 'Você cancelou a busca antes do fim. Pode tentar de novo quando quiser.',
  'empty.noneA': 'Não encontramos rotas de',
  'empty.noneB': 'para',
  'empty.noneC': 'em',
  'empty.retryCanceled': 'Tentar de novo',
  'empty.retry': 'Tentar novamente',
  'empty.clear': 'Limpar busca',
  'empty.hint': 'Tente datas próximas ou remova filtros para mais opções.',

  /* ── como funciona ── */
  'how.title': 'Como funciona',
  'how.step1Title': 'Escolha as cidades',
  'how.step1Desc': 'Informe a origem e o destino da sua viagem.',
  'how.step2Title': 'Selecione as datas',
  'how.step2Desc': 'Ida simples ou ida e volta — você decide.',
  'how.step3Title': 'Compare e viaje',
  'how.step3Desc': 'Veja as melhores ofertas das principais empresas.',
  'how.priceNote': 'Preços direto das operadoras',
  'how.buyNote': 'Compra no site da operadora',
  'how.liveNote': 'Atualizado em tempo real',

  /* ── rodapé ── */
  'footer.disclaimer': 'O FindBus busca e compara de graça. A compra das passagens acontece no site da operadora.',
  'footer.privacy': 'Privacidade',
  'footer.aria': 'Rodapé',

  /* ── painel de fontes (GET /api/sources) ── */
  'sources.title': 'Fontes',
  'sources.ok': 'ativo',
  'sources.offline': 'sem coleta recente',
  'sources.disabled': 'desativada',
  'sources.aria': 'Saúde das fontes de busca',
  /* T2 (aditivo): métricas por fonte — só aparecem quando o /api/sources
     traz as chaves (auditoria com path/duration_s). */
  'sources.bffRatio': 'BFF {v}%',
  'sources.p50': 'p50 {v}s',

  /* ── M1 — página /monitor (3 painéis ao vivo: provedores, buscas
     recentes e eventos de auditoria). Frases traduzidas; números, datas
     e nomes de fontes/operadoras NUNCA (regra P5). O estado "ativo" das
     fontes reusa os keys sources.ok/offline/disabled acima. */
  'monitor.title': 'Monitor ao vivo',
  'monitor.back': 'Voltar para a busca',

  /* Painel (a) — PROVEDORES ao vivo (GET /api/sources existente, ~15s). */
  'monitor.providers': 'Provedores ao vivo',
  'monitor.providers.aria': 'Saúde ao vivo dos {n} provedores',
  'monitor.providers.updated': 'atualizado {n}s atrás',
  'monitor.providers.col.name': 'Provedor',
  'monitor.providers.col.status': 'Status',
  'monitor.providers.col.last': 'Última coleta',
  'monitor.providers.col.success': 'Sucesso',
  'monitor.providers.col.p50': 'p50',
  'monitor.providers.col.bff': 'BFF',

  /* Painel (b) — BUSCAS RECENTES (GET /api/searches, em memória; ~10s
     + refresh manual). Responde a "achei 1 resultado, os outros
     falharam?". */
  'monitor.recent': 'Buscas recentes',
  'monitor.recent.aria': 'Buscas recentes registradas pela API (histórico em memória)',
  'monitor.recent.empty': 'Nenhuma busca registrada — o histórico é em memória e some no restart da API',
  'monitor.recent.refresh': 'Atualizar',
  'monitor.recent.expand': 'Detalhar {o} → {d} por fonte',
  'monitor.recent.cached': 'atendida do cache local — nenhuma operadora chamada',
  'monitor.recent.failed': 'busca terminou em erro: {msg}',
  'monitor.recent.total': '{n} resultados',
  'monitor.recent.returnLeg': 'volta: {n} resultados em {d}',
  'monitor.recent.noSources': 'nenhuma chamada por fonte nesta busca',
  /* Vocabulário de status por fonte (o TEXTO carrega a a11y — a cor do
     chip é reforço, nunca o único canal; desconhecido → texto cru). */
  'monitor.status.ok': 'ok',
  'monitor.status.zero': '0 rotas',
  'monitor.status.erro': 'erro',
  'monitor.status.timeout': 'estourou o prazo',
  'monitor.status.pulada': 'pulada',
  'monitor.status.route': '{n} rota',
  'monitor.status.routes': '{n} rotas',

  /* Painel (c) — EVENTOS AO VIVO (GET /api/events, cauda do JSONL; ~30s). */
  'monitor.events': 'Eventos ao vivo',
  'monitor.events.aria': 'Eventos recentes de auditoria do anti-detecção',
  'monitor.events.empty': 'Nenhum evento de auditoria ainda (o arquivo de rotação ainda não existe)',
  'monitor.events.missing': 'faltando: {keys}',
  'monitor.events.drift': 'drift {hash}',

  /* Tempo relativo compartilhado pelos 3 painéis (números nunca
     traduzidos — só a frase). */
  'monitor.rel.now': 'agora',
  'monitor.rel.min': 'há {n} min',
  'monitor.rel.hour': 'há {n} h',
  'monitor.rel.day': 'há {n} d',

  /* ── T19 — chips de buscas salvas (localStorage, teto 8) ── */
  'favorites.title': 'Buscas salvas',
  'favorites.hint': 'Clique para buscar de novo',
  'favorites.aria': 'Buscar de novo {o} para {d}',
  'favorites.chip': '{o} → {d} · {date}',
  'favorites.roundTrip': 'ida & volta',
  'favorites.pax': '{n} pessoas',

  /* ── autocomplete de cidades (CityInput) ── */
  'cities.notfound': 'Nenhuma cidade encontrada, tente outra ortografia',
  'cities.method.substring': 'Correspondência exata',
  'cities.method.alias': 'Correspondência de sinônimo',
  'cities.method.fuzzy': 'Correspondência aproximada',

  /* ── card de resultado (chrome; preços/horários permanecem BRL/pt-BR) ── */
  'card.direct': 'DIRETO',
  'card.connection': 'CONEXÃO VIA {hub}',
  'card.routeDirect': 'Rota direta',
  'card.via': 'Via {hub} ({mins}m escala)',
  'card.alsoIn': 'Também em:',
  'card.bestPrice': 'Melhor Preço',
  'card.details': 'Ver Detalhes e Timeline',
  'card.buyDirect': 'Comprar Passagem Direta',
  'card.leg': '{n}º Trecho',
  'card.legFull': '{n}º Trecho (R$ {price})',
  'card.legTitle': 'Comprar {n}º Trecho ({o} -> {d})',
  'card.bookingWarning': 'Você será redirecionado para o site da operadora para concluir a compra. O FindBus não vende passagens.',
  'card.firstLeg': '1ª Perna',
  'card.arrival': 'Chegada',
  'card.save': 'Economia de R$ {value}',
  'card.closeAria': 'Fechar',
  'card.modalTitle': 'Detalhes da Viagem',
  'card.totalPrice': 'Preço Total',
  'card.saveBadge': 'Economize R$ {value} ({pct}%)',
  'card.reference': 'Preço de referência:',
  'card.perPerson': 'por pessoa',
  'card.departureDate': 'Data de Saída',
  'card.duration': 'Duração',
  'card.departureTime': 'Horário de Saída',
  'card.arrivalTime': 'Horário de Chegada',
  'card.stepsTitle': 'Passo a Passo da Viagem ({n} Trechos)',
  'card.hubBadge': 'Rota com Escala em {city}',
  'card.step': 'Passo {n}',
  'card.until': 'até',
  'card.soldBy': 'Vendido por:',
  'card.buyLeg': 'Comprar {n}º Trecho',
  'card.hubStop': 'Escala no Terminal de {city}',
  'card.waitTime': 'Tempo de espera: {n} minutos',
  'card.shortConnection': 'Conexão Curta',
  'card.safeTime': 'Tempo Seguro',
  'card.stopsTitle': 'Paradas intermediárias',
  'card.buyEachPrefix': 'Para completar esta viagem,',
  'card.buyEachStrong': 'compre os {n} trechos individualmente',
  'card.buyEachSuffix': '— cada um no site da respectiva operadora. O FindBus não vende passagens. Se o navegador bloquear as {n} abas, use o botão de cada trecho acima.',
  'card.buyAll': 'Comprar Todos os Trechos (Abrir {n} Abas)',
  'card.goBuy': 'Ir para Compra',
  'card.closeEsc': 'Fechar (ESC)',
  /* T3 (aditivo) — comodidades/terminal/desconto/export ICS (dados não são traduzidos) */
  'card.amenitiesMore': '+{n}',
  'card.terminal': 'Sai de {name}',
  'card.ics': 'Exportar .ics',
  'card.icsAria': 'Exportar itinerário em .ics',

  /* ── página /privacidade ── */
  'privacy.back': 'Voltar para a busca',
  'privacy.kicker': 'Privacidade',
  'privacy.kickerTop': 'Aviso de privacidade',
  'privacy.title': 'Seus dados ficam na sua máquina.',
  'privacy.subtitleA': 'O FindBus é',
  'privacy.subtitleB': ': as buscas rodam no seu computador. Esta página diz o que é gerado, para onde vai e como apagar tudo — sem enrolação.',
  'privacy.localFirst': 'local-first',
  'privacy.s1Kicker': 'Nada de rastreamento',
  'privacy.s1Title': 'Sem cookies, sem cadastro, sem servidor nosso',
  'privacy.s1p1': 'A webapp não usa cookies, não rastreia e não envia seus dados a nenhum servidor. Não existe cadastro — não coletamos nome, e-mail, telefone ou localização.',
  'privacy.s1p2a': 'Os resultados que você vê são',
  'privacy.s1p2aStrong': 'raspados de sites públicos',
  'privacy.s1p2aB': 'das operadoras (ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson e BlaBlaCar) e não passam por nenhum servidor do FindBus.',
  'privacy.s2Kicker': 'No seu computador',
  'privacy.s2Title': 'O que é gerado (só em data/ do projeto)',
  'privacy.s2IntroA': 'Tudo que existe em disco fica na pasta',
  'privacy.s2IntroB': 'do repositório, em três tipos de arquivo:',
  'privacy.s2Item1': 'cache de preços/horários das operadoras, com validade de 6h',
  'privacy.s2Item2': 'estado anti-detecção: pool de saídas IP, identidades sintéticas de navegador, eventos de rotação — sem nenhum dado seu',
  'privacy.s2Item3': 'perfis de navegador (cookies das operadoras) para acelerar buscas repetidas',
  'privacy.s2Why': 'Para quê:',
  'privacy.s2WhyText': 'para coletar passagens nas operadoras sem ser bloqueado.',
  'privacy.s2Where': 'Para onde vai:',
  'privacy.s2WhereText': 'nada sai para servidor nosso.',
  'privacy.s3Kicker': 'Seja transparente',
  'privacy.s3Title': 'Seu IP público pode ser visto por terceiros',
  'privacy.s3CalloutStrong': 'Quando o pool de proxies grátis está ativo, o IP público da sua máquina é visível para os relés de proxy (terceiros que podem registrá-lo) e para as listas públicas de onde o pool é colhido.',
  'privacy.s3CalloutText': 'Não encaminhe dados sensíveis por esse caminho — o FindBus só trafega buscas de passagem por sites públicos.',
  'privacy.s3SetA': 'Você pode desligar o pool de proxies e sair pela sua própria conexão: basta setar',
  'privacy.s3SetB': 'em',
  'privacy.s3Direct': '(“modo direct” — menos terceiros, porém a operadora vê seu IP residencial).',
  'privacy.s3CaptchaA': 'Se você configurar o solver de CAPTCHA opcional',
  'privacy.s3CaptchaB': 'via',
  'privacy.s3CaptchaC': ', os desafios de CAPTCHA são enviados a esse serviço. Sem a chave, o fluxo não sai da sua máquina.',
  'privacy.s4Kicker': 'LGPD',
  'privacy.s4Title': 'Base legal e retenção',
  'privacy.s4p1a': 'Base legal (LGPD):',
  'privacy.s4p1b': 'legítimo interesse do titular na busca local de preços, com minimização — nenhum dado de contato é tratado, e preços/horários das operadoras não são dados pessoais.',
  'privacy.s4p2a': 'Retenção:',
  'privacy.s4p2b': 'o cache expira em 6h; saídas mortas de proxy expiram em 48h. Para o resto (estado stealth e perfis de browser), recomenda-se apagar a cada ~30 dias sem uso.',
  'privacy.s5Kicker': 'Seu direito',
  'privacy.s5Title': 'Como apagar tudo',
  'privacy.s5IntroA': 'Um comando apaga',
  'privacy.s5IntroB': 'e os caches',
  'privacy.s5IntroC': '— nada fica em nuvem, o esquecimento é imediato e local:',
  'privacy.s5ManualA': 'Manualmente (Linux/macOS):',
  'privacy.footerDoc': 'Documento completo no repositório: docs/privacy.md',
  'privacy.footerHome': 'Início',
} as const;

export type Messages = { [K in keyof typeof pt]: string };
export type MessageKey = keyof Messages;
