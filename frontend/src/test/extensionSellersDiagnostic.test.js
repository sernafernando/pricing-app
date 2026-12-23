/**
 * The ML Side Panel extension's sellers reader (extensions/ml-sidepanel/sellers.js) on a `/p/{cpid}/s` page it
 * cannot read. The list is still never sent (a list with a hole could hide the cheapest rival), but
 * `diagnoseCatalogSellers` now says why: a `parse_failed` diagnostic with the page's shape (what failed, counts,
 * ML's class names around the list) and nothing a seller shows (no listing ids, prices, nicknames or titles), so
 * real use tells what breaks on ML's real page while the owner's capture is pending (#2411).
 *
 * The extension's script is a plain content script (no module): it is evaluated here as Chrome would, in its own scope.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { cwd } from 'node:process';
import vm from 'node:vm';
import { JSDOM } from 'jsdom';

const EXTENSION = resolve(cwd(), '../extensions/ml-sidepanel');
const FIXTURE = readFileSync(resolve(EXTENSION, 'tests/fixtures/sellers-list.html'), 'utf8');
const SELLERS_URL = 'https://www.mercadolibre.com.ar/p/MLA61813247/s';
// What a seller shows on the fixture page: none of it may leave in a diagnostic.
const SELLER_DATA = ['MLA2000000001', 'MLA1000000001', 'MLA1000000002', 'TECNO', 'GAUSSONLINE', '2323853', '2.323.853',
  '2722958', '2.722.958', '2902258', '2.902.258', 'Asus', 'Zenbook'];

function diagnose(html, url = SELLERS_URL) {
  const dom = new JSDOM(html, { url });
  const context = vm.createContext({ URL, console: { warn() {} } });
  vm.runInContext(readFileSync(resolve(EXTENSION, 'sellers.js'), 'utf8'), context);
  // The script runs in its own realm: compare a plain copy of what it returns.
  return JSON.parse(JSON.stringify(context.diagnoseCatalogSellers(dom.window.document) ?? null));
}

const COUNTS = {
  markers: 2,
  prices: 3,
  money_amounts: 5,
  unreadable: 0,
  missing: 0,
  item_inputs: 2,
  data_item_ids: 0,
  filter_links: 0,
  listing_links: 2,
  profile_links: 1,
};

describe('diagnoseCatalogSellers', () => {
  it('says nothing when the list is read in full (it is sent)', () => {
    expect(diagnose(FIXTURE)).toBeNull();
  });

  it('says nothing outside a sellers list page', () => {
    expect(diagnose(FIXTURE, 'https://www.mercadolibre.com.ar/p/MLA61813247')).toBeNull();
  });

  it('a seller row without a readable price: unreadable_rows, with the counts and the list markup', () => {
    const html = FIXTURE.replace('<span class="andes-money-amount__fraction">2.902.258</span>', '<span>a consultar</span>');

    expect(diagnose(html)).toEqual({
      catalog_product_id: 'MLA61813247',
      reason: 'unreadable_rows',
      counts: { ...COUNTS, unreadable: 1 },
      root: { tag: 'tbody', classes: ['ui-pdp-other-sellers'] },
    });
  });

  it('a paginated list: paginated', () => {
    const html = FIXTURE.replace('</table>', '</table><ul class="andes-pagination"><li>2</li></ul>');

    expect(diagnose(html)).toMatchObject({ catalog_product_id: 'MLA61813247', reason: 'paginated', root: null });
  });

  it('rows marked in markup the reader does not know: no_row_markers', () => {
    const html = FIXTURE.replaceAll('name="item_id"', 'name="listing"');

    expect(diagnose(html)).toMatchObject({
      reason: 'no_row_markers',
      counts: { markers: 0, item_inputs: 0 },
      root: null,
    });
  });

  it('a marked seller whose only price is struck through: marked_without_price', () => {
    const html = FIXTURE.replace(
      '<span class="andes-money-amount"><span class="andes-money-amount__currency-symbol">$</span><span class="andes-money-amount__fraction">2.722.958</span></span>',
      '<s><span class="andes-money-amount"><span class="andes-money-amount__currency-symbol">$</span><span class="andes-money-amount__fraction">2.722.958</span></span></s>',
    );

    expect(diagnose(html)).toMatchObject({ reason: 'marked_without_price', counts: { missing: 1 } });
  });

  it('never carries what a seller shows: listing ids, prices, nicknames or titles', () => {
    const pages = [
      FIXTURE.replace('<span class="andes-money-amount__fraction">2.902.258</span>', '<span>a consultar</span>'),
      FIXTURE.replace('</table>', '</table><nav aria-label="Paginación"></nav>'),
      FIXTURE.replaceAll('name="item_id"', 'name="listing"'),
      // ML class names are kept, any other class token is dropped (a text-like or id-like token could be data).
      FIXTURE.replace(
        '<table class="ui-pdp-other-sellers">',
        '<table class="ui-pdp-other-sellers andes-table--flat MLA2000000001 TECNO_STORE x item-2722958">',
      )
        .replace('<span class="andes-money-amount__fraction">2.902.258</span>', '<span>a consultar</span>'),
    ];

    for (const page of pages) {
      const sent = JSON.stringify(diagnose(page));
      expect(sent).not.toBe('null');
      for (const data of SELLER_DATA) expect(sent).not.toContain(data);
    }
    expect(diagnose(pages[3]).root.classes).toEqual(['ui-pdp-other-sellers', 'andes-table--flat']);
  });
});
