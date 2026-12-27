import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { PosterGrid, PosterRow } from './components/Posters.jsx';

// happy-dom has no layout, so the row's sizes are set by hand.
function size(el, { client, scroll, left = 0 }) {
  Object.defineProperty(el, 'clientWidth', { configurable: true, value: client });
  Object.defineProperty(el, 'scrollWidth', { configurable: true, value: scroll });
  el.scrollLeft = left;
  fireEvent.scroll(el);
}

const arrows = () => screen.queryAllByRole('button', { name: /^Scroll Trending/ }).map((b) => b.getAttribute('aria-label'));

describe('poster rows', () => {
  it('shows an arrow only where there is more to see', () => {
    const { container } = render(
      <PosterRow label="Trending movies">
        <li>One</li>
        <li>Two</li>
      </PosterRow>,
    );
    // Everything fits: no arrows.
    expect(arrows()).toEqual([]);
    const row = container.querySelector('ul.poster-row');
    size(row, { client: 1000, scroll: 3000 });
    expect(arrows()).toEqual(['Scroll Trending movies right']);
    size(row, { client: 1000, scroll: 3000, left: 900 });
    expect(arrows()).toEqual(['Scroll Trending movies left', 'Scroll Trending movies right']);
    size(row, { client: 1000, scroll: 3000, left: 2000 });
    expect(arrows()).toEqual(['Scroll Trending movies left']);
  });

  it('moves one screen of whole posters per click', () => {
    const { container } = render(
      <PosterRow label="Trending movies">
        <li>One</li>
        <li>Two</li>
      </PosterRow>,
    );
    const row = container.querySelector('ul.poster-row');
    row.style.columnGap = '16px';
    row.firstElementChild.getBoundingClientRect = () => ({ width: 130 });
    row.scrollBy = vi.fn();
    size(row, { client: 1000, scroll: 3000, left: 900 });
    // 130 px posters 16 px apart: 1,000 px shows 6 whole ones, 876 px.
    fireEvent.click(screen.getByRole('button', { name: 'Scroll Trending movies right' }));
    expect(row.scrollBy).toHaveBeenLastCalledWith(expect.objectContaining({ left: 876 }));
    fireEvent.click(screen.getByRole('button', { name: 'Scroll Trending movies left' }));
    expect(row.scrollBy).toHaveBeenLastCalledWith(expect.objectContaining({ left: -876 }));
  });

  it('puts grids and rows in a box their posters size themselves to', () => {
    const { container } = render(
      <>
        <PosterGrid>
          <li>A</li>
        </PosterGrid>
        <PosterRow label="Cast" small>
          <li>B</li>
        </PosterRow>
      </>,
    );
    expect(container.querySelector('.posters > ul.poster-grid')).not.toBeNull();
    expect(container.querySelector('.posters.posters-small > ul.poster-row')).not.toBeNull();
  });
});
