import { useCallback, useEffect, useState } from 'react';
import api from '../../services/api';
import { downloadCsv } from '../../utils/ventasMlExport';

export const VERSION_URL = '/extension/ml-sidepanel/version';
export const DESCARGAR_URL = '/extension/ml-sidepanel/descargar';
// Versions before 0.8.4 mark the page (`data-ml-panel="1"`) but do not say which version they are.
export const VERSION_ANTERIOR = 'anterior';

/** 1 / -1 / 0 like the extension's own compare ("0.8" = "0.8.0"); null when either is unreadable. */
export function compararVersiones(a, b) {
  const parse = (v) => (typeof v === 'string' && /^\d+(\.\d+)*$/.test(v) ? v.split('.').map(Number) : null);
  const pa = parse(a);
  const pb = parse(b);
  if (!pa || !pb) return null;
  for (let i = 0; i < Math.max(pa.length, pb.length); i += 1) {
    const diff = (pa[i] || 0) - (pb[i] || 0);
    if (diff !== 0) return diff > 0 ? 1 : -1;
  }
  return 0;
}

/** The version the extension's content script wrote on this page, `VERSION_ANTERIOR` for an old one, or null. */
function versionInstalada() {
  const { mlPanel, mlPanelVersion } = document.documentElement.dataset;
  if (mlPanelVersion) return mlPanelVersion;
  return mlPanel === '1' ? VERSION_ANTERIOR : null;
}

/**
 * The extension's state on this page: the installed version (what its content script reports), the latest one this
 * Pricing serves, and `estado`: 'al_dia', 'desactualizada' or 'no_instalada' ('desconocido' while the latest is not
 * known). `descargar()` saves the latest zip; it throws an Error with a message to show.
 */
export function useExtensionMlSidePanel() {
  const [instalada, setInstalada] = useState(versionInstalada);
  const [ultima, setUltima] = useState(null);
  const [errorVersion, setErrorVersion] = useState(false);

  useEffect(() => {
    let vigente = true;
    Promise.resolve()
      .then(() => api.get(VERSION_URL))
      .then(({ data }) => {
        if (vigente) setUltima(data?.version ?? null);
      })
      .catch(() => {
        if (vigente) setErrorVersion(true);
      });
    return () => {
      vigente = false;
    };
  }, []);

  // The content script runs after the page loads: follow its attributes.
  useEffect(() => {
    const observer = new MutationObserver(() => setInstalada(versionInstalada()));
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-ml-panel', 'data-ml-panel-version'],
    });
    return () => observer.disconnect();
  }, []);

  let estado = 'desconocido';
  if (!instalada) estado = 'no_instalada';
  else if (instalada === VERSION_ANTERIOR) estado = 'desactualizada';
  else if (ultima) {
    // An unreadable version (null compare) is neither: `null >= 0` would call it up to date.
    const comparacion = compararVersiones(instalada, ultima);
    if (comparacion !== null) estado = comparacion >= 0 ? 'al_dia' : 'desactualizada';
  }

  const descargar = useCallback(
    () =>
      downloadCsv(DESCARGAR_URL, undefined, {
        filename: ultima ? `ml-sidepanel-${ultima}.zip` : undefined,
        genericError: 'No se pudo descargar la extensión. Probá de nuevo en un rato.',
      }),
    [ultima],
  );

  return { instalada, ultima, errorVersion, estado, descargar };
}
