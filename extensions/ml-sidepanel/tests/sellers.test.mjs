// node --test tests/  (needs jsdom: NODE_PATH=<a node_modules that has jsdom>)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import vm from 'node:vm';

const require = createRequire(import.meta.url);
const { JSDOM } = require('jsdom');
const root = new URL('../', import.meta.url);
const SELLERS_URL = 'https://www.mercadolibre.com.ar/p/MLA61813247/s';

function load(html, url = SELLERS_URL) {
  const dom = new JSDOM(html, { url });
  const logs = [];
  const context = vm.createContext({ URL, document: dom.window.document, console: { warn: (...a) => logs.push(a.join(' ')) } });
  vm.runInContext(readFileSync(new URL('sellers.js', root), 'utf8'), context);
  // The script runs in its own realm: compare plain copies of what it returns.
  return { read: () => JSON.parse(JSON.stringify(context.readCatalogSellers(dom.window.document))), context, dom, logs };
}

const fixture = readFileSync(new URL('tests/fixtures/sellers-list.html', root), 'utf8');

test('reads every seller row with its current price, tier and badges', () => {
  assert.deepEqual(load(fixture).read(), {
    catalogId: 'MLA61813247',
    competitors: [
      {
        item_id: 'MLA2000000001', price: 2323853.25, currency_id: 'ARS', seller_nickname: 'TECNO STORE',
        listing_type_id: 'gold_special', installments: 0, shipping_free: true, is_full: true,
      },
      {
        item_id: 'MLA1000000001', price: 2722958, currency_id: 'ARS', seller_nickname: 'GAUSSONLINE',
        listing_type_id: 'gold_pro', installments: 6, listing_label: 'Mismo precio en 6 cuotas',
      },
      {
        item_id: 'MLA1000000002', price: 2902258, currency_id: 'ARS',
        listing_type_id: 'gold_pro', installments: 12, listing_label: 'Mismo precio en 12 cuotas', shipping_free: true,
      },
    ],
  });
});

test('only on a sellers list page', () => {
  assert.equal(load(fixture, 'https://www.mercadolibre.com.ar/p/MLA61813247').read(), null);
  assert.equal(load(fixture, 'https://articulo.mercadolibre.com.ar/MLA-1000000001-x').read(), null);
});

test('a paginated list is not sent', () => {
  const html = fixture.replace('</table>', '</table><nav class="andes-pagination"><a href="?page=2">2</a></nav>');
  assert.equal(load(html).read(), null);
});

test('a seller row without a readable price drops the whole list', () => {
  const html = fixture.replace('<span class="andes-money-amount__fraction">2.902.258</span>', '<span class="andes-money-amount__fraction">consultar</span>');
  assert.equal(load(html).read(), null);
});

test('a price in another currency than ARS or USD drops the whole list', () => {
  const html = fixture.replace('<span class="andes-money-amount__currency-symbol">$</span><span class="andes-money-amount__fraction">2.722.958', '<span class="andes-money-amount__currency-symbol">€</span><span class="andes-money-amount__fraction">2.722.958');
  assert.equal(load(html).read(), null);
});

test('a page without seller rows gives nothing', () => {
  assert.equal(load('<html><body><a href="https://articulo.mercadolibre.com.ar/MLA-3000000009-x">x</a></body></html>').read(), null);
});

test('sellersCatalogId takes only the /p/{id}/s path', () => {
  const { context } = load(fixture);
  assert.equal(context.sellersCatalogId('/p/mla61813247/s'), 'MLA61813247');
  assert.equal(context.sellersCatalogId('/p/MLA61813247/s/'), 'MLA61813247');
  assert.equal(context.sellersCatalogId('/p/MLA61813247'), null);
  assert.equal(context.sellersCatalogId('/p/MLA61813247/s/extra'), null);
});

// ---- vpfdiseno review (money): fail closed, never a list with holes or fake rivals ----

