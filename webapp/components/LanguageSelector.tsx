/**
 * P5/PD-2 — seletor de idioma no topo (pt/en).
 * Persiste em localStorage('findbus.lang') via I18nProvider; default pt-BR.
 * Botões 'PT'/'EN' são invariantes de idioma (não entram no dicionário
 * como valores traduzíveis — o rótulo de cada idioma é o próprio nome
 * curto, que é o mesmo em qualquer língua).
 */
import { useI18n } from '../i18n';

export function LanguageSelector() {
  const { lang, setLang, t } = useI18n();
  const options = [
    { code: 'pt' as const, label: t('lang.pt') },
    { code: 'en' as const, label: t('lang.en') },
  ];
  return (
    <div
      role="group"
      aria-label={t('lang.aria')}
      className="flex items-center rounded-full p-0.5"
      style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}
    >
      {options.map(({ code, label }) => (
        <button
          key={code}
          type="button"
          onClick={() => setLang(code)}
          aria-pressed={lang === code}
          className="px-2.5 py-1 text-[12px] font-semibold rounded-full transition-colors"
          style={{
            background: lang === code ? 'var(--btn-bg)' : 'transparent',
            color: lang === code ? 'var(--btn-text)' : 'var(--muted)',
          }}
        >
          {label}
        </button>
      ))}
    </div>
  );
}
