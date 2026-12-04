const frame = document.getElementById('ml');
const notice = document.getElementById('notice');
// frame.src keeps the URL we set, not where the frame navigated to since, so `force`
// reloads it anyway (the catalog shortcut must land on /s even if ML moved the frame away).
const show = (url, force = false) => {
  if (!url) return;
  notice.hidden = true;
  if (force || frame.src !== url) frame.src = url;
};
const showNotice = (value) => {
  if (!value?.text) return;
  document.getElementById('notice-text').textContent = value.text;
  notice.classList.toggle('ok', value.kind === 'ok');
  notice.hidden = false;
  // Shown once: a later panel open must not repeat an old message.
  chrome.storage.session.remove('notice');
};
document.getElementById('notice-close').addEventListener('click', () => { notice.hidden = true; });

chrome.storage.session.get(['url', 'notice']).then(({ url, notice: pending }) => {
  show(url || 'https://www.mercadolibre.com.ar/');
  showNotice(pending);
});
chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== 'session') return;
  if (changes.navAt) {
    chrome.storage.session.get('url').then(({ url }) => show(url, true));
  } else if (changes.url) {
    show(changes.url.newValue);
  }
  if (changes.notice) showNotice(changes.notice.newValue);
});

// "Hay una versión nueva (x.y.z): descargala" (update-check.js): the link opens Pricing's install guide. Hidden once
// the installed version caught up, or until the next panel open when dismissed.
const updateBox = document.getElementById('update');
const showUpdate = (update) => {
  const notice = mlPanelUpdateNotice(update, chrome.runtime.getManifest().version);
  updateBox.hidden = !notice;
  if (!notice) return;
  document.getElementById('update-text').textContent = notice.text;
  const link = document.getElementById('update-link');
  link.textContent = notice.linkText;
  link.href = notice.href;
};
document.getElementById('update-close').addEventListener('click', () => { updateBox.hidden = true; });
chrome.storage.local.get('update').then(({ update }) => showUpdate(update));
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'local' && changes.update) showUpdate(changes.update.newValue);
});

// Alt+M pressed while focus is inside the ML page (see ml-frame.js).
chrome.runtime.onMessage.addListener((msg) => {
  if (msg?.type === 'ml-panel-close') window.close();
});
