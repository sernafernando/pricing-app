// Runs inside ML pages (catalog.js is loaded first). Once ML finishes loading it
// grabs keyboard focus and swallows our shortcuts before the browser sees them,
// so when this page lives inside our side panel we catch the keys ourselves.
const inOurPanel = Array.from(location.ancestorOrigins || []).includes(
  `chrome-extension://${chrome.runtime.id}`,
);

if (inOurPanel) {
  window.addEventListener(
    'keydown',
    (event) => {
      if (!event.altKey || event.ctrlKey || event.metaKey || event.code !== 'KeyM') return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!chrome.runtime?.id) return;
      // Alt+M closes the panel, Alt+Shift+M loads the catalog competition page.
      chrome.runtime.sendMessage({ type: event.shiftKey ? 'ml-catalog-open' : 'ml-panel-close' });
    },
    true,
  );

  // Tell the extension which catalog the panel is showing, so the shortcut also
  // works when the active tab is not an ML page (e.g. the pricing app).
  window.addEventListener('load', () => {
    if (window !== window.top && window.parent === window.top && chrome.runtime?.id) {
      chrome.runtime.sendMessage({ type: 'ml-panel-page', catalogId: catalogIdFromDocument(document) });
      if (sellersCatalogId(location.pathname)) sendSellersOnceSettled();
    }
  });
} else if (window === window.top) {
  // The background asks the active ML tab which catalog product it belongs to.
  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg?.type === 'ml-catalog-id') sendResponse({ catalogId: catalogIdFromDocument(document) });
  });
}

// The sellers list (/p/{id}/s) shown in the panel goes to the Pricing app (owner L54/L55), once per page load.
// ML may render rows after `load`, so wait until two reads in a row agree; give up after ~15 s.
function sendSellersOnceSettled() {
  let previous = null;
  let tries = 0;
  const timer = setInterval(() => {
    tries += 1;
    const read = readCatalogSellers(document);
    const signature = read ? JSON.stringify(read.competitors) : null;
    if (signature && signature === previous) {
      clearInterval(timer);
      if (chrome.runtime?.id) {
        chrome.runtime.sendMessage({ type: 'ml-catalog-sellers', catalogId: read.catalogId, competitors: read.competitors });
      }
    } else if (tries >= 15) {
      clearInterval(timer);
      // After an extension reload this orphaned script has no runtime (getManifest would throw).
      if (!chrome.runtime?.id) return;
      // The list is not sent; its parse_failed diagnostic (the page's shape, no seller data) is, so real use tells
      // what breaks on ML's page (#2411).
      // Read in full but never twice alike within the wait: 'unsettled'.
      const diagnosis = diagnoseCatalogSellers(document) || {
        catalog_product_id: sellersCatalogId(location.pathname),
        reason: 'unsettled',
        counts: null,
        root: null,
      };
      const diagnostic = { ...diagnosis, extension_version: chrome.runtime.getManifest().version };
      chrome.runtime.sendMessage({ type: 'ml-catalog-sellers-unreadable', diagnostic });
    }
    previous = signature;
  }, 1000);
}