const row = (price, idMarkup) => `<tr><td><span class="andes-money-amount"><span class="andes-money-amount__currency-symbol">$</span><span class="andes-money-amount__fraction">${price}</span></span></td><td>${idMarkup}</td></tr>`;
const input = (id) => `<form><input type="hidden" name="item_id" value="${id}"></form>`;
const pdpLink = (id) => `<a href="https://www.mercadolibre.com.ar/p/MLA61813247?pdp_filters=item_id:${id}">Ver</a>`;
const list = (...rows) => `<html><body><table><tbody>${rows.join('')}</tbody></table></body></html>`;

test('probe: a rival row whose item id cannot be read drops the whole list (no 100k rival silently lost)', () => {
  const { read, logs } = load(list(row('95.000', input('MLA2000000001')), row('100.000', 'Vendedor sin link'), row('120.000', input('MLA1000000001'))));
  assert.equal(read(), null);
  assert.match(logs.join('\n'), /not sent: 1 of 3 seller rows unreadable/);
});

test('probe: a catalog link is never a rival (fake MLA99999999 at 90k)', () => {
  const html = list(
    row('95.000', input('MLA2000000001')),
    row('90.000', '<a href="https://www.mercadolibre.com.ar/p/MLA99999999">Otro producto</a>'),
    row('120.000', input('MLA1000000001')),
  );
  assert.equal(load(html).read(), null);
});

test('a catalog link outside the sellers list (related products) is ignored', () => {
  const html = list(row('95.000', input('MLA2000000001')), row('120.000', input('MLA1000000001'))).replace(
    '</body>',
    '<section><ul><li><span class="andes-money-amount"><span class="andes-money-amount__currency-symbol">$</span><span class="andes-money-amount__fraction">90.000</span></span><a href="https://www.mercadolibre.com.ar/p/MLA99999999">x</a></li></ul></section></body>',
  );
  assert.deepEqual(load(html).read().competitors.map((c) => c.item_id), ['MLA2000000001', 'MLA1000000001']);
});

test('probe: sellers linked through pdp_filters keep their own item ids, never the catalog id (no collapsed sellers)', () => {
  const html = list(row('95.000', pdpLink('MLA2000000001')), row('100.000', pdpLink('MLA2000000002')), row('120.000', pdpLink('MLA1000000001')));
  assert.deepEqual(load(html).read().competitors.map((c) => [c.item_id, c.price]), [
    ['MLA2000000001', 95000], ['MLA2000000002', 100000], ['MLA1000000001', 120000],
  ]);
});

test('the catalog id is never taken as an item id', () => {
  assert.equal(load(list(row('95.000', input('MLA61813247')))).read(), null);
});

test('a seller repeated with the same price is kept once; with another price the list is not sent', () => {
  const same = list(row('95.000', input('MLA2000000001')), row('95.000', pdpLink('MLA2000000001')), row('120.000', input('MLA1000000001')));
  assert.deepEqual(load(same).read().competitors.map((c) => c.item_id), ['MLA2000000001', 'MLA1000000001']);
  const clash = list(row('95.000', input('MLA2000000001')), row('97.000', input('MLA2000000001')), row('120.000', input('MLA1000000001')));
  assert.equal(load(clash).read(), null);
});

test('a row with two different item ids is not guessed', () => {
  assert.equal(load(list(row('95.000', input('MLA2000000001') + input('MLA2000000002')))).read(), null);
});

test('a zero price drops the whole list', () => {
  assert.equal(load(list(row('0', input('MLA2000000001')), row('120.000', input('MLA1000000001')))).read(), null);
});

test('a marked seller row without a readable current price drops the whole list and is logged', () => {
  const html = list(
    row('95.000', input('MLA2000000001')),
    `<tr><td><span class="price">$ 80.000</span></td><td>${input('MLA2000000003')}</td></tr>`,
    row('120.000', input('MLA1000000001')),
  );
  const { read, logs } = load(html);
  assert.equal(read(), null);
  assert.match(logs.join('\n'), /not sent: 1 marked seller without a readable price \(MLA2000000003\)/);
});
