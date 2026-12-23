/**
 * Two installable apps on one address (owner 23/12): Fichaje under /fichaje, Pricing everywhere else. The browser
 * offers whichever the page's tags name, so the tags must be right on the first load and after a route change.
 */
import { describe, it, expect, beforeEach } from 'vitest';
import indexHtml from '../index.html?raw';
import viteConfigSource from '../vite.config.js?raw';
import fichajeRaw from '../public/manifest.webmanifest?raw';
import pricingRaw from '../public/pricing.webmanifest?raw';
import { PWA_APPS, PWA_LOGIN_FICHAJE, marcarApp } from './pwaApps.js';
import { pwaAppsPlugin } from './pwaAppsPlugin.js';

const fichaje = JSON.parse(fichajeRaw);
const pricing = JSON.parse(pricingRaw);
const HOST = 'https://example.test';

const etiquetas = (doc) => ({
  manifest: doc.querySelector('link[rel="manifest"]').getAttribute('href'),
  icono: doc.querySelector('link[rel="apple-touch-icon"]').getAttribute('href'),
  nombre: doc.querySelector('meta[name="apple-mobile-web-app-title"]').getAttribute('content'),
  titulo: doc.title,
});

let doc;
beforeEach(() => {
  doc = new DOMParser().parseFromString(indexHtml, 'text/html');
});

describe('manifests', () => {
  it('keeps the identity browsers computed for Fichaje before it had an id (its start_url)', () => {
    expect(new URL(fichaje.id, HOST).href).toBe(`${HOST}/fichaje`);
    expect(fichaje).toMatchObject({ name: 'Gauss Online - Fichaje', short_name: 'Fichaje', start_url: '/fichaje' });
    expect(fichaje.icons.map((i) => i.src)).toEqual(['/favicon.png', '/favicon.png']);
  });

  it('gives Pricing its own identity, name, icons and the home page as start', () => {
    expect(pricing).toMatchObject({ name: 'Pricing', short_name: 'Pricing', start_url: '/', scope: '/' });
    expect(new URL(pricing.id, HOST).href).not.toBe(new URL(fichaje.id, HOST).href);
    expect(pricing.icons.some((i) => i.src === '/favicon.png')).toBe(false);
  });

  it('keeps the Fichaje login inside its scope, so its window never leaves the app', () => {
    expect(fichaje.scope).toBe('/fichaje');
    expect(PWA_LOGIN_FICHAJE.startsWith(fichaje.scope)).toBe(true);
  });

  it('are the only manifests: the plugin adds none of its own, and both are precached', () => {
    expect(viteConfigSource).toMatch(/manifest: false/);
    expect(viteConfigSource).toMatch(/globPatterns: \['\*\*\/\*\.\{[^}]*webmanifest[^}]*\}'\]/);
  });
});

describe('page tags', () => {
  it('index.html links no manifest itself: Chrome may read a first one before the script corrects it', () => {
    expect(doc.querySelector('link[rel="manifest"]')).toBeNull();
  });

  it('any page of Pricing names Pricing', () => {
    marcarApp(doc, '/', PWA_APPS);
    expect(etiquetas(doc)).toEqual({
      manifest: '/pricing.webmanifest',
      icono: '/pricing-apple-180.png',
      nombre: 'Pricing',
      titulo: 'Gauss Online | Pricing App',
    });
  });

  it.each(['/fichaje', '/fichaje/', '/fichaje/login', '/Fichaje'])('%s names Fichaje', (path) => {
    marcarApp(doc, path, PWA_APPS);
    expect(etiquetas(doc)).toEqual({
      manifest: '/manifest.webmanifest',
      icono: '/pwa-192x192.png',
      nombre: 'Fichaje',
      titulo: 'Fichaje | Gauss Online',
    });
  });

  it.each(['/', '/login', '/productos', '/fichajes'])('%s names Pricing, also when coming from Fichaje', (path) => {
    marcarApp(doc, '/fichaje', PWA_APPS);
    marcarApp(doc, path, PWA_APPS);
    expect(etiquetas(doc).manifest).toBe('/pricing.webmanifest');
    expect(etiquetas(doc).nombre).toBe('Pricing');
  });

  it('leaves a title a page set for itself while the app does not change', () => {
    marcarApp(doc, '/productos', PWA_APPS);
    doc.title = 'Auditoría de stock';
    marcarApp(doc, '/auditoria-stock', PWA_APPS);
    expect(doc.title).toBe('Auditoría de stock');
  });
});

describe('first load script', () => {
  const plugin = (command) => {
    const p = pwaAppsPlugin();
    p.configResolved({ command });
    return p;
  };
  const correr = (codigo, pathname) => new Function('document', 'location', codigo)(doc, { pathname });

  it('is a hashed file linked before any stylesheet, and marks Fichaje on its own', () => {
    const p = plugin('build');
    const emitidos = [];
    p.generateBundle.call({ emitFile: (f) => emitidos.push(f) });
    const html = p.transformIndexHtml.handler(indexHtml);
    const src = html.match(/<script src="\/(assets\/pwaApps-[0-9a-f]{8}\.js)"><\/script>/)[1];
    expect(emitidos).toEqual([{ type: 'asset', fileName: src, source: expect.any(String) }]);
    expect(html.indexOf(src)).toBeLessThan(html.indexOf('rel="stylesheet"'));
    expect(html.indexOf(src)).toBeGreaterThan(html.indexOf('</title>'));

    correr(emitidos[0].source, '/fichaje');
    expect(etiquetas(doc).manifest).toBe('/manifest.webmanifest');
    expect(doc.querySelectorAll('link[rel="manifest"]')).toHaveLength(1);
  });

  it('runs inline on the dev server, where no asset is emitted', () => {
    const html = plugin('serve').transformIndexHtml.handler(indexHtml);
    correr(html.match(/<script>([\s\S]*?)<\/script>/)[1], '/fichaje/login');
    expect(etiquetas(doc).nombre).toBe('Fichaje');
  });

  it('leaves alone the other pages the dev server transforms, such as the visual tests\' own page', () => {
    expect(plugin('serve').transformIndexHtml.handler('<html></html>')).toBe('<html></html>');
  });

  it('fails the build when index.html loses the marker', () => {
    expect(() => plugin('build').transformIndexHtml.handler('<html></html>')).toThrow(/pwa-apps/);
  });
});
