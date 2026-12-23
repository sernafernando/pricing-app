// Reads the sellers list of an ML catalog page (/p/{CATALOG_ID}/s) from the DOM, for the Pricing app
// (owner L54/L55: opening the list enriches the base data). Loaded in ML pages after catalog.js.
//
// Fail-closed: any row it cannot read in full (item id + current price) drops the whole list, because the
// Pricing app ranks against the cheapest rival; a list with a hole could hide one. A paginated list is not
// sent either, for the same reason.

const MAX_SELLERS = 200;
const SELLERS_PATH = /^\/p\/(MLA\d+)\/s\/?$/i;
const ITEM_ID = /^MLA-?(\d{6,15})$/i;
const ITEM_FILTER = /item_id[:=](MLA-?\d{6,15})(?![\d])/i;
const LISTING_PATH = /^\/(MLA-\d{6,15})(?:[-/]|$)/i;
// "Mismo precio en 6 cuotas" / "6 cuotas sin interés": interest-free installments, which ML only gives
// Premium listings (the backend buckets them as gold_pro|N, e.g. "Premium · 6 cuotas").
const INTEREST_FREE = [/mismo precio en (\d{1,2}) cuotas/i, /(\d{1,2}) cuotas sin inter[eé]s/i];

// The catalog id of a sellers-list URL path, or null.
function sellersCatalogId(pathname) {
  const match = SELLERS_PATH.exec(pathname || '');
  return match ? match[1].toUpperCase() : null;
}

function normalizeItemId(raw) {
  const match = ITEM_ID.exec((raw || '').trim());
  return match ? `MLA${match[1]}` : null;
}

// The listing an element names, and whether it marks a seller row of this catalog's list. Only:
//  - a buy form's `item_id` input or a `data-item-id` (row markers);
//  - a link to this catalog filtered to one listing (`/p/{catalog}?pdp_filters=item_id:MLA…`, row marker);
//  - a link to the listing itself (`articulo…/MLA-…`, an id inside a row, not a marker: related products use them too).
// A plain catalog link (`/p/MLA…`) never names a listing, and the catalog id is never an item id.
function itemIdOf(el, catalogId) {
  let itemId = null;
  let marker = false;
  if (el.matches('input[name="item_id"]')) {
    [itemId, marker] = [normalizeItemId(el.value), true];
  } else if (el.hasAttribute('data-item-id')) {
    [itemId, marker] = [normalizeItemId(el.getAttribute('data-item-id')), true];
  } else if (el.matches('a[href]')) {
    let url;
    try {
      url = new URL(el.getAttribute('href'), 'https://www.mercadolibre.com.ar/');
    } catch {
      return null;
    }
    const filtered = ITEM_FILTER.exec(decodeURIComponent(url.search));
    if (filtered && sellersCatalogId(`${url.pathname.replace(/\/$/, '')}/s`) === catalogId) {
      [itemId, marker] = [normalizeItemId(filtered[1]), true];
    } else if (!filtered) {
      const listing = LISTING_PATH.exec(url.pathname);
      itemId = listing ? normalizeItemId(listing[1]) : null;
    }
  }
  if (!itemId || itemId === catalogId) return null;
  return { itemId, marker };
}

function itemIdCarriers(scope, catalogId) {
  const carriers = [];
  scope.querySelectorAll('input[name="item_id"], [data-item-id], a[href]').forEach((el) => {
    const found = itemIdOf(el, catalogId);
    if (found) carriers.push({ el, ...found });
  });
  return carriers;
}

function commonAncestor(elements) {
  let common = elements[0];
  for (const el of elements.slice(1)) {
    while (common && !common.contains(el)) common = common.parentElement;
  }
  return common;
}

// Andes money amounts that are a current price: not the struck-through previous price, not an installment amount.
function currentPrices(row) {
  return Array.from(row.querySelectorAll('.andes-money-amount')).filter(
    (el) =>
      !el.classList.contains('andes-money-amount--previous') &&
      !el.closest('s, del') &&
      // "6 cuotas de $ 492.037": the amount of one installment.
      !/cuotas? de\s*$/i.test((el.parentElement?.textContent || '').split(el.textContent)[0]),
  );
}

