import { createContext, useContext } from 'react';

// Results of actions (design rule A3.8): a small toast at the bottom right.
// ``done`` ("Request sent") goes after 5 seconds; ``failed`` stays until
// it's closed. The toasts themselves are components/Toasts.jsx.
export const ToastContext = createContext(null);

const NOWHERE = { done: () => {}, failed: () => {} };

export function useToast() {
  return useContext(ToastContext) || NOWHERE;
}
