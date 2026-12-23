/**
 * Strips console.* calls and debugger statements from the production build.
 *
 * The build used terser only for this (2026-01). esbuild does the same with
 * `drop`, and Vite applies the `esbuild` options to its esbuild minify pass
 * over every output chunk, dependencies included. As a plugin so it only
 * applies to `vite build`: the dev server keeps its console output.
 */
export function dropConsoleInBuild() {
  return {
    name: 'drop-console-in-build',
    config(_config, { command }) {
      if (command !== 'build') return undefined;
      return { esbuild: { drop: ['console', 'debugger'] } };
    },
  };
}
