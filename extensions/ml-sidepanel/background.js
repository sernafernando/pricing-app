importScripts('catalog.js', 'sellers.js');

// Toolbar icon toggles the side panel.
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });

const ALLOWED = /^https:\/\/([a-z0-9-]+\.)*mercadolibre\.com(\.ar)?\//i;

chrome.runtime.onMessage.addListener((msg, sender) => {
  if (msg?.type === 'ml-open' && typeof msg.url === 'string' && ALLOWED.test(msg.url)) {
    // open() must run synchronously inside the user gesture, before any await.
    if (sender.tab?.windowId !== undefined) {
      chrome.sidePanel.open({ windowId: sender.tab.windowId })
        .catch((err) => console.warn('sidePanel.open failed:', err.message));
    }
    // The new page reports its own catalog once it loads. navAt reloads the panel even when it already holds this URL
    // (the user may have navigated inside the frame since): Pricing's Alt+K on the same catalog lands on /s again.
    chrome.storage.session.set({ url: msg.url, panelCatalogId: null, navAt: Date.now(), notice: null });
  }
  if (msg?.type === 'ml-panel-page') {
    chrome.storage.session.set({ panelCatalogId: msg.catalogId || null });
  }
  if (msg?.type === 'ml-catalog-sellers' || msg?.type === 'ml-catalog-sellers-unreadable') {
    // Only from a sellers page loaded in our own panel: a side-panel frame has no tab, and panel.html opened as a
    // tab is still our page. ML tabs never send it (ml-frame.js checks it runs inside the panel).
    const fromPage = sellersCatalogId(sender.url ? new URL(sender.url).pathname : '');
    const inOurPage = !sender.tab || (sender.tab.url || '').startsWith(chrome.runtime.getURL(''));
    if (sender.id !== chrome.runtime.id || !inOurPage || !ALLOWED.test(sender.url || '') || !fromPage) return;
    if (msg.type === 'ml-catalog-sellers-unreadable') {
      notify(UNREADABLE_NOTICE);
      if (msg.diagnostic?.catalog_product_id === fromPage) sendDiagnosticToPricing(msg.diagnostic);
    } else if (msg.catalogId === fromPage && Array.isArray(msg.competitors)) {
      saveInPricing(fromPage, msg.competitors);
    }
  }
  if (msg?.type === 'ml-catalog-open') {
    // Shortcut pressed with focus inside the panel (see ml-frame.js): the panel is already open.
    chrome.tabs.query({ active: true, lastFocusedWindow: true })
      .then(([tab]) => showCatalogCompetition(tab));
  }
});

// Keyboard toggle. The background alone decides open vs close: when the panel
// also reacted to the command it closed itself and the background's open()
// reopened it in the same instant, so the shortcut looked dead.
const openWindows = new Set();
chrome.sidePanel.onOpened?.addListener(({ windowId }) => openWindows.add(windowId));
chrome.sidePanel.onClosed?.addListener(({ windowId }) => openWindows.delete(windowId));
// The service worker can be restarted while a panel is open: re-seed the state.
chrome.runtime.getContexts({ contextTypes: ['SIDE_PANEL'] }).then((contexts) => {
  contexts.forEach((c) => c.windowId !== undefined && openWindows.add(c.windowId));
});

chrome.commands.onCommand.addListener((command, tab) => {
  if (command === 'open-catalog-competition') {
    openCatalogCompetition(tab);
    return;
  }
  if (command !== 'toggle-ml-panel' || tab?.windowId === undefined) return;
  const windowId = tab.windowId;
  // open() must run synchronously inside the shortcut's user gesture.
  const action = openWindows.has(windowId)
    ? chrome.sidePanel.close({ windowId })
    : chrome.sidePanel.open({ windowId });
  action.catch((err) => console.warn('side panel toggle failed:', err.message));
});

// Catalog competition (/p/{CATALOG_ID}/s) for the product the user is looking at.
const NO_CATALOG_NOTICE =
  'No catalog product found for the current page. Open an ML catalog page (/p/MLA…), ' +
  'a listing that belongs to a catalog, or show one in this panel, then press the shortcut again.';

function openCatalogCompetition(tab) {
  if (tab?.windowId !== undefined && !openWindows.has(tab.windowId)) {
    // open() must run synchronously inside the shortcut's user gesture, before resolving the id.
    chrome.sidePanel.open({ windowId: tab.windowId })
      .catch((err) => console.warn('sidePanel.open failed:', err.message));
  }
  showCatalogCompetition(tab);
}

