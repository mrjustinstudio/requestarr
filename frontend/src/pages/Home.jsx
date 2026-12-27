import Discover from './Discover.jsx';

// The first page: Discover. What's left of each request limit is on My
// account.
export default function Home({ user }) {
  return <Discover isAdmin={user.is_admin} />;
}
