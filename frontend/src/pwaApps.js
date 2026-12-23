// Two installable apps on one address (owner 23/12), one build and one service worker. The browser offers the app the
// page's tags name; iPhone reads the same tags when the page is added to the home screen.
//
// Scopes: Fichaje is `/fichaje` and Pricing is `/`. While Fichaje had the whole site as its scope, a browser with
// Fichaje installed took every Pricing page as part of it and would not offer Pricing. Everything Fichaje needs lives
// under /fichaje, its login included, so its window never leaves the app. The other order has no way out on a shared
// address: with Pricing installed first, /fichaje belongs to it (help: ayuda/instalar-las-apps.md).
//
// Fichaje's `id` is the one browsers computed from its start_url before it had one, and its manifest keeps its URL:
// whoever has it installed keeps the same app.
export const PWA_LOGIN_FICHAJE = '/fichaje/login';

export const PWA_APPS = {
  fichaje: {
    manifest: '/manifest.webmanifest',
    icono: '/pwa-192x192.png',
    nombre: 'Fichaje',
    titulo: 'Fichaje | Gauss Online',
  },
  // Same values as the tags in index.html.
  pricing: {
    manifest: '/pricing.webmanifest',
    icono: '/pricing-apple-180.png',
    nombre: 'Pricing',
    titulo: 'Gauss Online | Pricing App',
  },
};

/**
 * Points the page's tags at the app `pathname` belongs to, linking its manifest. Does nothing when they already do, so a title set by a page
 * stays. Self-contained on purpose: pwaAppsPlugin.js serializes it into the script that runs before the first paint.
 */
export function marcarApp(doc, pathname, apps) {
  const app = /^\/fichaje(\/|$)/i.test(pathname) ? apps.fichaje : apps.pricing;
  let manifest = doc.querySelector('link[rel="manifest"]');
  if (manifest?.getAttribute('href') === app.manifest) return;
  if (!manifest) {
    manifest = doc.createElement('link');
    manifest.rel = 'manifest';
  }
  manifest.setAttribute('href', app.manifest);
  doc.head.appendChild(manifest);
  doc.querySelector('link[rel="apple-touch-icon"]')?.setAttribute('href', app.icono);
  doc.querySelector('meta[name="apple-mobile-web-app-title"]')?.setAttribute('content', app.nombre);
  doc.title = app.titulo;
}