function readAmount(el) {
  const fraction = el.querySelector('.andes-money-amount__fraction')?.textContent?.replace(/\./g, '').trim();
  const cents = el.querySelector('.andes-money-amount__cents')?.textContent?.trim() || '0';
  if (!/^\d+$/.test(fraction || '') || !/^\d{1,2}$/.test(cents)) return null;
  const symbol = (el.querySelector('.andes-money-amount__currency-symbol')?.textContent || '$').trim();
  const currency = symbol === '$' ? 'ARS' : /^U\$S|US\$$/.test(symbol) ? 'USD' : null;
  if (!currency) return null;
  return { price: Number(`${fraction}.${cents.padStart(2, '0')}`), currency };
}

// The row of a current price: its largest ancestor inside the list that holds no other current price.
function rowOfPrice(price, root, prices) {
  let node = price;
  while (node !== root) {
    const parent = node.parentElement;
    if (!parent || prices.some((other) => other !== price && parent.contains(other))) break;
    node = parent;
  }
  return node;
}

function sellerNickname(row) {
  for (const link of row.querySelectorAll('a[href*="/perfil/"]')) {
    const match = /\/perfil\/([^/?#]+)/.exec(link.getAttribute('href'));
    if (match) return decodeURIComponent(match[1]).replace(/\+/g, ' ').slice(0, 120);
  }
  for (const el of row.querySelectorAll('*')) {
    if (el.children.length > 2) continue;
    const sold = /^\s*(?:vendido por|tienda oficial)\s+(.+?)\s*$/i.exec(el.textContent || '');
    if (sold) return sold[1].slice(0, 120);
  }
  return undefined;
}

function readRow(row, itemId, priceEl) {
  const amount = readAmount(priceEl);
  if (!amount || !(amount.price > 0)) return null;
  const { price, currency } = amount;
  const text = (row.textContent || '').replace(/\s+/g, ' ');
  const seller = { item_id: itemId, price, currency_id: currency };
  const nickname = sellerNickname(row);
  if (nickname) seller.seller_nickname = nickname;
  const interestFree = INTEREST_FREE.map((re) => re.exec(text)).find(Boolean);
  if (interestFree) {
    seller.listing_type_id = 'gold_pro';
    seller.installments = Number(interestFree[1]);
    seller.listing_label = interestFree[0].slice(0, 60);
  } else {
    seller.listing_type_id = 'gold_special';
    seller.installments = 0;
  }
  if (/env[ií]o gratis|llega gratis/i.test(text)) seller.shipping_free = true;
  // Full is shown as a badge (an icon labelled "Full" or the FULL wordmark); absent means "no data", not "not Full".
  if (row.querySelector('[aria-label="Full" i], [title="Full" i]') || /\bFULL\b/.test(row.textContent || '')) {
    seller.is_full = true;
  }
  return seller;
}

// { catalogId, competitors } for a sellers page whose list is complete and fully readable; null otherwise.
// Fail-closed: one seller row without exactly one readable item id and price drops the whole list (it is
// logged with the count), so the Pricing app never ranks against a list with a hole or a fake rival.
function readCatalogSellers(doc) {
  const parsed = parseCatalogSellers(doc);
  if (!parsed || parsed.failure) {
    if (parsed?.failure?.log) console.warn(`[ml-panel] sellers list not sent: ${parsed.failure.log}`);
    return null;
  }
  return parsed;
}

// Why a sellers list page could not be read, to learn from real use what breaks on ML's page (#2411): null when
// the page is not a sellers list or its list was read in full. The list itself is still never sent. Only the page's
// shape leaves: what failed, counts, and ML's own class names around the list; never what a seller shows (listing
// ids, prices, nicknames, titles), so a class token is kept only when it reads like a stylesheet class.
const CLASS_TOKEN = /^[a-z][a-z0-9]*(?:[-_]{1,2}[a-z0-9]+)+$/; // BEM too: andes-card--flat, ui-pdp__title
const MAX_CLASSES = 8;

function diagnoseCatalogSellers(doc) {
  const parsed = parseCatalogSellers(doc);
  if (!parsed?.failure) return null;
  const { reason, root, unreadable = 0, missing = 0 } = parsed.failure;
  const carriers = itemIdCarriers(doc, parsed.catalogId);
  const kind = (test) => carriers.filter(({ el, marker }) => test(el, marker)).length;
  const counts = {
    markers: carriers.filter((c) => c.marker).length,
    prices: currentPrices(root || doc).length,
    money_amounts: doc.querySelectorAll('.andes-money-amount').length,
    unreadable,
    missing,
    item_inputs: kind((el) => el.matches('input[name="item_id"]')),
    data_item_ids: kind((el) => el.hasAttribute('data-item-id')),
    filter_links: kind((el, marker) => marker && el.matches('a[href]')),
    listing_links: kind((el, marker) => !marker && el.matches('a[href]')),
    profile_links: doc.querySelectorAll('a[href*="/perfil/"]').length,
  };
  return { catalog_product_id: parsed.catalogId, reason, counts, root: root ? describeRoot(root) : null };
}

// The list's tag and the class names of it and its two nearest ancestors (an ML list is often a bare tbody/ul).
function describeRoot(root) {
  const classes = [];
  for (let el = root, depth = 0; el && depth < 3; el = el.parentElement, depth += 1) {
    for (const token of el.classList || []) {
      if (CLASS_TOKEN.test(token) && !/\d{5,}/.test(token) && !classes.includes(token)) classes.push(token);
    }
  }
  return { tag: root.tagName.toLowerCase(), classes: classes.slice(0, MAX_CLASSES) };
}

// The list of a sellers page: { catalogId, competitors } when read in full, { catalogId, failure } when not (its
// `reason`, the list `root` when found, counts and a log line), null when the page is not a sellers list.
function parseCatalogSellers(doc) {
  const catalogId = sellersCatalogId(doc.location?.pathname);
  if (!catalogId) return null;
  const failed = (failure) => ({ catalogId, failure: { root: null, ...failure } });
  if (doc.querySelector('.andes-pagination, nav[aria-label*="pagin" i]')) {
    return failed({ reason: 'paginated', log: 'it is paginated' });
  }
  const markers = itemIdCarriers(doc, catalogId).filter((c) => c.marker);
  if (markers.length === 0) return failed({ reason: 'no_row_markers' });
  // The list: the smallest block holding every seller row marker (and at least one price).
  let root = commonAncestor(markers.map((c) => c.el));
  while (root && currentPrices(root).length === 0) root = root.parentElement;
  if (!root) return failed({ reason: 'no_prices' });
  const prices = currentPrices(root);
  const bySeller = new Map();
  let unreadable = 0;
  for (const priceEl of prices) {
    const row = rowOfPrice(priceEl, root, prices);
    const ids = [...new Set(itemIdCarriers(row, catalogId).map((c) => c.itemId))];
    const seller = ids.length === 1 ? readRow(row, ids[0], priceEl) : null;
    const previous = seller && bySeller.get(seller.item_id);
    if (!seller || (previous && previous.price !== seller.price)) {
      unreadable += 1;
    } else if (!previous) {
      bySeller.set(seller.item_id, seller);
    }
  }
  if (unreadable > 0) {
    const log = `${unreadable} of ${prices.length} seller rows unreadable`;
    return failed({ reason: 'unreadable_rows', root, unreadable, log });
  }
  // Every marked seller must have come out of a priced row: a row whose price is struck-through only, or in
  // other markup, has no current price to walk from, so it would vanish silently (vpfdiseno, b1263ae).
  const missing = [...new Set(markers.map((c) => c.itemId))].filter((itemId) => !bySeller.has(itemId));
  if (missing.length > 0) {
    const noun = missing.length === 1 ? 'seller' : 'sellers';
    const log = `${missing.length} marked ${noun} without a readable price (${missing.join(', ')})`;
    return failed({ reason: 'marked_without_price', root, missing: missing.length, log });
  }
  const competitors = [...bySeller.values()];
  if (competitors.length === 0) return failed({ reason: 'empty', root });
  if (competitors.length > MAX_SELLERS) return failed({ reason: 'too_many', root });
  return { catalogId, competitors };
}
