/**
 * The ML Side Panel extension's update check (extensions/ml-sidepanel/update-check.js, handoffs/extension-descarga-tarea.md
 * S5): on a Pricing page the extension asks `/api/extension/ml-sidepanel/version` and, when the server's version is
 * newer than its own, its panel says "Hay una versión nueva (x.y.z): descargala" with a link to the install guide.
 * Offline, logged out or any error: quiet, no banner.
 *
 * The extension's script is a plain content script (no module): it is evaluated here as Chrome would, in its own scope.
 */
import { describe, it, expect, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { cwd } from 'node:process';
import vm from 'node:vm';

const SCRIPT = resolve(cwd(), '../extensions/ml-sidepanel/update-check.js');
const ORIGIN = 'https://pricing.gaussonline.com.ar';

function load() {
  const context = vm.createContext({ URL, console: { warn() {} } });
  vm.runInContext(readFileSync(SCRIPT, 'utf8'), context);
  return context;
}

const memoryStore = () => {
  const data = {};
  return {
    data,
    set: vi.fn(async (values) => Object.assign(data, values)),
    remove: vi.fn(async (key) => {
      delete data[key];
    }),
  };
};

const respond = (status, body) => vi.fn(async () => ({ ok: status >= 200 && status < 300, status, json: async () => body }));

describe('compareVersions', () => {
  it.each([
    ['0.8.4', '0.8.3', 1],
    ['0.8.3', '0.8.4', -1],
    ['0.8.3', '0.8.3', 0],
    ['0.10.0', '0.9.9', 1],
    ['1.0', '0.99.99', 1],
    ['0.8', '0.8.0', 0],
    ['0.8.10', '0.8.9', 1],
  ])('%s vs %s is %i', (a, b, expected) => {
    expect(load().mlPanelCompareVersions(a, b)).toBe(expected);
  });

  it.each([['abc', '0.8.3'], ['0.8.3', ''], [null, '0.8.3'], ['0.8.x', '0.8.3']])(
    'an unreadable version (%s vs %s) is not comparable: null',
    (a, b) => {
      expect(load().mlPanelCompareVersions(a, b)).toBeNull();
    },
  );
});

describe('checkForUpdate', () => {
  it("asks the page's own server with the user's token and stores a newer version with the guide's URL", async () => {
    const ext = load();
    const store = memoryStore();
    const fetchImpl = respond(200, { version: '0.8.5' });

    const result = await ext.mlPanelCheckUpdate({ installed: '0.8.4', origin: ORIGIN, token: 'tok', fetchImpl, store });

    expect(fetchImpl).toHaveBeenCalledWith(`${ORIGIN}/api/extension/ml-sidepanel/version`, {
      headers: { Authorization: 'Bearer tok' },
      cache: 'no-store',
    });
    const update = { version: '0.8.5', guideUrl: `${ORIGIN}/ml-publicaciones?extension=guia` };
    expect(result).toEqual(update);
    expect(store.data).toEqual({ update });
  });

  it('the same or an older server version clears a stale notice', async () => {
    for (const server of ['0.8.4', '0.8.3']) {
      const store = memoryStore();
      store.data.update = { version: '0.8.4', guideUrl: 'x' };

      const result = await load().mlPanelCheckUpdate({
        installed: '0.8.4',
        origin: ORIGIN,
        token: 'tok',
        fetchImpl: respond(200, { version: server }),
        store,
      });

      expect(result).toBeNull();
      expect(store.data).toEqual({});
    }
  });

  it('fails quietly: offline, logged out, a server error or a bad answer leave the stored notice untouched', async () => {
    const cases = [
      vi.fn(async () => {
        throw new TypeError('Failed to fetch');
      }),
      respond(401, { detail: 'no' }),
      respond(500, {}),
      respond(200, { version: 'garbage' }),
      respond(200, null),
    ];
    for (const fetchImpl of cases) {
      const store = memoryStore();
      store.data.update = { version: '0.8.9', guideUrl: 'kept' };

      await expect(
        load().mlPanelCheckUpdate({ installed: '0.8.4', origin: ORIGIN, token: 'tok', fetchImpl, store }),
      ).resolves.toBeNull();
      expect(store.data).toEqual({ update: { version: '0.8.9', guideUrl: 'kept' } });
    }
  });

  it('without a token (logged out) it does not ask', async () => {
    const fetchImpl = respond(200, { version: '9.9.9' });

    const result = await load().mlPanelCheckUpdate({
      installed: '0.8.4',
      origin: ORIGIN,
      token: null,
      fetchImpl,
      store: memoryStore(),
    });

    expect(result).toBeNull();
    expect(fetchImpl).not.toHaveBeenCalled();
  });
});

describe('updateNotice (what the panel shows)', () => {
  it('a stored version newer than the installed one is announced with its link', () => {
    expect(load().mlPanelUpdateNotice({ version: '0.8.5', guideUrl: 'https://x/guia' }, '0.8.4')).toEqual({
      text: 'Hay una versión nueva (0.8.5): ',
      linkText: 'descargala',
      href: 'https://x/guia',
    });
  });

  it('nothing once the installed version caught up, or with nothing stored', () => {
    const ext = load();
    expect(ext.mlPanelUpdateNotice({ version: '0.8.5', guideUrl: 'x' }, '0.8.5')).toBeNull();
    expect(ext.mlPanelUpdateNotice(undefined, '0.8.4')).toBeNull();
  });
});