async function showCatalogCompetition(tab) {
  const catalogId = await resolveCatalogId(tab);
  if (catalogId) {
    // navAt forces the panel to reload even when it already holds this URL: the user may have
    // navigated inside the frame (e.g. to the main product page) since it was loaded.
    await chrome.storage.session.set({ url: catalogCompetitionUrl(catalogId), navAt: Date.now(), notice: null });
  } else {
    await chrome.storage.session.set({ notice: { text: NO_CATALOG_NOTICE, at: Date.now() } });
  }
}

// An ML page in the active tab wins; otherwise use what the panel is showing.
async function resolveCatalogId(tab) {
  const tabUrl = tab?.url || '';
  if (ALLOWED.test(tabUrl)) {
    const fromUrl = catalogIdFromUrl(tabUrl);
    if (fromUrl) return fromUrl;
    try {
      const reply = await chrome.tabs.sendMessage(tab.id, { type: 'ml-catalog-id' }, { frameId: 0 });
      return reply?.catalogId || null;
    } catch (err) {
      // Tab opened before the extension was (re)loaded: no content script to answer.
      console.warn('catalog id lookup failed:', err.message);
      return null;
    }
  }
  const { url, panelCatalogId } = await chrome.storage.session.get(['url', 'panelCatalogId']);
  // The frame reports after every load, so it also covers navigation inside the panel.
  return panelCatalogId || catalogIdFromUrl(url) || null;
}

// Sellers list -> Pricing (owner L54/L55). The Pricing tab holds the user's session, so it stores the list
// (content.js hands it to the page); this worker never sees a token.
const PRICING_TABS = ['https://pricing.gaussonline.com.ar/*', 'http://localhost:5173/*'];
const NO_PRICING_NOTICE =
  'Open the Pricing app in a tab (logged in; reload it if the extension was just updated) to store this sellers list.';
const UNREADABLE_NOTICE =
  'Could not read the full sellers list on this page (paginated, or a row without a price), so it was not stored.';

function notify(text, kind = 'warning') {
  chrome.storage.session.set({ notice: { text, kind, at: Date.now() } });
}

// A sellers list that could not be read: its parse_failed diagnostic (the page's shape, no seller data) goes to the
// most recently used Pricing tab, which logs it in the backend (#2411). Quiet when no Pricing tab takes it.
async function sendDiagnosticToPricing(diagnostic) {
  const tabs = await chrome.tabs.query({ url: PRICING_TABS });
  tabs.sort((a, b) => (b.lastAccessed || 0) - (a.lastAccessed || 0));
  for (const tab of tabs) {
    try {
      await chrome.tabs.sendMessage(tab.id, { type: 'ml-catalog-parse-failed', diagnostic }, { frameId: 0 });
      return;
    } catch {
      // Opened before the extension was (re)loaded: no content script there.
    }
  }
}

async function saveInPricing(catalogId, competitors) {
  const tabs = await chrome.tabs.query({ url: PRICING_TABS });
  // The most recently used Pricing tab first; one tab stores it, so the list is never saved twice.
  tabs.sort((a, b) => (b.lastAccessed || 0) - (a.lastAccessed || 0));
  for (const tab of tabs) {
    let reply;
    try {
      reply = await chrome.tabs.sendMessage(tab.id, { type: 'ml-catalog-capture', catalogId, competitors }, { frameId: 0 });
    } catch {
      continue; // Opened before the extension was (re)loaded: no content script there.
    }
    if (reply?.ok) {
      const count = Array.isArray(reply.mlas) ? reply.mlas.length : 0;
      // Without ML base data to check it against, Pricing keeps the list for display only.
      const displayOnly = reply.c2Eligible
        ? ''
        : ' Stored for display only: ML base data could not check it, so it does not decide promotions.';
      notify(
        count > 0
          ? `Sellers list stored in Pricing for ${count} catalog listing${count === 1 ? '' : 's'} of ours (${catalogId}).${displayOnly}`
          : `Pricing has no active catalog listing of ours in ${catalogId}; nothing was stored.`,
        'ok',
      );
    } else {
      notify(`The sellers list was not stored: ${reply?.error || 'Pricing did not answer.'}`);
    }
    return;
  }
  notify(NO_PRICING_NOTICE);
}
