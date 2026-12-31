import { Component, useEffect, useState } from 'react';
import { Link, useRouteError } from 'react-router';
import CircleAlert from 'lucide-react/icons/circle-alert';
import Info from 'lucide-react/icons/info';
import { PosterGrid } from './Posters.jsx';
import { t } from '../i18n.js';
import { withBase } from '../base.js';

// Design rule A3: every page has all its states. These are the ones title
// pages share: loading, something went wrong, not set up yet, and not for
// this profile. The music pages use them first; other pages follow.

// "Still working…" once loading has taken 5 seconds.
export function StillWorking({ after = 5000 }) {
  const [late, setLate] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setLate(true), after);
    return () => clearTimeout(timer);
  }, [after]);
  return late ? <p className="text-sm text-zinc-400">{t('Still working…')}</p> : null;
}

// Pulsing shapes where a title page's picture, title and actions go.
// ``children`` are more shapes for the rest of the page. ``label`` is read
// out by screen readers ("Loading the album"). ``tall``: a poster's shape
// (movies, shows, books, people, comics) instead of an album's square.
export function TitleLoading({ label, tall = false, children }) {
  return (
    <div role="status" className="space-y-8">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true"
        className="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-4 motion-safe:animate-pulse sm:grid-cols-[10rem_minmax(0,1fr)] md:grid-cols-[12rem_minmax(0,1fr)] md:gap-x-6 xl:grid-cols-[15rem_minmax(0,1fr)] xl:gap-x-8">
        <div className={`${tall ? 'aspect-[2/3]' : 'aspect-square'} w-full rounded-sm bg-zinc-800`} />
        <div className="space-y-3">
          <div className="h-7 w-2/3 max-w-md rounded bg-zinc-800" />
          <div className="h-4 w-1/3 max-w-xs rounded bg-zinc-800" />
          <div className="h-10 w-36 rounded-md bg-zinc-800" />
        </div>
      </div>
      {children}
      <StillWorking />
    </div>
  );
}

// Square covers, for a page of albums.
export function GreySquares({ count = 6 }) {
  return (
    <div aria-hidden="true" className="motion-safe:animate-pulse">
      <PosterGrid>
        {Array.from({ length: count }, (_, i) => (
          <li key={i} className="space-y-2">
            <div className="aspect-square w-full rounded-sm bg-zinc-800" />
            <div className="h-4 w-3/4 rounded bg-zinc-800" />
          </li>
        ))}
      </PosterGrid>
    </div>
  );
}

// A poster row's shapes: its heading and posters, for Discover's rows
// while they load (DESIGN-RULES A3.1).
export function GreyPosterRow({ count = 12 }) {
  return (
    <div aria-hidden="true" data-testid="grey-row" className="posters motion-safe:animate-pulse">
      <div className="mb-2 h-5 w-40 rounded bg-zinc-800" />
      <ul className="poster-row overflow-hidden">
        {Array.from({ length: count }, (_, i) => (
          <li key={i} className="space-y-2">
            <div className="aspect-[2/3] w-full rounded-sm bg-zinc-800" />
            <div className="h-4 w-3/4 rounded bg-zinc-800" />
            <div className="h-10 w-full rounded-md bg-zinc-800" />
          </li>
        ))}
      </ul>
    </div>
  );
}

// A title-type page (a movie, book, person, series, comic or author) that
// couldn't be loaded: its title is the page's h1, with the server's words
// and Try again where the page can ask again.
export function PageFailed({ message, onRetry }) {
  return (
    <div role="alert" className="card max-w-xl space-y-3">
      <h1 className="flex items-center gap-2 text-2xl font-semibold leading-tight">
        <CircleAlert size={20} aria-hidden="true" className="shrink-0 text-red-400" />
        {t("Couldn't load this page")}
      </h1>
      {message && <p className="text-sm text-zinc-300">{message}</p>}
      {onRetry && <button type="button" className="btn h-10" onClick={onRetry}>{t('Try again')}</button>}
    </div>
  );
}

// A list or form that's loading: grey lines where it goes (DESIGN-RULES
// A3.1), the words for screen readers, and "Still working…" after 5 s.
export function LoadingLines({ label, count = 3 }) {
  return (
    <div role="status" className="space-y-2">
      <span className="sr-only">{label || t('Loading…')}</span>
      <GreyLines count={count} />
      <StillWorking />
    </div>
  );
}

// Rows, for a list of tracks.
export function GreyLines({ count = 6 }) {
  return (
    <div aria-hidden="true" className="max-w-2xl space-y-2 motion-safe:animate-pulse">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="h-9 rounded bg-zinc-800" />
      ))}
    </div>
  );
}

