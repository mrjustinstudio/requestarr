// Draws the website's icons from requestarr.app's mark (a magnifying glass,
// and a pink dot with a plus at its top right, on a 56-unit square). Run:
//   node scripts/make-icons.mjs
// from frontend/. Writes into public/ with no image tools needed:
//   favicon.svg            the tab icon; light or dark with the browser
//   favicon-dark.png       32 px tab icons for browsers without SVG ones,
//   favicon-light.png      picked by the browser's light or dark setting
//   apple-touch-icon.png   iPhone and iPad home screens (dark, square)
//   icon-192.png, icon-512.png, icon-maskable-512.png   manifest.webmanifest
// The two looks are the phone app's Indigo · Dark and Indigo · Light.

import { writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deflateSync } from 'node:zlib';

export const LOOKS = {
  dark: { background: '#141641', ring: '#a5b4fc', dot: '#fb7185', plus: '#2a0a12' },
  light: { background: '#eef0ff', ring: '#4f46e5', dot: '#f43f5e', plus: '#ffffff' },
};

const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));

function nearSegment(x, y, ax, ay, bx, by, r) {
  const dx = bx - ax;
  const dy = by - ay;
  const t = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)));
  const px = ax + t * dx - x;
  const py = ay + t * dy - y;
  return px * px + py * py <= r * r;
}

// Which part of the mark a point of the 56-unit square is on, in the order
// the SVG paints them: the plus over the dot over the glass.
function partAt(x, y) {
  if (nearSegment(x, y, 41, 11.5, 41, 18.5, 1.1) || nearSegment(x, y, 37.5, 15, 44.5, 15, 1.1)) {
    if ((x - 41) ** 2 + (y - 15) ** 2 <= 49) return 'plus';
  }
  if ((x - 41) ** 2 + (y - 15) ** 2 <= 49) return 'dot';
  const d = Math.hypot(x - 24, y - 24);
  if (d >= 9 && d <= 13) return 'ring';
  if (nearSegment(x, y, 32, 32, 41, 41, 2.25)) return 'ring';
  return 'background';
}

function inTile(x, y) {
  // The rounded square, corner radius 13, as in the SVG.
  const r = 13;
  const cx = Math.min(Math.max(x, r), 56 - r);
  const cy = Math.min(Math.max(y, r), 56 - r);
  return x >= 0 && x <= 56 && y >= 0 && y <= 56 && (x - cx) ** 2 + (y - cy) ** 2 <= r * r;
}

// RGBA pixels for one icon. ``tile``: the rounded square with clear corners
// (tab icons); otherwise the colour fills the whole square (home screens,
// which round it themselves). ``scale`` shrinks the mark towards its middle,
// for icons that a phone crops to a circle.
export function draw(size, look, { tile = true, scale = 1 } = {}) {
  const colour = Object.fromEntries(Object.entries(look).map(([k, v]) => [k, hex(v)]));
  const n = 4;
  const px = Buffer.alloc(size * size * 4);
  const cx = scale === 1 ? 28 : 29.5;
  const cy = scale === 1 ? 28 : 25.6;
  for (let j = 0; j < size; j++) {
    for (let i = 0; i < size; i++) {
      let r = 0;
      let g = 0;
      let b = 0;
      let a = 0;
      for (let sj = 0; sj < n; sj++) {
        for (let si = 0; si < n; si++) {
          const u = (i + (si + 0.5) / n) / size;
          const v = (j + (sj + 0.5) / n) / size;
          const x = cx + (u - 0.5) * (56 / scale);
          const y = cy + (v - 0.5) * (56 / scale);
          if (tile && !inTile(u * 56, v * 56)) continue;
          const c = colour[partAt(x, y)];
          r += c[0];
          g += c[1];
          b += c[2];
          a += 1;
        }
      }
      const o = (j * size + i) * 4;
      if (a) {
        px[o] = Math.round(r / a);
        px[o + 1] = Math.round(g / a);
        px[o + 2] = Math.round(b / a);
      }
      px[o + 3] = Math.round((a / (n * n)) * 255);
    }
  }
  return px;
}

const CRC = new Int32Array(256).map((_, k) => {
  let c = k;
  for (let i = 0; i < 8; i++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c;
});

function crc32(buf) {
  let c = -1;
  for (const byte of buf) c = CRC[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ -1) >>> 0;
}

function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length);
  const body = Buffer.concat([Buffer.from(type, 'ascii'), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(body));
  return Buffer.concat([len, body, crc]);
}

export function png(size, px) {
  const head = Buffer.alloc(13);
  head.writeUInt32BE(size, 0);
  head.writeUInt32BE(size, 4);
  head[8] = 8; // bits per channel
  head[9] = 6; // RGBA
  const raw = Buffer.alloc(size * (size * 4 + 1));
  for (let y = 0; y < size; y++) {
    raw[y * (size * 4 + 1)] = 0;
    px.copy(raw, y * (size * 4 + 1) + 1, y * size * 4, (y + 1) * size * 4);
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', head),
    chunk('IDAT', deflateSync(raw, { level: 9 })),
    chunk('IEND', Buffer.alloc(0)),
  ]);
}

// The tab icon: dark, or light when the browser is set to light.
export function faviconSvg() {
  const { dark: d, light: l } = LOOKS;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 56 56">
  <style>
    .bg { fill: ${d.background}; }
    .glass { stroke: ${d.ring}; }
    .dot { fill: ${d.dot}; }
    .plus { stroke: ${d.plus}; }
    @media (prefers-color-scheme: light) {
      .bg { fill: ${l.background}; }
      .glass { stroke: ${l.ring}; }
      .dot { fill: ${l.dot}; }
      .plus { stroke: ${l.plus}; }
    }
  </style>
  <rect class="bg" width="56" height="56" rx="13"/>
  <circle class="glass" cx="24" cy="24" r="11" fill="none" stroke-width="4"/>
  <path class="glass" d="M32 32 l9 9" stroke-width="4.5" stroke-linecap="round"/>
  <circle class="dot" cx="41" cy="15" r="7"/>
  <path class="plus" d="M41 11.5 v7 M37.5 15 h7" stroke-width="2.2" stroke-linecap="round"/>
</svg>
`;
}

export function plan() {
  const { dark, light } = LOOKS;
  return [
    ['favicon.svg', () => faviconSvg()],
    ['favicon-dark.png', () => png(32, draw(32, dark))],
    ['favicon-light.png', () => png(32, draw(32, light))],
    ['apple-touch-icon.png', () => png(180, draw(180, dark, { tile: false }))],
    ['icon-192.png', () => png(192, draw(192, dark))],
    ['icon-512.png', () => png(512, draw(512, dark))],
    ['icon-maskable-512.png', () => png(512, draw(512, dark, { tile: false, scale: 0.8 }))],
  ];
}

if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  const out = join(dirname(fileURLToPath(import.meta.url)), '..', 'public');
  for (const [name, make] of plan()) {
    writeFileSync(join(out, name), make());
    console.log('wrote', name);
  }
}
