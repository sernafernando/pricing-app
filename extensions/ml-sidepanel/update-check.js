// Is there a newer extension on the Pricing server? (pricing-app handoffs/extension-descarga-tarea.md S5)
//
// Chrome does not update an extension loaded outside the Web Store, so on a Pricing page the content script asks the
// page's own server for the version it serves (GET /api/extension/ml-sidepanel/version, with the user's session) and
// stores a newer one in chrome.storage.local; the side panel then says "Hay una versión nueva (x.y.z): descargala",
// linking to Pricing's install guide. Offline, logged out or any error: quiet, nothing changes.
//
// Plain functions (no module): content.js and panel.js load this file first. Pricing's tests evaluate it too.

const ML_PANEL_VERSION_PATH = '/api/extension/ml-sidepanel/version';
const ML_PANEL_GUIDE_PATH = '/ml-publicaciones?extension=guia';

// "0.8.10" -> [0, 8, 10]; anything else (empty, letters, a missing part) -> null.
function mlPanelParseVersion(version) {
  if (typeof version !== 'string' || !/^\d+(\.\d+)*$/.test(version)) return null;
  return version.split('.').map(Number);
}

// 1 when a is newer than b, -1 when older, 0 when equal ("0.8" = "0.8.0"); null when either is unreadable.
function mlPanelCompareVersions(a, b) {
  const pa = mlPanelParseVersion(a);
  const pb = mlPanelParseVersion(b);
  if (!pa || !pb) return null;
  for (let i = 0; i < Math.max(pa.length, pb.length); i += 1) {
    const diff = (pa[i] || 0) - (pb[i] || 0);
    if (diff !== 0) return diff > 0 ? 1 : -1;
  }
  return 0;
}

// Asks the server and stores `{ update: { version, guideUrl } }` when its version is newer than `installed` (removes a
// stale one when it is not). Resolves the stored update or null; never rejects. `store` wraps chrome.storage.local.
async function mlPanelCheckUpdate({ installed, origin, token, fetchImpl, store }) {
  if (!token) return null;
  let latest;
  try {
    const resp = await fetchImpl(`${origin}${ML_PANEL_VERSION_PATH}`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
    });
    if (!resp.ok) return null;
    latest = (await resp.json())?.version;
  } catch (err) {
    return null;
  }
  const cmp = mlPanelCompareVersions(latest, installed);
  if (cmp === null) return null;
  try {
    if (cmp > 0) {
      const update = { version: latest, guideUrl: `${origin}${ML_PANEL_GUIDE_PATH}` };
      await store.set({ update });
      return update;
    }
    await store.remove('update');
  } catch (err) {
    console.warn('ML panel update check could not store its result:', err?.message);
  }
  return null;
}

// What the panel shows for a stored update: the text, the link's text and its URL; null when nothing is newer.
function mlPanelUpdateNotice(update, installed) {
  if (!update?.guideUrl || mlPanelCompareVersions(update.version, installed) !== 1) return null;
  return { text: `Hay una versión nueva (${update.version}): `, linkText: 'descargala', href: update.guideUrl };
}
