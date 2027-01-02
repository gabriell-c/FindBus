/**
 * P5/PD-2 — dicionário EN. Mesma forma de `pt` (a fonte das chaves).
 * Preços/horários de rota NÃO são traduzidos aqui: a formatação BRL
 * (R$ + vírgula decimal) e a data pt-BR permanecem em todo o app.
 */
import type { Messages } from './pt';

export const en: Messages = {
  /* ── language selector ── */
  'lang.aria': 'Select language',
  'lang.pt': 'PT',
  'lang.en': 'EN',

  /* ── header ── */
  'home.subtitle': 'Bus tickets',
  /* M1 — header link to the /monitor page (3 live panels). */
  'home.monitor': 'Monitor',
  'home.monitorAria': 'Open the live search monitor',
  'health.online': 'System online',
  'health.offline': 'API unavailable',
  'health.checking': 'Checking system…',
  'theme.toggleAria': 'Toggle theme',

  /* ── hero ── */
  'hero.kicker': 'Find your way',
  'hero.titleA': 'The best route',
  'hero.titleB': 'starts here.',
  'hero.subtitle': 'Compare tickets from many operators in seconds. Less noise, more travel.',

  /* ── search card ── */
  'search.kicker': 'Plan your trip',
  'search.roundTrip': 'Round trip',
  'search.origin': 'From',
  'search.destination': 'To',
  /* Cidades do dataset BR (5.555 municípios) — nomes próprios, sem tradução;
     os exemplos espelham o pt (cidades fora do dataset não seriam achadas). */
  'search.originPlaceholder': 'e.g. São Paulo',
  'search.destinationPlaceholder': 'e.g. Curitiba',
  'search.swapAria': 'Swap origin and destination',
  'date.departure': 'Departure date',
  'date.return': 'Return date',
  'date.today': 'Today',
  'date.tomorrow': 'Tomorrow',
  'date.plus7': '+7 days',
  'date.plus30': '+30 days',
  'date.select': 'Select date',
  'date.selectWith': 'Select {label}',
  'date.other': 'Another date',
  'date.close': 'Close',
  /* T20 — min-price-per-day bar inside the grid (GET /api/prices/calendar) */
  'date.pricesTitle': 'Lowest price per day',
  'date.pricesAria': 'Lowest price per day for the next 14 days',
  'date.pricesLoading': 'Loading prices…',
  'search.returnAfterDeparture': 'The return date must be after the departure date.',
  /* T10/T18 — number of passengers (1..9; default 1 = old behavior). */
  'search.passengers': 'Passengers',
  'search.passengersAria': 'Number of passengers',
  'feature.direct': 'Direct routes',
  'feature.fast': 'Fast connections',
  'feature.free': 'Free search',
  'feature.operator': 'Buy at the operator’s site',
  'search.button': 'Search tickets',
  'search.loading': 'Searching…',
  'search.cancel': 'Cancel search',
  'search.errorOriginDestination': 'Please fill in origin and destination.',
  'search.errorDepartureDate': 'Select a departure date.',
  'search.errorReturnBefore': 'The return date must be after the departure date. Adjust the dates and try again.',

  /* ── results ── */
  'results.title': 'Results',
  'results.ticket': 'ticket',
  'results.tickets': 'tickets',
  'sort.price': 'Lowest price',
  'sort.priceDesc': 'Highest price',
  'sort.duration': 'Fastest',
  'sort.departure': 'Earliest departure',
  'sort.departureDesc': 'Latest departure',
  'sort.savings': 'Biggest savings',
  'filter.all': 'All',
  'page.ariaSort': 'Sort results',
  'page.ariaCompany': 'Filter by company',
  'page.label': 'Page',
  'page.of': 'of',
  'page.prev': 'Previous',
  'page.next': 'Next',
  /* T23 — results headline (data from the response; R$ stays BRL) */
  'results.summaryLowest': 'Lowest price: R$ {price}',
  'results.summaryOptions': '{n} options',
  'results.summaryConnections': '{n} with layover',
  'results.summaryCheapestVia': 'cheapest via {source}',
  'results.summaryAria': 'Search summary',
  /* DASHBOARD — price-history panel (GET /api/prices/history, T7).
     Only the sentences change: data (BRL "R$ X,XX" prices and dd/mm dates)
     is never translated — interpolated identically in both languages. */
  'pricehist.title': 'Route prices (last {days} days)',
  'pricehist.aria': 'Lowest price per day for the last {days} days; lowest in window R$ {min} on {day}',
  'pricehist.loading': 'Loading price history…',
  'pricehist.minWindow': 'Lowest in window: R$ {price} ({day})',
  'pricehist.vsMedian': 'vs median: {delta}%',
  'pricehist.bestDay': 'Lowest recorded price: trip on {day}',
  'pricehist.trend.up': 'rising',
  'pricehist.trend.down': 'falling',
  'pricehist.trend.flat': 'stable',
  'pricehist.posture': 'local data from your searches',

  /* ── progressive search (SSE) ── */
  'loading.title': 'Searching in real time',
  'loading.elapsed': 'elapsed',
  'loading.mayTake': 'can take up to 5 min (searching operators)',
  'loading.progress': '{n} results found so far',
  'loading.awaiting': 'waiting for the first results…',
  /* `start` SSE event ({ deadline_s }): "up to N min" estimate while
     awaiting the first result; only shown when the backend emits it. */
  'loading.awaitingDeadline': 'waiting for the first results (expected: up to {n} min)…',

  /* ── return section ── */
  'return.title': 'Return',
  'return.searching': 'Searching return routes',
  'return.found': 'return route found',
  'return.foundMany': 'return routes found',
  'return.timeoutTitle': 'The return search took more than 5 minutes',
  'return.failedTitle': 'Could not search the return trip',
  'return.canceled': 'Search canceled — the return trip was not searched.',
  'return.none': 'No return routes found',
  'return.noneA': 'We could not find tickets from',
  'return.noneB': 'to',
  'return.noneC': 'on',

  /* ── errors ── */
  'error.header': 'We could not complete the search',
  'error.timeout': 'The search took more than 5 minutes and was canceled. Try again.',
  'error.network': 'Could not reach the API. Check that the local server is running (port 8000) and try again.',
  'error.server': 'Failed to search tickets on the server. Try again in a moment.',
  'error.generic': 'Error while searching tickets. Try again.',

  /* ── empty / canceled states ── */
  'empty.canceled': 'Search canceled',
  'empty.none': 'No results',
  'empty.canceledTitleA': 'Nothing finished',
  'empty.canceledTitleB': 'so far',
  'empty.noneTitleA': 'Nothing here',
  'empty.noneTitleB': '— yet',
  'empty.canceledBody': 'You canceled the search before it finished. You can try again whenever you want.',
  'empty.noneA': 'We could not find routes from',
  'empty.noneB': 'to',
  'empty.noneC': 'on',
  'empty.retryCanceled': 'Try again',
  'empty.retry': 'Try again',
  'empty.clear': 'Clear search',
  'empty.hint': 'Try nearby dates or remove filters for more options.',

  /* ── how it works ── */
  'how.title': 'How it works',
  'how.step1Title': 'Pick the cities',
  'how.step1Desc': 'Tell us the origin and destination of your trip.',
  'how.step2Title': 'Select the dates',
  'how.step2Desc': 'One-way or round trip — you decide.',
  'how.step3Title': 'Compare and travel',
  'how.step3Desc': 'See the best fares from the main operators.',
  'how.priceNote': 'Fares straight from the operators',
  'how.buyNote': 'Buy at the operator’s site',
  'how.liveNote': 'Updated in real time',

  /* ── footer ── */
  'footer.disclaimer': 'FindBus searches and compares for free. You buy the tickets at the operator’s site.',
  'footer.privacy': 'Privacy',
  'footer.aria': 'Footer',

  /* ── sources panel (GET /api/sources) ── */
  'sources.title': 'Sources',
  'sources.ok': 'active',
  'sources.offline': 'no recent collection',
  'sources.disabled': 'disabled',
  'sources.aria': 'Health of the search sources',
  /* T2 (additive): per-source metrics — shown only when /api/sources
     carries the keys (audit with path/duration_s). */
  'sources.bffRatio': 'BFF {v}%',
  'sources.p50': 'p50 {v}s',

  /* ── M1 — /monitor page (3 live panels: providers, recent searches,
     audit events). Phrases translated; numbers, dates and
     operator/source names are NEVER (P5 rule). The provider "active"
     state reuses the sources.ok/offline/disabled keys above. */
  'monitor.title': 'Live monitor',
  'monitor.back': 'Back to search',

  /* Panel (a) — LIVE PROVIDERS (existing GET /api/sources, ~15s). */
  'monitor.providers': 'Live providers',
  'monitor.providers.aria': 'Live health of {n} providers',
  'monitor.providers.updated': 'updated {n}s ago',
  'monitor.providers.col.name': 'Provider',
  'monitor.providers.col.status': 'Status',
  'monitor.providers.col.last': 'Last collection',
  'monitor.providers.col.success': 'Success',
  'monitor.providers.col.p50': 'p50',
  'monitor.providers.col.bff': 'BFF',

  /* Panel (b) — RECENT SEARCHES (GET /api/searches, in-memory; ~10s +
     manual refresh). Answers "I got 1 result, did the others fail?". */
  'monitor.recent': 'Recent searches',
  'monitor.recent.aria': 'Recent searches recorded by the API (in-memory history)',
  'monitor.recent.empty': 'No searches recorded — the history is in memory and disappears when the API restarts',
  'monitor.recent.refresh': 'Refresh',
  'monitor.recent.expand': 'Expand {o} → {d} per source',
  'monitor.recent.cached': 'served from local cache — no operator was called',
  'monitor.recent.failed': 'search ended in error: {msg}',
  'monitor.recent.total': '{n} results',
  'monitor.recent.returnLeg': 'return: {n} results on {d}',
  'monitor.recent.noSources': 'no per-source calls on this search',
  /* Per-source status vocabulary (the TEXT carries the a11y — chip color
     is reinforcement, never the only channel; unknown → raw text). */
  'monitor.status.ok': 'ok',
  'monitor.status.zero': '0 routes',
  'monitor.status.erro': 'error',
  'monitor.status.timeout': 'timed out',
  'monitor.status.pulada': 'skipped',
  'monitor.status.route': '{n} route',
  'monitor.status.routes': '{n} routes',

  /* Panel (c) — LIVE EVENTS (GET /api/events, tail of the JSONL; ~30s). */
  'monitor.events': 'Live events',
  'monitor.events.aria': 'Recent anti-detection audit events',
  'monitor.events.empty': 'No audit events yet (the rotation file does not exist yet)',
  'monitor.events.missing': 'missing: {keys}',
  'monitor.events.drift': 'drift {hash}',

  /* Relative time shared by the 3 panels (numbers never translated —
     only the phrasing). */
  'monitor.rel.now': 'now',
  'monitor.rel.min': '{n} min ago',
  'monitor.rel.hour': '{n} h ago',
  'monitor.rel.day': '{n} d ago',

  /* ── T19 — saved-search chips (localStorage, cap 8) ── */
  'favorites.title': 'Saved searches',
  'favorites.hint': 'Click to search again',
  'favorites.aria': 'Search {o} to {d} again',
  'favorites.chip': '{o} → {d} · {date}',
  'favorites.roundTrip': 'round trip',
  'favorites.pax': '{n} pax',

  /* ── city autocomplete (CityInput) ── */
  'cities.notfound': 'No city found, try a different spelling',
  'cities.method.substring': 'Exact match',
  'cities.method.alias': 'Synonym match',
  'cities.method.fuzzy': 'Approximate match',

  /* ── result card (chrome only; prices/times stay BRL/pt-BR) ── */
  'card.direct': 'DIRECT',
  'card.connection': 'CONNECTION VIA {hub}',
  'card.routeDirect': 'Direct route',
  'card.via': 'Via {hub} ({mins}m layover)',
  'card.alsoIn': 'Also available in:',
  'card.bestPrice': 'Best Price',
  'card.details': 'View Details & Timeline',
  'card.buyDirect': 'Buy Direct Ticket',
  'card.leg': 'Leg {n}',
  'card.legFull': 'Leg {n} (R$ {price})',
  'card.legTitle': 'Buy Leg {n} ({o} -> {d})',
  'card.bookingWarning': 'You will be redirected to the operator’s site to complete the purchase. FindBus does not sell tickets.',
  'card.firstLeg': '1st Leg',
  'card.arrival': 'Arrival',
  'card.save': 'Savings R$ {value}',
  'card.closeAria': 'Close',
  'card.modalTitle': 'Trip Details',
  'card.totalPrice': 'Total Price',
  'card.saveBadge': 'Save R$ {value} ({pct}%)',
  'card.reference': 'Reference price:',
  'card.perPerson': 'per person',
  'card.departureDate': 'Departure Date',
  'card.duration': 'Duration',
  'card.departureTime': 'Departure Time',
  'card.arrivalTime': 'Arrival Time',
  'card.stepsTitle': 'Step-by-Step Trip ({n} Legs)',
  'card.hubBadge': 'Route with Layover in {city}',
  'card.step': 'Step {n}',
  'card.until': 'to',
  'card.soldBy': 'Sold by:',
  'card.buyLeg': 'Buy Leg {n}',
  'card.hubStop': 'Layover at {city} Terminal',
  'card.waitTime': 'Waiting time: {n} minutes',
  'card.shortConnection': 'Short Connection',
  'card.safeTime': 'Safe Time',
  'card.stopsTitle': 'Intermediate stops',
  'card.buyEachPrefix': 'To complete this trip,',
  'card.buyEachStrong': 'buy the {n} legs individually',
  'card.buyEachSuffix': '— each at its respective operator’s site. FindBus does not sell tickets. If the browser blocks the {n} tabs, use the button on each leg above.',
  'card.buyAll': 'Buy All Legs (Open {n} Tabs)',
  'card.goBuy': 'Go to Checkout',
  'card.closeEsc': 'Close (ESC)',
  /* T3 (additive) — amenities/terminal/discount/ICS export (data is not translated) */
  'card.amenitiesMore': '+{n}',
  'card.terminal': 'Departs from {name}',
  'card.ics': 'Export .ics',
  'card.icsAria': 'Export itinerary as .ics',

  /* ── /privacy page ── */
  'privacy.back': 'Back to search',
  'privacy.kicker': 'Privacy',
  'privacy.kickerTop': 'Privacy notice',
  'privacy.title': 'Your data stays on your machine.',
  'privacy.subtitleA': 'FindBus is',
  'privacy.subtitleB': ': searches run on your computer. This page explains what is generated, where it goes and how to delete it all — no fluff.',
  'privacy.localFirst': 'local-first',
  'privacy.s1Kicker': 'No tracking',
  'privacy.s1Title': 'No cookies, no sign-up, no server of ours',
  'privacy.s1p1': 'The webapp uses no cookies, does not track you and sends your data to no server. There is no sign-up — we do not collect name, email, phone or location.',
  'privacy.s1p2a': 'The results you see are',
  'privacy.s1p2aStrong': 'scraped from public operator websites',
  'privacy.s1p2aB': '(ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson and BlaBlaCar) and never pass through a FindBus server.',
  'privacy.s2Kicker': 'On your computer',
  'privacy.s2Title': 'What is generated (only in the project’s data/)',
  'privacy.s2IntroA': 'Everything on disk lives in the',
  'privacy.s2IntroB': 'folder of the repository, in three file types:',
  'privacy.s2Item1': 'cache of operator fares/schedules, valid for 6h',
  'privacy.s2Item2': 'anti-detection state: IP exit pool, synthetic browser identities, rotation events — no data of yours',
  'privacy.s2Item3': 'browser profiles (operator cookies) to speed up repeated searches',
  'privacy.s2Why': 'Why:',
  'privacy.s2WhyText': 'to collect tickets from operators without being blocked.',
  'privacy.s2Where': 'Where it goes:',
  'privacy.s2WhereText': 'nothing leaves your machine.',
  'privacy.s3Kicker': 'Be transparent',
  'privacy.s3Title': 'Your public IP may be seen by third parties',
  'privacy.s3CalloutStrong': 'When the free proxy pool is active, your machine’s public IP is visible to the proxy relays (third parties that may log it) and to the public lists the pool is harvested from.',
  'privacy.s3CalloutText': 'Do not send sensitive data through that path — FindBus only carries ticket searches to public sites.',
  'privacy.s3SetA': 'You can turn off the proxy pool and exit through your own connection: just set',
  'privacy.s3SetB': 'in',
  'privacy.s3Direct': '(“direct mode” — fewer third parties, but the operator sees your residential IP).',
  'privacy.s3CaptchaA': 'If you configure the optional CAPTCHA solver',
  'privacy.s3CaptchaB': 'via',
  'privacy.s3CaptchaC': ', CAPTCHA challenges are sent to that service. Without the key, the flow never leaves your machine.',
  'privacy.s4Kicker': 'LGPD',
  'privacy.s4Title': 'Legal basis and retention',
  'privacy.s4p1a': 'Legal basis (LGPD):',
  'privacy.s4p1b': 'the data subject’s legitimate interest in local price search, with minimization — no contact data is processed, and operator fares/schedules are not personal data.',
  'privacy.s4p2a': 'Retention:',
  'privacy.s4p2b': 'the cache expires in 6h; dead proxy exits expire in 48h. For the rest (stealth state and browser profiles), deleting after ~30 days of no use is recommended.',
  'privacy.s5Kicker': 'Your right',
  'privacy.s5Title': 'How to delete everything',
  'privacy.s5IntroA': 'One command deletes',
  'privacy.s5IntroB': 'and the caches',
  'privacy.s5IntroC': '— nothing stays in the cloud, forgetting is immediate and local:',
  'privacy.s5ManualA': 'Manually (Linux/macOS):',
  'privacy.footerDoc': 'Full document in the repository:',
  'privacy.footerHome': 'Home',
} as const;
