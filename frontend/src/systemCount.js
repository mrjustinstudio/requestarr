import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router';
import { api } from './api.js';

const EVERY_MS = 5 * 60 * 1000;
const AGAIN_MS = 60 * 1000;

// The count on the sidebar's System link (DESIGN-RULES B1.3): health checks
// that need a look, plus one when a newer Requestarr is out. Admins only.
// Asked at start, every five minutes, and on a page change once a minute
// has passed since the last answer, so fixing something shows soon.
export function useSystemCount(on) {
  const { pathname } = useLocation();
  const [count, setCount] = useState(0);
  const asked = useRef(0);
  // Whether the page still shows: an answer that comes after a page change
  // (which skips asking again) still counts.
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  useEffect(() => {
    if (!on) return undefined;
    const ask = () => {
      asked.current = Date.now();
      api('/system/badge')
        .then((b) => alive.current && setCount(Number(b?.count) || 0))
        .catch(() => {});
    };
    if (Date.now() - asked.current >= AGAIN_MS) ask();
    const timer = setInterval(ask, EVERY_MS);
    return () => clearInterval(timer);
  }, [on, pathname]);
  return on ? count : 0;
}
