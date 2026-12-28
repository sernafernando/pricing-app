import { apiErrorMessage } from '../../utils/apiErrorMessage';

// The server draws each image when it is asked for: a few at a time, whatever the number of variants.
const A_LA_VEZ = 3;
const cola = [];
let activos = 0;

function seguir() {
  while (activos < A_LA_VEZ && cola.length) {
    const { pedir, signal, resolve, reject } = cola.shift();
    if (signal.aborted) {
      reject(signal.reason);
      continue;
    }
    activos += 1;
    Promise.resolve()
      .then(pedir)
      .then(resolve, reject)
      .finally(() => {
        activos -= 1;
        seguir();
      });
  }
}

/** Runs `pedir` when there is room; one aborted while it waits is never asked. */
export const enTurno = (pedir, signal) =>
  new Promise((resolve, reject) => {
    cola.push({ pedir, signal, resolve, reject });
    seguir();
  });

/** The message of a failed call that asked for a blob: its error body arrives as a Blob too. */
export async function errorDeBlob(err, porDefecto) {
  const data = err?.response?.data;
  if (typeof data?.text !== 'function') return apiErrorMessage(err, porDefecto);
  try {
    return apiErrorMessage({ response: { data: JSON.parse(await data.text()) } }, porDefecto);
  } catch {
    return porDefecto; // not JSON (a proxy page)
  }
}
