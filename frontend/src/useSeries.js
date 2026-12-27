import { useCallback, useRef, useState } from 'react';
import { api } from './api.js';
import { onceShown } from './searching.js';

const NONE = { words: null, looking: false, found: [], limit: null };

// The series a book search is about, asked for beside the books because they
// can take longer. Trouble just means none: they're an extra.
export function useSeries() {
  const [state, setState] = useState(NONE);
  const turn = useRef(0);

  const ask = useCallback((words, mine, began) => {
    const show = (next) => onceShown(began, () => {
      if (mine === turn.current) setState(next);
    });
    api(`/search/series?q=${encodeURIComponent(words)}`).then(
      (a) => show({ words, looking: false, found: a?.results || [], limit: a?.limit || null }),
      () => show({ ...NONE, words }),
    );
  }, []);

  const look = useCallback((words) => {
    setState({ ...NONE, words: words.trim(), looking: true });
    ask(words.trim(), ++turn.current, Date.now());
  }, [ask]);

  // The same ones once more, after asking for a book, without starting over.
  const again = useCallback(() => {
    if (state.words && !state.looking) ask(state.words, ++turn.current, 0);
  }, [ask, state.words, state.looking]);

  const clear = useCallback(() => {
    turn.current += 1;
    setState(NONE);
  }, []);

  return { ...state, look, again, clear };
}
