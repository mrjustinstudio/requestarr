// Code checks for the web app: `npm run lint` (CI runs it too). Requestarr,
// Arcadarr and Bindarr share this file; keep the three copies the same.
// ESLint 10 reads JSX itself, so components used only in JSX count as used.
// The React Hooks plugin checks the rules of hooks and the React Compiler's
// rules; React Refresh keeps hot reload working in `npm run dev`.
import js from '@eslint/js';
import { defineConfig, globalIgnores } from 'eslint/config';
import globals from 'globals';
import reactHooks from 'eslint-plugin-react-hooks';
import { reactRefresh } from 'eslint-plugin-react-refresh';

export default defineConfig([
  globalIgnores(['dist', 'coverage', 'playwright-report', 'test-results']),
  {
    files: ['**/*.{js,jsx}'],
    extends: [js.configs.recommended, reactHooks.configs.flat.recommended, reactRefresh.configs.vite()],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: globals.browser,
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    rules: {
      'no-unused-vars': ['error', { varsIgnorePattern: '^_', argsIgnorePattern: '^_', caughtErrors: 'none' }],
      // `catch {}` is how these apps say "best effort, nothing to do".
      'no-empty': ['error', { allowEmptyCatch: true }],
      // Advice, not errors: pages load their data from an effect on purpose
      // (a "loading" flag first, then the answer), "3h ago" labels read the
      // clock while drawing, and a page file that also exports a helper only
      // loses hot reload in `npm run dev`.
      'react-hooks/set-state-in-effect': 'warn',
      'react-hooks/purity': 'warn',
      'react-refresh/only-export-components': 'warn',
    },
  },
  {
    files: ['src/**/*.test.{js,jsx}', 'src/**/__tests__/**', 'src/test-setup.js'],
    languageOptions: { globals: { ...globals.node, ...globals.vitest } },
  },
  {
    files: ['*.config.js', 'e2e/**', 'scripts/**'],
    languageOptions: { globals: globals.node },
  },
]);
