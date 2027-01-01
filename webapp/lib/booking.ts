/**
 * T3/T22 — regra compartilhada de URL de booking: fonte da verdade é a URL
 * que o backend já montou no padrão do provedor; ausente/inválida → home de
 * busca da operadora (nunca deep-link cego). Usada pelo ResultCard (botões)
 * e pela exportação .ics (webapp/lib/ics.ts) — mesma regra, um lugar só.
 */

export const isUsableBookingUrl = (url?: string): url is string => {
  // Só aceitamos uma URL absoluta de produção, não localhost/dev nem query de busca
  // genérica que redireciona. O backend já entrega a URL no padrão exato do
  // provedor, então confiamos nela.
  if (!url) return false;
  if (/^http:\/\//.test(url)) return false; // nunca um link local (dev)
  if (url.includes('127.0.0.1') || url.includes('localhost')) return false;
  if (!/^https?:\/\//.test(url)) return false;
  return true;
};

// Fallback conservador: quando o backend NÃO enviou booking_url, leva o usuário
// à página de busca da operadora (onde ele completa a busca), em vez de um
// deep-link que pode não resolver. Cada provedor tem a sua.
export const operatorSearchHome = (source: string): string => {
  const src = source.toLowerCase();
  if (src.includes('buser'))
    return 'https://www.buser.com.br/onibus';
  if (src.includes('flixbus'))
    return 'https://www.flixbus.com.br';
  if (src.includes('blablacar'))
    return 'https://www.blablacar.com.br/';
  if (src.includes('deonibus'))
    return 'https://deonibus.com/passagens-de-onibus';
  if (src.includes('queropassagem'))
    return 'https://www.queropassagem.com.br/onibus';
  if (src.includes('buson'))
    return 'https://www.buson.com.br/';
  if (src.includes('busbud'))
    return 'https://www.busbud.com.br/';
  return 'https://www.clickbus.com.br/onibus';
};

export const bookingUrlFor = (source?: string, existing?: string): string => {
  // 1) Fonte da verdade: a URL que o backend já montou no padrão do provedor.
  if (isUsableBookingUrl(existing)) return existing;
  // 2) Ausente/inválida → home de busca da operadora (nunca deep-link cego).
  return operatorSearchHome(source || '');
};
