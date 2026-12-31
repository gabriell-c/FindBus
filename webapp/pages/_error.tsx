import Link from 'next/link';
import type { NextPage } from 'next';

/*
 * W-5 — página de erro própria em pt-BR (estilo do erro de busca da home),
 * em vez do NextError default do Next, cujo texto é em inglês
 * ('404: This page could not be found.'). Roda nas rotas desconhecidas
 * (404) e em erros de render (5xx), cobrindo todos os temas via tokens.
 */

const AlertIcon = () => (
  <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <circle cx="12" cy="12" r="10" />
    <path d="M12 8v4M12 16h.01" />
  </svg>
);

const CustomErrorComponent: NextPage<{ statusCode?: number }> = ({ statusCode }) => {
  const is404 = statusCode === 404;
  return (
    <div
      className="min-h-screen antialiased grid place-items-center px-5 relative overflow-x-hidden"
      style={{ background: 'var(--bg)', color: 'var(--ink)' }}
    >
      <div
        role="alert"
        className="w-full max-w-md rounded-[26px] p-10 text-center"
        style={{ background: 'var(--surface)', border: '1px solid var(--line)', boxShadow: 'var(--shadow-card)' }}
      >
        <div
          className="w-14 h-14 mx-auto mb-5 rounded-full grid place-items-center"
          style={{ background: 'var(--danger-bg)', color: 'var(--danger)' }}
        >
          <AlertIcon />
        </div>
        <p className="text-[14px] tracking-[0.18em] uppercase font-medium mb-2" style={{ color: 'var(--muted)' }}>
          Erro {statusCode ?? 500}
        </p>
        <h1 className="text-[1.8rem] md:text-[2.2rem] font-semibold tracking-[-0.03em] leading-tight mb-3">
          {is404 ? (
            <>
              Página não encontrada
              <br />
              <span className="font-light italic" style={{ color: 'var(--muted)' }}>até aqui.</span>
            </>
          ) : (
            <>
              Algo deu errado
              <br />
              <span className="font-light italic" style={{ color: 'var(--muted)' }}>neste trecho.</span>
            </>
          )}
        </h1>
        <p className="text-[16px] leading-relaxed font-light mb-8" style={{ color: 'var(--ink-3)' }}>
          {is404
            ? 'A página que você procura não existe ou foi movida.'
            : 'Ocorreu um erro inesperado ao carregar a página.'}
        </p>
        <Link
          href="/"
          className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl text-[16px] font-medium transition-all"
          style={{ background: 'var(--btn-bg)', color: 'var(--btn-text)' }}
        >
          ← Voltar para a home
        </Link>
      </div>
    </div>
  );
};

CustomErrorComponent.getInitialProps = async ({ res, err }) => {
  const statusCode = res?.statusCode ?? err?.statusCode ?? 500;
  return { statusCode };
};

export default CustomErrorComponent;
