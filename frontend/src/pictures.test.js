// Pictures from other sites come through Requestarr (/api/covers), and one
// that fails shows the placeholder. Copied from Bindarr's covers.test.js.
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, test } from 'vitest';

import { COVER_PLACEHOLDER, coverFallback, imageSrc } from './pictures.js';

describe('imageSrc', () => {
  test('a picture on another site comes through Requestarr', () => {
    expect(imageSrc('https://image.tmdb.org/t/p/w342/a.jpg?x=1&y=2')).toBe(
      '/api/covers?url=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw342%2Fa.jpg%3Fx%3D1%26y%3D2',
    );
    expect(imageSrc('HTTP://a.example.org/1.png')).toMatch(/^\/api\/covers\?url=/);
    expect(imageSrc('//a.example.org/1.png')).toBe('/api/covers?url=https%3A%2F%2Fa.example.org%2F1.png');
  });

  test("Requestarr's own pictures and nothing stay as they are", () => {
    expect(imageSrc('/api/account/photo/3?v=1')).toBe('/api/account/photo/3?v=1');
    expect(imageSrc(null)).toBe(undefined);
    expect(imageSrc('')).toBe('');
    expect(imageSrc('data:image/png;base64,AAAA')).toBe('data:image/png;base64,AAAA');
  });
});

describe('coverFallback', () => {
  test('a picture that fails shows the placeholder, once', () => {
    const stop = coverFallback(document);
    const img = document.createElement('img');
    img.src = imageSrc('https://image.tmdb.org/1.jpg');
    document.body.appendChild(img);
    img.dispatchEvent(new Event('error'));
    expect(img.getAttribute('src')).toBe(COVER_PLACEHOLDER);
    img.dispatchEvent(new Event('error'));
    expect(img.getAttribute('src')).toBe(COVER_PLACEHOLDER);
    stop();
  });

  test('a picture given a new address that fails too shows the placeholder again', () => {
    // React keeps the <img> when a page moves to another title.
    const stop = coverFallback(document);
    const img = document.createElement('img');
    document.body.appendChild(img);
    img.src = imageSrc('https://image.tmdb.org/1.jpg');
    img.dispatchEvent(new Event('error'));
    img.src = imageSrc('https://image.tmdb.org/2.jpg');
    img.dispatchEvent(new Event('error'));
    expect(img.getAttribute('src')).toBe(COVER_PLACEHOLDER);
    stop();
  });

  test('other pictures are left alone', () => {
    const stop = coverFallback(document);
    const img = document.createElement('img');
    img.src = '/api/account/photo/3';
    document.body.appendChild(img);
    img.dispatchEvent(new Event('error'));
    expect(img.getAttribute('src')).toBe('/api/account/photo/3');
    stop();
  });
});

// The page's CSP blocks a picture from anywhere else, so every <img> in the
// website goes through imageSrc, or is one of Requestarr's own files.
test('every picture on the website goes through imageSrc', () => {
  const files = [];
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) walk(path);
      else if (/\.jsx$/.test(name) && !/\.test\.jsx$/.test(name)) files.push(path);
    }
  };
  walk(join(__dirname));
  const loose = [];
  for (const file of files) {
    const text = readFileSync(file, 'utf8');
    for (const m of text.matchAll(/<img\b[^>]*?\bsrc=\{([^}]*)\}/gs)) {
      if (!/^(imageSrc|withBase)\(/.test(m[1].trim())) loose.push(`${file}: ${m[1]}`);
    }
  }
  expect(files.length).toBeGreaterThan(20);
  expect(loose).toEqual([]);
});
