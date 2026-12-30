// The sidebar's and buttons' icons: Lucide's (lucide.dev), drawn the way
// the hand-made ones were (24 px grid, 1.8 px lines, the text colour).
import CheckCheck from 'lucide-react/icons/check-check';
import CircleCheck from 'lucide-react/icons/circle-check';
import Compass from 'lucide-react/icons/compass';
import ExternalLink from 'lucide-react/icons/external-link';
import Film from 'lucide-react/icons/film';
import HardDriveUpload from 'lucide-react/icons/hard-drive-upload';
import List from 'lucide-react/icons/list';
import Search from 'lucide-react/icons/search';
import Server from 'lucide-react/icons/server';
import SlidersHorizontal from 'lucide-react/icons/sliders-horizontal';
import TriangleAlert from 'lucide-react/icons/triangle-alert';
import Users from 'lucide-react/icons/users';

// In the sidebar.
const SIDE = { size: 20, strokeWidth: 1.8, 'aria-hidden': true, className: 'shrink-0' };
// Inside buttons: smaller, the same line.
const BUTTON = { ...SIDE, size: 18 };

export const DiscoverIcon = () => <Compass {...SIDE} />;
export const SearchIcon = () => <Search {...SIDE} />;
export const RequestsIcon = () => <List {...SIDE} />;
export const ApprovalsIcon = () => <CircleCheck {...SIDE} />;
export const ProblemsIcon = () => <TriangleAlert {...SIDE} />;
export const UsersIcon = () => <Users {...SIDE} />;
export const SettingsIcon = () => <SlidersHorizontal {...SIDE} />;
// System: a server.
export const SystemIcon = () => <Server {...SIDE} />;
// The admins' Ready to free up page: a drive giving space back.
export const FreeUpIcon = () => <HardDriveUpload {...SIDE} />;

export const OnServerIcon = () => <CircleCheck {...BUTTON} />;
export const FilmIcon = () => <Film {...BUTTON} />;
// A trailing "opens a website" arrow: smaller and quieter.
export const OpenIcon = () => <ExternalLink {...BUTTON} size={15} className="shrink-0 text-zinc-400" />;
// "No longer needed": done with it (two ticks).
export const DoneIcon = () => <CheckCheck {...BUTTON} />;
