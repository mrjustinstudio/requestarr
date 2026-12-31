import { Component, Suspense, startTransition, useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { lazyPage } from './lazyPage.js';
import { PageLoadProblem, PageLoading } from './components/PageStates.jsx';

// What the routes in App.jsx are wrapped in.
const Area = ({ where, children }) => (
  <PageLoadProblem where={where}>
    <Suspense fallback={<PageLoading />}>{children}</Suspense>
  </PageLoadProblem>
);

// Stands in for the router's errorElement (the Crashed page).
class Outer extends Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  render() {
    return this.state.error ? <p>Crashed: {this.state.error.message}</p> : this.props.children;
  }
}

describe('Pages that load when opened', () => {
  it('shows loading lines, then the page', async () => {
    let done;
    const Page = lazyPage(() => new Promise((resolve) => {
      done = resolve;
    }));
    render(<Area where="/settings"><Page /></Area>);
    expect(screen.getByRole('status')).toHaveTextContent('Loading…');
    done({ default: () => <h1>Settings</h1> });
    expect(await screen.findByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('shows a page whose code is already here at once, without loading lines', async () => {
    const Page = lazyPage(() => Promise.resolve({ default: () => <h1>Settings</h1> }));
    await Page.preload();
    render(<Area where="/settings"><Page /></Area>);
    expect(screen.getByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('fetches the code once, however often it is asked for', async () => {
    const load = vi.fn(() => Promise.resolve({ default: () => <h1>Users</h1> }));
    const Page = lazyPage(load);
    await Promise.all([Page.preload(), Page.preload()]);
    render(<Area where="/users"><Page /></Area>);
    expect(screen.getByRole('heading', { level: 1, name: 'Users' })).toBeInTheDocument();
    expect(load).toHaveBeenCalledTimes(1);
  });

  it('keeps what the page holds when it shows again after loading', async () => {
    function Counter() {
      const [count, setCount] = useState(0);
      return <button type="button" onClick={() => setCount(count + 1)}>Clicked {count}</button>;
    }
    const Page = lazyPage(() => Promise.resolve({ default: Counter }));
    const user = userEvent.setup();
    const { rerender } = render(<Area where="/approvals"><Page /></Area>);
    await user.click(await screen.findByRole('button', { name: 'Clicked 0' }));
    rerender(<Area where="/approvals"><Page /></Area>);
    expect(screen.getByRole('button', { name: 'Clicked 1' })).toBeInTheDocument();
  });

  it('shows its loading lines also when opened from the menu (a transition)', async () => {
    let done;
    const Page = lazyPage(() => new Promise((resolve) => {
      done = resolve;
    }));
    function Shell() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => startTransition(() => setOpen(true))}>Settings</button>
          <Area where={open ? '/settings' : '/'}>{open ? <Page /> : <h1>Discover</h1>}</Area>
        </>
      );
    }
    const user = userEvent.setup();
    render(<Shell />);
    await user.click(screen.getByRole('button', { name: 'Settings' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Loading…');
    done({ default: () => <h1>Settings</h1> });
    expect(await screen.findByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument();
  });

  it("offers a reload when the page's file is gone after an update, and shows other pages on another address", async () => {
    const reload = vi.fn();
    vi.spyOn(window, 'location', 'get').mockReturnValue({ ...window.location, reload });
    vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      const Gone = lazyPage(() => Promise.reject(new TypeError('Failed to fetch dynamically imported module')));
      const Fine = lazyPage(() => Promise.resolve({ default: () => <h1>System</h1> }));
      const user = userEvent.setup();
      // Fetched early by its address: the failure waits for the page.
      await expect(Gone.preload()).resolves.toBeUndefined();
      const { rerender } = render(<Area where="/settings"><Gone /></Area>);
      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent("Couldn't load this page");
      expect(alert).toHaveTextContent('Requestarr may have just been updated. Reload to get the new version.');
      await user.click(screen.getByRole('button', { name: 'Reload' }));
      expect(reload).toHaveBeenCalledTimes(1);
      rerender(<Area where="/system"><Fine /></Area>);
      expect(await screen.findByRole('heading', { level: 1, name: 'System' })).toBeInTheDocument();
    } finally {
      vi.restoreAllMocks();
    }
  });

  it('leaves a page whose code breaks while it loads (a bug) to the Crashed page', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      const Broken = lazyPage(() => Promise.reject(new TypeError('x is not a function')));
      render(<Outer><Area where="/system"><Broken /></Area></Outer>);
      expect(await screen.findByText('Crashed: x is not a function')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Reload' })).not.toBeInTheDocument();
    } finally {
      vi.restoreAllMocks();
    }
  });

  it('leaves a page that breaks (a bug) to the Crashed page', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      const Broken = lazyPage(() => Promise.resolve({
        default: () => {
          throw new Error('a bug');
        },
      }));
      render(<Outer><Area where="/users"><Broken /></Area></Outer>);
      expect(await screen.findByText('Crashed: a bug')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Reload' })).not.toBeInTheDocument();
    } finally {
      vi.restoreAllMocks();
    }
  });
});
