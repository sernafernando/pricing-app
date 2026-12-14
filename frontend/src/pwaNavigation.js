// Navigations the service worker must NOT answer with the cached app shell (workbox `navigateFallbackDenylist`).
// Without it the SW serves index.html for every top-level navigation, so a browser that already used Pricing
// never reaches the server for /api/oauth/authorize (the MCP OAuth step ChatGPT opens) and shows a blank SPA
// page stuck on that URL. `/mcp/autorizar` (the consent screen) is an SPA route and stays served by the shell.
export const NAVIGATE_FALLBACK_DENYLIST = [/^\/api\//, /^\/\.well-known\//];
