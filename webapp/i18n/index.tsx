/**
 * P5/PD-2 — i18n pt/en sem dependência nova.
 *
 * Padrão da casa (Q14/FE-2, ver pages/index.tsx): SSR e a 1ª hidratação
 * sempre em 'pt' (default); effect pós-mount aplica o idioma salvo em
 * localStorage — assim não há mismatch de hidratação e o HTML estático
 * do build não congela o idioma.
 *
 * Sem provider (ex.: testes de componente antigos), o contexto default
 * responde em pt-BR: os textos de hoje não mudam.
 */
import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { pt, type MessageKey } from './pt';
import { en } from './en';

export type Language = 'pt' | 'en';
const STORAGE_KEY = 'findbus.lang';

type Dict = Record<MessageKey, string>;
const DICTS: Record<Language, Dict> = { pt, en };

export interface I18n {
  lang: Language;
  /** `t('card.via', { hub: 'Limeira', mins: 60 })` → interpola {chave}. */
  t: (key: MessageKey, vars?: Record<string, string | number>) => string;
  setLang: (lang: Language) => void;
}

const makeT = (dict: Dict) =>
  (key: MessageKey, vars?: Record<string, string | number>): string => {
    let out = dict[key] ?? (pt[key] ?? key);
    if (vars) {
      for (const [name, value] of Object.entries(vars)) {
        out = out.split(`{${name}}`).join(String(value));
      }
    }
    return out;
  };

/* Default funcional em pt-BR: componentes sem provider (testes antigos)
   continuam vendo os textos de sempre. */
const I18nContext = createContext<I18n>({
  lang: 'pt',
  t: makeT(pt),
  setLang: () => {},
});

export function I18nProvider({ children }: { children: ReactNode }) {
  /* Inicializa SEM ler o storage em ambos os lados do hidratação (igual ao
     readInitialTheme de pages/index.tsx). */
  const [lang, setLangState] = useState<Language>('pt');

  useEffect(() => {
    let saved: string | null = null;
    try {
      saved = localStorage.getItem(STORAGE_KEY);
    } catch {
      /* storage bloqueado (modo privado): segue o default */
    }
    /* Q14/FE-2 — inicialização pós-mount de um valor client-only é o padrão
       recomendado (mesma exceção documentada de pages/index.tsx). */
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (saved === 'pt' || saved === 'en') setLangState(saved);
  }, []);

  /* Sincroniza o <html lang> (pt-BR | en) — a11y/atalangação. */
  useEffect(() => {
    document.documentElement.setAttribute('lang', lang === 'pt' ? 'pt-BR' : 'en');
  }, [lang]);

  const setLang = (next: Language) => {
    setLangState(next);
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      /* sem persistência disponível: o idioma segue em memória */
    }
  };

  return (
    <I18nContext.Provider value={{ lang, t: makeT(DICTS[lang]), setLang }}>
      {children}
    </I18nContext.Provider>
  );
}

export const useI18n = (): I18n => useContext(I18nContext);
