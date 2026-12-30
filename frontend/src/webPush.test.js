import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SIGN_OFF_WAIT_MS, linkBrowser, signOffBrowser } from './webPush';

// A browser that can show alerts, with this subscription (or none).
function browserWith(sub) {
  Object.defineProperty(window, 'isSecureContext', { value: true, configurable: true });
  vi.stubGlobal('PushManager', function PushManager() {});
  vi.stubGlobal('Notification', function Notification() {});
  const reg = { pushManager: { getSubscription: vi.fn(async () => sub) } };
  Object.defineProperty(navigator, 'serviceWorker', {
    value: { getRegistration: vi.fn(async () => reg) },
    configurable: true,
  });
}

function subscription() {
  return { endpoint: 'https://push.example.test/send/this-browser', unsubscribe: vi.fn(async () => true) };
}

const calls = (fetchMock) => fetchMock.mock.calls.map(([url, init]) => `${init?.method || 'GET'} ${url}`);

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({})));
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  delete navigator.serviceWorker;
  delete window.isSecureContext;
});

describe('signing out stops this browser\'s alerts', () => {
  it('tells the server first, then unsubscribes', async () => {
    const sub = subscription();
    browserWith(sub);
    let unsubscribedFirst = null;
    fetch.mockImplementation(async () => {
      unsubscribedFirst = sub.unsubscribe.mock.calls.length > 0;
      return Response.json({});
    });
    await signOffBrowser();
    expect(calls(fetch)).toEqual(['POST /api/account/browser/forget']);
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ endpoint: sub.endpoint });
    expect(unsubscribedFirst).toBe(false);
    expect(sub.unsubscribe).toHaveBeenCalledTimes(1);
  });

  it('still unsubscribes when the server can\'t be reached', async () => {
    const sub = subscription();
    browserWith(sub);
    fetch.mockImplementation(async () => {
      throw new TypeError('Failed to fetch');
    });
    await expect(signOffBrowser()).resolves.toBeUndefined();
    expect(sub.unsubscribe).toHaveBeenCalledTimes(1);
  });

  it('asks nothing when this browser has no alerts', async () => {
    browserWith(null);
    await signOffBrowser();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('asks nothing in a browser that can\'t show alerts', async () => {
    await signOffBrowser();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('never holds up signing out for long', async () => {
    vi.useFakeTimers();
    browserWith(subscription());
    fetch.mockImplementation(() => new Promise(() => {}));
    let done = false;
    const out = signOffBrowser().then(() => {
      done = true;
    });
    await vi.advanceTimersByTimeAsync(SIGN_OFF_WAIT_MS - 100);
    expect(done).toBe(false);
    await vi.advanceTimersByTimeAsync(200);
    await out;
    expect(done).toBe(true);
  });
});

describe('opening the website links its alerts to this sign-in', () => {
  it('asks the server about this browser\'s alerts', async () => {
    const sub = subscription();
    browserWith(sub);
    await linkBrowser();
    expect(calls(fetch)).toEqual(['POST /api/account/browser/check']);
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ endpoint: sub.endpoint });
  });

  it('asks nothing when this browser has no alerts, and never throws', async () => {
    browserWith(null);
    await linkBrowser();
    expect(fetch).not.toHaveBeenCalled();
    browserWith(subscription());
    fetch.mockImplementation(async () => {
      throw new TypeError('Failed to fetch');
    });
    await expect(linkBrowser()).resolves.toBeUndefined();
  });
});
