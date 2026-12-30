import { Link } from 'react-router';
import { HomeLink, InfoCard, ProblemCard } from './PageStates.jsx';
import { t } from '../i18n.js';

// The artist and album pages before there's anything to show: Lidarr isn't
// connected, the profile can't open music, the link leads nowhere, or
// loading failed (with Try again).

export function MusicNotSetUp({ canSetUp }) {
  return (
    <InfoCard title={t('Music needs Lidarr')}
      action={canSetUp
        ? <Link to="/settings/connections#lidarr" className="btn flex h-10 items-center px-4">{t('Connect Lidarr')}</Link>
        : <HomeLink />}>
      {canSetUp ? t('Connect Lidarr under Settings, Connections, and artists and albums show here.') : t('An admin connects Lidarr first.')}
    </InfoCard>
  );
}

const WORDS = {
  album: { missing: () => t("Couldn't find this album"), failed: () => t("Couldn't load this album") },
  artist: { missing: () => t("Couldn't find this artist"), failed: () => t("Couldn't load this artist") },
};

export function MusicTrouble({ what, failed, path, onRetry }) {
  if (failed.status === 403) {
    return <InfoCard title={t("You can't open this page")} action={<HomeLink />}>{failed.message}</InfoCard>;
  }
  if ([404, 422].includes(failed.status)) {
    return (
      <ProblemCard title={WORDS[what].missing()} error={{ status: failed.status, message: t('The link may be wrong or out of date.') }} path={path}>
        <Link to="/search" className="btn flex h-10 items-center px-4">{t('Search')}</Link>
      </ProblemCard>
    );
  }
  return <ProblemCard title={WORDS[what].failed()} error={failed} path={path} onRetry={onRetry} />;
}
