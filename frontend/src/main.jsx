import React from 'react';
import ReactDOM from 'react-dom/client';
import { createBrowserRouter } from 'react-router';
import { RouterProvider } from 'react-router/dom';
import App from './App.jsx';
import { Crashed } from './components/PageStates.jsx';
import { BASE } from './base.js';
import { coverFallback } from './pictures.js';
import { followTheme } from './theme.js';
import { setLanguage, startingLanguage } from './i18n.js';
import './index.css';

followTheme();
coverFallback();

// The words come in the last language used here (or the browser's) from
// the first page; signing in switches to the profile's own.
// A data router, so a Settings page with changes can ask before it's left
// (components/SettingsPage.jsx). App draws every page itself, under one
// route; a page that breaks shows Crashed, in the person's language.
setLanguage(startingLanguage()).finally(() => {
  const router = createBrowserRouter(
    [{ path: '*', element: <App />, errorElement: <Crashed /> }],
    { basename: BASE || '/' },
  );
  ReactDOM.createRoot(document.getElementById('root')).render(
    <React.StrictMode>
      <RouterProvider router={router} />
    </React.StrictMode>,
  );
});