// Something went wrong: what (``title``), what to check (the server's own
// words), Try again, and the technical part under Show details. Its title
// is the page's h1 when it's all the page shows (``as`` for another level).
export function ProblemCard({ title, error, path, onRetry, children, as: Heading = 'h1' }) {
  const [details, setDetails] = useState(false);
  const technical = error?.status ? `HTTP ${error.status} · /api${path}` : `${t('No answer')} · /api${path}`;
  return (
    <div role="alert" className="card max-w-xl space-y-3">
      <Heading className={`flex items-center gap-2 ${Heading === 'h1' ? 'text-2xl font-semibold leading-tight' : 'text-lg font-medium'}`}>
        <CircleAlert size={20} aria-hidden="true" className="shrink-0 text-red-400" />
        {title}
      </Heading>
      {error?.message && <p className="text-sm text-zinc-300">{error.message}</p>}
      <div className="flex flex-wrap items-center gap-2">
        {onRetry && <button type="button" className="btn h-10" onClick={onRetry}>{t('Try again')}</button>}
        {children}
        <button type="button" className="btn-quiet h-10" aria-expanded={details} onClick={() => setDetails((was) => !was)}>
          {details ? t('Hide details') : t('Show details')}
        </button>
      </div>
      {details && <p className="break-all font-mono text-xs text-zinc-400">{technical}</p>}
    </div>
  );
}

// Not set up yet, or not for this profile: grey, never red, with the way
// on (``action``: a link to the settings card, or home).
export function InfoCard({ title, children, action, as: Heading = 'h1' }) {
  return (
    <div role="status" className="card max-w-xl space-y-3">
      <Heading className={`flex items-center gap-2 ${Heading === 'h1' ? 'text-2xl font-semibold leading-tight' : 'text-lg font-medium'}`}>
        <Info size={20} aria-hidden="true" className="shrink-0 text-zinc-400" />
        {title}
      </Heading>
      {children && <p className="text-sm text-zinc-400">{children}</p>}
      {action && <div className="flex flex-wrap gap-2">{action}</div>}
    </div>
  );
}

// The link home, for pages a profile can't open.
export function HomeLink() {
  return <Link to="/" className="btn-quiet flex h-10 items-center px-4">{t('Go home')}</Link>;
}

// Design rule A3.7: a page this profile's role can't open says so, and who
// can, with the way home. Never a silent move to another page, and never
// "not found" for a page that's there.
export function NotAllowed({ title, as = 'h1' }) {
  return <InfoCard title={title} action={<HomeLink />} as={as}>{t('If you need access, ask an admin.')}</InfoCard>;
}

// An address with no page behind it. ``as``: its heading's level, where the
// page around it has its own h1 (System).
export function NotFound({ as = 'h1' }) {
  return (
    <InfoCard title={t("There's no page here")} action={<HomeLink />} as={as}>
      {t('The address may be old or mistyped.')}
    </InfoCard>
  );
}

// While a page's code loads (lazyPage.js): the usual loading lines.
export function PageLoading() {
  return <LoadingLines count={6} />;
}

// A page whose code couldn't load (lazyPage.js), most often because the
// server was updated while this tab was open, so the old file is gone: say
// so in place of the page, with Reload, instead of a blank screen. Going to
// another address (``where``) shows that page as usual; the failed one says
// so again until a reload. Any other error is a bug, and goes on to the
// Crashed page as before.
export class PageLoadProblem extends Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidUpdate(before) {
    if (this.state.error && before.where !== this.props.where) this.setState({ error: null });
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    if (!error.pageLoad) throw error;
    return (
      <div role="alert" className="card max-w-xl space-y-3">
        <h1 className="flex items-center gap-2 text-2xl font-semibold leading-tight">
          <CircleAlert size={20} aria-hidden="true" className="shrink-0 text-red-400" />
          {t("Couldn't load this page")}
        </h1>
        <p className="text-sm text-zinc-300">
          {t('Requestarr may have just been updated. Reload to get the new version.')}
        </p>
        <button type="button" className="btn h-10" onClick={() => window.location.reload()}>{t('Reload')}</button>
      </div>
    );
  }
}

// A part of the website broke while drawing (a bug): the app's own page in
// place of the router's English one, with Reload and the way home. The
// details are the error's message only, never its stack.
export function Crashed() {
  const error = useRouteError();
  const [details, setDetails] = useState(false);
  useEffect(() => {
    console.error(error);
  }, [error]);
  const message = error instanceof Error ? error.message : String(error?.statusText || error || '');
  return (
    <main className="mx-auto max-w-xl p-6">
      <div role="alert" className="card space-y-3">
        <h1 className="flex items-center gap-2 text-2xl font-semibold leading-tight">
          <CircleAlert size={20} aria-hidden="true" className="shrink-0 text-red-400" />
          {t('Something went wrong')}
        </h1>
        <p className="text-sm text-zinc-300">{t('This page stopped working. Reloading usually puts it right.')}</p>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="btn h-10" onClick={() => window.location.reload()}>{t('Reload')}</button>
          <a href={withBase('/')} className="btn-quiet flex h-10 items-center px-4">{t('Go home')}</a>
          {message && (
            <button type="button" className="btn-quiet h-10" aria-expanded={details} onClick={() => setDetails((was) => !was)}>
              {details ? t('Hide details') : t('Show details')}
            </button>
          )}
        </div>
        {details && <p className="break-all font-mono text-xs text-zinc-400">{message}</p>}
      </div>
    </main>
  );
}
