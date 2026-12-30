import { t } from './i18n.js';

// Request options (components/RequestOptions.jsx): what the picks add to a
// request, and the notice after.

// Whether this profile gets Request options for ``kind``: asking for
// someone else (admins, request managers), or picking the server, profile
// and folder (movies, shows and music; that right too). An older server's
// rights don't say: none.
export function optionsOffered(rights, kind) {
  if (!('advanced' in rights)) return false;
  return !!rights.approve || (['movie', 'tv', 'music'].includes(kind) && !!rights.advanced);
}

// No picks: a plain request, for me, wherever the rules send it.
export const NO_OPTIONS = { for_user_id: '', server_id: '', quality_profile_id: '', root_folder: '' };

// What the picks add to a request's body. The server, profile and folder
// are for the regular request only (4K ones go to the 4K server).
export function optionsBody(options, fourK = false) {
  const out = {};
  if (options.for_user_id) out.for_user_id = Number(options.for_user_id);
  if (fourK) return out;
  if (options.server_id) out.server_id = Number(options.server_id);
  if (options.quality_profile_id) out.quality_profile_id = Number(options.quality_profile_id);
  if (options.root_folder) out.root_folder = options.root_folder;
  return out;
}

// The name of who the picks ask for, or null when it's for you.
export function pickedName(people, options) {
  if (!options.for_user_id) return null;
  return (people || []).find((p) => String(p.id) === String(options.for_user_id))?.name || null;
}

// The notice after asking with picks: names who it's for.
export function optionsNotice(req, people, options) {
  const person = people.find((p) => String(p.id) === String(options.for_user_id));
  if (!person || req.status === 'failed') return null;
  const words = { title: req.title, user: person.name };
  if (req.joined) return t("{user} is on the list for {title}. They'll be told when it's ready.", words);
  return t('{title} is requested for {user} and on its way.', words);
}
