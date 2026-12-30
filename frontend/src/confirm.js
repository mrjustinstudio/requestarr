import { createContext, useContext } from 'react';

// ``const ask = useConfirm()``, then ``if (!(await ask({ title, body,
// confirm }))) return;``. The window itself is components/Confirm.jsx,
// drawn once around the signed-in app.
export const ConfirmContext = createContext(null);

// Outside <Confirm> nothing can ask, so the answer is no. In a test that
// draws one card that's expected; in development it's a mistake to fix.
async function nobody() {
  if (import.meta.env.DEV && import.meta.env.MODE !== 'test') console.error('useConfirm() outside <Confirm>: the answer is always no.');
  return false;
}

export function useConfirm() {
  return useContext(ConfirmContext) || nobody;
}
