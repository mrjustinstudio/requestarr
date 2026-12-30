import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from './api';

afterEach(() => vi.unstubAllGlobals());

describe('api', () => {
  it.each([502, 503, 504])("says Requestarr isn't answering for a proxy's %i", async (status) => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('<html>Bad gateway</html>', { status })));
    await expect(api('/requests')).rejects.toMatchObject({ status, message: expect.stringMatching(/isn't answering right now \(it may be restarting\)/) });
  });

  it("keeps the server's own words, and says when nothing answers", async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ detail: 'Sonarr is busy.' }, { status: 503 })));
    await expect(api('/requests')).rejects.toMatchObject({ message: 'Sonarr is busy.' });
    vi.stubGlobal('fetch', vi.fn(async () => {
      throw new TypeError('Failed to fetch');
    }));
    await expect(api('/requests')).rejects.toMatchObject({ status: 0, message: expect.stringMatching(/^Can't reach Requestarr right now/) });
  });
});
