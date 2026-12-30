import { N, labels, t } from './i18n.js';

// The words for each System > Events code. The server keeps a code for each
// event ("user.add") and the name it was done to; the sentence is made here,
// in the reader's language. tests/test_eventlog.py checks every code the
// server can write is here.

const SAYS = labels({
  'setup.admin': N('{who} set up Requestarr and became its first admin.'),
  'account.password': N('{who} changed their password.'),
  'account.delete': N('Someone deleted their own account.'),
  'account.sign_out_everywhere': N('{who} signed out everywhere.'),
  'user.add': N('{who} added the user {target}.'),
  'user.change': N("{who} changed the user {target}."),
  'user.role': N("{who} changed {target}'s role."),
  'user.turn_off': N('{who} turned off {target}.'),
  'user.turn_on': N('{who} turned on {target}.'),
  'user.reset_password': N('{who} gave {target} a new password.'),
  'user.unlink': N("{who} unlinked {target}'s media server account."),
  'user.remove': N('{who} deleted a user.'),
  'user.lost_access': N('{target} was turned off: their media server account lost access.'),
  'user.access_back': N('{target} was turned back on: their media server account has access again.'),
  'user.made': N('{target} was added: a new account on the media server.'),
  'user.joined': N('{target} signed in with a media server account for the first time.'),
  'user.sync': N('{who} kept {target} people in step.'),
  'role.add': N('{who} made the role {target}.'),
  'role.change': N('{who} changed the role {target}.'),
  'role.remove': N('{who} removed the role {target}.'),
  'settings.save': N('{who} changed the settings: {target}.'),
  'connection.save': N('{who} saved the {target} connection.'),
  'connection.remove': N('{who} removed the {target} connection.'),
  'connection.default': N('{who} made {target} the default server.'),
  'alert.add': N('{who} added the alert service {target}.'),
  'alert.change': N('{who} changed the alert service {target}.'),
  'alert.remove': N('{who} removed the alert service {target}.'),
  'rule.add': N('{who} added the routing rule {target}.'),
  'rule.change': N('{who} changed the routing rule {target}.'),
  'rule.remove': N('{who} removed the routing rule {target}.'),
  'rule.turn_off': N('The routing rule {target} was turned off: the only roles or users it named were removed.'),
  'key.add': N('{who} made the app key {target}.'),
  'key.remove': N('{who} removed the app key {target}.'),
  'import.ombi': N('{who} started copying from Ombi.'),
  'import.seerr': N('{who} started copying from Seerr.'),
  'import.media': N('{who} added people from {target}.'),
  'freeup.free': N('{who} freed up the space {target} took.'),
  'freeup.along': N('Watch as you go freed up the space {target} took.'),
  'backup.make': N('{who} made the backup {target}.'),
  'backup.delete': N('{who} deleted the backup {target}.'),
  'backup.restore': N('{who} restored the backup {target}.'),
  'backup.upload': N('{who} uploaded and restored the backup {target}.'),
  'task.run': N('{who} ran the task {target}.'),
  'logs.clear': N('{who} emptied the on-screen log.'),
  'system.restart': N('{who} restarted Requestarr.'),
  'system.shut_down': N('{who} shut Requestarr down.'),
});

// Profile events whose profile was removed since: said without a name.
const GONE = labels({
  'user.change': N('{who} changed a user that was later deleted.'),
  'user.role': N('{who} changed the role of a user that was later deleted.'),
  'user.unlink': N('{who} unlinked the media server account of a user that was later deleted.'),
  'user.lost_access': N('A user that was later deleted was turned off: their media server account lost access.'),
  'user.access_back': N('A user that was later deleted was turned back on: their media server account has access again.'),
  'user.made': N('A user that was later deleted was added: a new account on the media server.'),
  'user.joined': N('A user that was later deleted signed in with a media server account for the first time.'),
});

// Connections the server names by a code.
const CONNECTIONS = labels({ email: N('Email') });

// The parts of Settings a "changed the settings" event names.
const SECTIONS = labels({
  limits: N('request limits'),
  musicbrainz: N('MusicBrainz track lists'),
  listenbrainz: N('popular albums from ListenBrainz'),
  links: N('app links'),
  webhooks: N('webhook addresses'),
  place: N('language and country'),
  photos: N('photo badges'),
  watching: N('watch history'),
  along: N('watch as you go'),
  proxy: N('sign-in from a proxy'),
  people_sync: N('keeping people in step'),
  personal_alerts: N("people's own alert apps"),
  ombi_matches: N('matching Ombi users to Requestarr users'),
  seerr_matches: N('matching Seerr users to Requestarr users'),
  freeups: N('free-up suggestions'),
  backups: N('daily backups'),
  updates: N('looking for new versions'),
});

// The filter on the Events page: each code's first part.
export const AREAS = [
  ['', N('Everything')],
  ['user', N('Users')],
  ['account', N('Own accounts')],
  ['role', N('Roles')],
  ['settings', N('Settings')],
  ['connection', N('Connections')],
  ['alert', N('Alert services')],
  ['rule', N('Routing rules')],
  ['key', N('App keys')],
  ['import', N('Copying in')],
  ['freeup', N('Freeing up space')],
  ['backup', N('Backups')],
  ['task', N('Tasks')],
  ['logs', N('Logs')],
  ['system', N('Restarts')],
  ['setup', N('Setup')],
];

// A freed-up season comes as "Lost (2004)|2".
function freedName(target) {
  const m = /^(.*)\|(\d+)$/.exec(target || '');
  return m ? `${m[1]}, ${t('Season {n}', { n: m[2] })}` : target;
}

export function eventText(e) {
  const who = e.who || t('A deleted user');
  let target = e.target;
  if (e.action.startsWith('user.') && !target) {
    if (GONE[e.action]) return t(GONE[e.action], { who });
    target = t('a deleted user');
  }
  if (e.action === 'settings.save') target = SECTIONS[target] || target;
  if (e.action.startsWith('connection.')) target = CONNECTIONS[target] || target;
  if (e.action.startsWith('freeup.')) target = freedName(target);
  const says = SAYS[e.action];
  return says ? t(says, { who, target: target ?? '' }) : `${who}: ${e.action}`;
}
