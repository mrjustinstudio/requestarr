import { Suspense, createElement, lazy, useState } from 'react';
import { PageLoading } from './components/PageStates.jsx';

// What browsers (and Vite, for a page's styles) say when a page's file
// couldn't be fetched: Chrome and Edge, Firefox, Safari, Vite.
const FETCH_FAILED = /dynamically imported module|Importing a module script failed|Unable to preload CSS/i;

// A page whose code loads when it's first opened (App.jsx): the admin pages,
// so the file every visit loads stays small. After an update the server has
// new file names, so a tab still on the old version can't load a page it
// hasn't opened yet; PageLoadProblem then offers a reload. Only a file that
// couldn't be fetched is marked so; a page that breaks while its code runs
// (a bug) still goes to the Crashed page. A failed page stays failed until a
// reload, since the browser keeps the failure too.
//
// The page has its own loading lines, so they show also when it's opened
// from the menu: the router keeps the old page on screen while the new one
// waits, except where the new page brings its own (React's rule).
//
// preload() fetches the code early (App.jsx does it for a page opened by its
// address, and when someone points at or focuses its link in the menu).
// Once the code is here, the page shows at once: React.lazy would still wait
// for a promise, and React keeps loading lines it has shown up for at least
// 300 ms, which held back every admin page opened by its address.
export function lazyPage(load) {
  let page = null;
  let loading = null;
  const start = () => {
    loading ??= load().then(
      (module) => {
        page = module.default;
        return module;
      },
      (error) => {
        const failed = error instanceof Error ? error : new Error(String(error));
        if (FETCH_FAILED.test(failed.message)) failed.pageLoad = true;
        throw failed;
      },
    );
    return loading;
  };
  const Later = lazy(start);
  function LazyPage(props) {
    // Picked once for each time the page opens, so it is never swapped for
    // another kind of element, which would throw its state away.
    const [ready] = useState(() => page);
    return createElement(Suspense, { fallback: createElement(PageLoading) }, createElement(ready ?? Later, props));
  }
  // A failure here is left to the page, which shows it when it opens.
  LazyPage.preload = () => start().then(
    () => undefined,
    () => undefined,
  );
  return LazyPage;
}
