// Flat config do ESLint (migrado do .eslintrc.json: `next lint` foi removido no Next 16).
// eslint-config-next@16 já é distribuído em formato flat nativo; a entrada
// `core-web-vitals` equivale ao antigo `extends: "next/core-web-vitals"` do
// .eslintrc.json. Os ignores (.next, out, build, next-env.d.ts) vêm inclusos.
import nextConfig from 'eslint-config-next/core-web-vitals';

const eslintConfig = [...nextConfig];

export default eslintConfig;
