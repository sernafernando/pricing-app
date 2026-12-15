/**
 * The production build minifies with esbuild and still strips console.* and
 * debugger, which is the only reason it used terser before (2026-01).
 */
import { describe, it, expect } from 'vitest';
import viteConfigSource from '../vite.config.js?raw';
import { dropConsoleInBuild } from './buildMinify.js';

describe('production minification', () => {
  it('drops console and debugger statements in a build', () => {
    const plugin = dropConsoleInBuild();
    expect(plugin.config({}, { command: 'build', mode: 'production' })).toEqual({
      esbuild: { drop: ['console', 'debugger'] },
    });
  });

  it('keeps console output in the dev server', () => {
    const plugin = dropConsoleInBuild();
    expect(plugin.config({}, { command: 'serve', mode: 'development' })).toBeUndefined();
  });

  it('is wired into the config with esbuild as the minifier, not terser', () => {
    expect(viteConfigSource).toMatch(/dropConsoleInBuild\(\)/);
    expect(viteConfigSource).toMatch(/minify:\s*'esbuild'/);
    expect(viteConfigSource).not.toMatch(/terser/);
  });
});
