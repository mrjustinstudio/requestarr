import { useCallback, useEffect, useRef } from 'react';

// Where focus goes when the control that had it goes away (design rule
// A5.2: focus is never lost). An event handler calls ``focusLater(a, b…)``
// with refs or element ids, first choice first; after the next render that
// shows one of them, focus moves there. Until then it keeps waiting (the
// page may still be loading).
export function useFocusLater() {
  const wanted = useRef(null);
  useEffect(() => {
    if (!wanted.current) return;
    for (const target of wanted.current) {
      const el = typeof target === 'string' ? document.getElementById(target) : target?.current;
      if (el) {
        el.focus();
        wanted.current = null;
        return;
      }
    }
  });
  return useCallback((...targets) => {
    wanted.current = targets;
  }, []);
}
