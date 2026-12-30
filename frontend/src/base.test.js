import { afterEach, describe, expect, it, vi } from 'vitest';
import { readBase } from './base.js';

const docWith = (content) => {
  const doc = document.implementation.createHTMLDocument('x');
  if (content !== undefined) {
    const meta = doc.createElement('meta');
    meta.setAttribute('name', 'requestarr-base');
    meta.setAttribute('content', content);
    doc.head.append(meta);
  }
  return doc;
};

describe('URL base', () => {
  afterEach(() => {
    document.querySelector('meta[name="requestarr-base"]')?.remove();
    vi.resetModules();
  });

  it('reads the base the server wrote into the page', () => {
    expect(readBase(docWith('/requestarr'))).toBe('/requestarr');
    expect(readBase(docWith('/requestarr/'))).toBe('/requestarr');
    expect(readBase(docWith(''))).toBe('');
    expect(readBase(docWith('/'))).toBe('');
    expect(readBase(docWith())).toBe('');
  });

  it('calls the server and builds links under the base', async () => {
    const meta = document.createElement('meta');
    meta.setAttribute('name', 'requestarr-base');
    meta.setAttribute('content', '/requestarr');
    document.head.append(meta);
    vi.resetModules();
    const fetchMock = vi.fn(() =>
      Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ setup_needed: false, user: null }) }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const { api } = await import('./api.js');
    const { withBase } = await import('./base.js');
    await api('/auth/status');
    expect(fetchMock.mock.calls[0][0]).toBe('/requestarr/api/auth/status');
    expect(withBase('/privacy')).toBe('/requestarr/privacy');
  });
});
