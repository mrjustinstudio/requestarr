import { useLayoutEffect, useRef } from 'react';

// A change in width smaller than this is the page's scroll bar coming or going.
const SCROLL_BAR = 24;

// Cards in a grid that line up: every card gets room for the longest
// description (--card-head) and the longest list of saved settings
// (--card-body), so the boxes start and end at the same height in every row.
// It's a minimum, so a card opened with Edit grows alone (equal grid rows
// would stretch all the others with it). The cards use it from lg up; in one
// column each keeps its own height.
//
// Put the ref on the grid. Inside it, data-card-head and data-card-body mark
// what's measured: the content itself, not the box that gets the room.
export function useEvenCards() {
  const ref = useRef(null);
  useLayoutEffect(() => {
    const grid = ref.current;
    let width = 0;
    let room = {};
    const measure = () => {
      // Room is only taken back when the window changes size: the card that
      // set it may just have been opened with Edit, and the others shouldn't jump.
      if (Math.abs(grid.clientWidth - width) > SCROLL_BAR) {
        room = {};
        width = grid.clientWidth;
      }
      for (const part of ['card-head', 'card-body']) {
        for (const el of grid.querySelectorAll(`[data-${part}]`)) {
          room[part] = Math.max(room[part] || 0, Math.ceil(el.getBoundingClientRect().height));
        }
        if (room[part]) grid.style.setProperty(`--${part}`, `${room[part]}px`);
      }
    };
    measure();
    const changes = new MutationObserver(measure);
    changes.observe(grid, { childList: true, characterData: true, subtree: true });
    const sizes = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    sizes?.observe(grid);
    return () => {
      changes.disconnect();
      sizes?.disconnect();
    };
  }, []);
  return ref;
}
