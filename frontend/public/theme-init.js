// Puts the light or dark look on the page before it draws, so it never
// flashes the wrong one: the choice saved on My account, or the device's
// own setting. The same rules as src/theme.js; keep the two the same.
(function () {
  var choice;
  try {
    choice = window.localStorage.getItem('requestarr.theme');
  } catch (e) {
    choice = null;
  }
  var light = window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches;
  var theme = choice === 'light' || choice === 'dark' ? choice : light ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', theme);
  var bar = document.querySelector('meta[name="theme-color"]');
  if (bar) bar.setAttribute('content', theme === 'light' ? '#f4f4f5' : '#18181b');
})();
