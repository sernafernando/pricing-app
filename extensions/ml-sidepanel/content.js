// Lets the page detect the extension before choosing between the panel and a new tab, and tells it which version is
// installed (Pricing's "Extensión ML Side Panel" guide shows installed vs latest).
document.documentElement.dataset.mlPanel = '1';
document.documentElement.dataset.mlPanelVersion = chrome.runtime.getManifest().version;

// Is a newer version served by this Pricing? (update-check.js; quiet on any failure). The page's session token is in
// its localStorage, which the content script shares.
(() => {
  let token = null;
  try {
    token = window.localStorage.getItem('token');
  } catch (err) {
    return;
  }
  mlPanelCheckUpdate({
    installed: chrome.runtime.getManifest().version,
    origin: window.location.origin,
    token,
    fetchImpl: (url, init) => fetch(url, init),
    store: {
      set: (values) => chrome.storage.local.set(values),
      remove: (key) => chrome.storage.local.remove(key),
    },
  });
})();

// Relays window.postMessage({ type: 'ml-open', url }) from the pricing page to the extension.
window.addEventListener('message', (event) => {
  if (event.source !== window || event.origin !== window.location.origin) return;
  if (event.data?.type !== 'ml-open') return;
  // After an extension reload/update this orphaned script loses its runtime until the page reloads.
  if (!chrome.runtime?.id) {
    console.warn('ML panel extension was updated; reload the page.');
    return;
  }
  chrome.runtime.sendMessage({ type: 'ml-open', url: event.data.url });
});

// Hands a sellers list read in the side panel to the Pricing page, which stores it with the user's session
// (useSidePanelCatalogCapture), and answers the extension with the page's result.
const CAPTURE_TIMEOUT_MS = 20000;

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  // A sellers list the panel could not read: its diagnostic goes to the page, which logs it in the backend (#2411).
  if (sender.id === chrome.runtime.id && msg?.type === 'ml-catalog-parse-failed') {
    window.postMessage({ type: 'ml-catalog-parse-failed', diagnostic: msg.diagnostic }, window.location.origin);
    sendResponse({ ok: true });
    return;
  }
  if (sender.id !== chrome.runtime.id || msg?.type !== 'ml-catalog-capture') return;
  relayCapture(msg.catalogId, msg.competitors).then(sendResponse);
  return true; // answered asynchronously
});

function relayCapture(catalogId, competitors) {
  return new Promise((resolve) => {
    const done = (result) => {
      clearTimeout(timer);
      window.removeEventListener('message', onResult);
      resolve(result);
    };
    const onResult = (event) => {
      if (event.source !== window || event.origin !== window.location.origin) return;
      const data = event.data;
      if (data?.type !== 'ml-catalog-capture-result') return;
      // A malformed capture is answered without a catalog id.
      if (data.catalog_product_id !== catalogId && data.catalog_product_id !== null) return;
      done(data.ok ? { ok: true, mlas: data.mlas, c2Eligible: data.c2_eligible === true } : { ok: false, error: data.error });
    };
    const timer = setTimeout(
      () => done({ ok: false, error: 'Pricing did not answer (is the user logged in?).' }),
      CAPTURE_TIMEOUT_MS,
    );
    window.addEventListener('message', onResult);
    window.postMessage(
      { type: 'ml-catalog-capture', catalog_product_id: catalogId, competitors },
      window.location.origin,
    );
  });
}
