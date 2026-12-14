/**
 * The service worker answers top-level navigations with the cached index.html, except the paths in
 * NAVIGATE_FALLBACK_DENYLIST. ChatGPT's MCP OAuth opens /api/oauth/authorize in the user's browser: if the SW
 * served the shell there, the request never reached the server and the page hung on that URL (owner report,
 * 14/12). The consent screen /mcp/autorizar is an SPA route and must keep the shell.
 */
import { describe, it, expect } from 'vitest';
import viteConfigSource from '../vite.config.js?raw';
import { NAVIGATE_FALLBACK_DENYLIST } from './pwaNavigation.js';

const denied = (path) => NAVIGATE_FALLBACK_DENYLIST.some((re) => re.test(path));

describe('service worker navigation fallback denylist', () => {
  it('sends API navigations, OAuth authorize included, to the network', () => {
    expect(denied('/api/oauth/authorize')).toBe(true);
    expect(denied('/api/mcp')).toBe(true);
  });

  it('sends OAuth discovery under /.well-known to the network', () => {
    expect(denied('/.well-known/oauth-protected-resource/api/mcp')).toBe(true);
    expect(denied('/.well-known/oauth-authorization-server/api/oauth')).toBe(true);
  });

  it('keeps the app shell for SPA routes, the MCP consent screen included', () => {
    expect(denied('/mcp/autorizar')).toBe(false);
    expect(denied('/')).toBe(false);
    expect(denied('/productos')).toBe(false);
    expect(denied('/apiary')).toBe(false);
  });

  it('is the denylist the workbox config actually uses', () => {
    expect(viteConfigSource).toMatch(/import \{ NAVIGATE_FALLBACK_DENYLIST \} from '\.\/src\/pwaNavigation\.js'/);
    expect(viteConfigSource).toMatch(/workbox: \{[\s\S]*?navigateFallbackDenylist: NAVIGATE_FALLBACK_DENYLIST,/);
  });
});
