// Shared by the background worker and the ML content script: finds the ML
// catalog product id (MLA…) behind a page, without calling the ML API.
const CATALOG_ID_IN_PATH = /\/p\/(MLA\d+)(?:[/?#]|$)/i;
const CATALOG_ID_IN_JSON = /"catalog_product_id"\s*:\s*"(MLA\d+)"/i;

// Catalog pages live under /p/MLA… (also item views reached from a catalog, e.g. /p/MLA…?pdp_filters=item_id:…).
function catalogIdFromUrl(url) {
  if (typeof url !== 'string' || !/^https:\/\/([a-z0-9-]+\.)*mercadolibre\.com(\.ar)?\//i.test(url)) return null;
  const match = CATALOG_ID_IN_PATH.exec(new URL(url).pathname);
  return match ? match[1].toUpperCase() : null;
}

// Item pages (articulo.mercadolibre.com.ar/MLA-…) that belong to a catalog point to it
// in their canonical/og:url or in the embedded state. Related-product links are ignored on purpose.
function catalogIdFromDocument(doc) {
  const linked = [
    doc.location?.href,
    doc.querySelector('link[rel="canonical"]')?.href,
    doc.querySelector('meta[property="og:url"]')?.content,
  ];
  for (const url of linked) {
    const id = catalogIdFromUrl(url);
    if (id) return id;
  }
  for (const script of doc.scripts) {
    const match = CATALOG_ID_IN_JSON.exec(script.textContent);
    if (match) return match[1].toUpperCase();
  }
  return null;
}

// Sellers list ("other buying options") of a catalog product; the logged-in session serves it without the slug.
function catalogCompetitionUrl(catalogId) {
  return `https://www.mercadolibre.com.ar/p/${catalogId}/s`;
}
