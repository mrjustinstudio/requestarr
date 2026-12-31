import { describe, expect, it } from 'vitest';
import { readable } from './channels.js';

describe('readable', () => {
  it('decodes a channel in another alphabet', () => {
    expect(readable('https://www.youtube.com/@%E3%83%8F%E3%83%BC')).toBe('https://www.youtube.com/@\u30cf\u30fc');
  });

  it('keeps an address it cannot decode as it is', () => {
    expect(readable('https://www.youtube.com/@%E3%83')).toBe('https://www.youtube.com/@%E3%83');
  });

  it('leaves a plain address alone', () => {
    expect(readable('https://www.youtube.com/@harbortalk')).toBe('https://www.youtube.com/@harbortalk');
  });
});
