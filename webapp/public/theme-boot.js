/* P5/DE-1 — boot do tema em ARQUIVO (não inline) para a CSP de produção
   (script-src 'self'). O behavior é o mesmo do script inline que o
   _document injetava em dev; dev continua usando a versão inline (inline
   é permitida lá porque o Next dev injeta scripts inline de qualquer modo
   e o headers() do next.config.js não aplica CSP no dev). */
(function () {
  var theme = null;
  try {
    var saved = window.localStorage.getItem('theme');
    if (saved === 'light' || saved === 'dark') theme = saved;
  } catch (err) {
    /* storage bloqueado (modo privado): cai na preferência do sistema */
  }
  if (!theme && window.matchMedia) {
    theme = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  document.documentElement.setAttribute('data-theme', theme || 'light');
})();
