import { N } from './i18n.js';

// In Docker, Restart only stops Requestarr: the container's restart setting
// starts it again. Shown with t() in the confirm and on the Restarting page.
export const RESTART_POLICY = N('Docker starts it again only if its container is set to restart (restart: unless-stopped).');
