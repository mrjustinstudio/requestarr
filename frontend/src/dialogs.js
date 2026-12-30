// True while any window is open over the page (components/Dialog.jsx, the
// phone menu, a trailer, a confirm): the account menu and the keyboard
// shortcuts leave Esc, keys and outside clicks to it.
export function dialogOpen() {
  return typeof document !== 'undefined'
    && !!document.querySelector('[data-dialog], [aria-modal="true"], [role="alertdialog"]');
}
