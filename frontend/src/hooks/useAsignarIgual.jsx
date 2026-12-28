import { useCallback, useState } from 'react';
import PreguntaFueraDeZona from '../components/enviosFlex/PreguntaFueraDeZona';

/** The server's question: that logistics does not do the zone of the shipment. Null for any other error. */
function fueraDeZona(err) {
  const data = err?.response?.data;
  const info = data?.error ?? data?.detail;
  return info?.code === 'FUERA_DE_ZONA' ? info : null;
}

/**
 * Giving a shipment to a logistics that does not do its zone is asked, never refused (owner, 28/12).
 *
 * `conPregunta(enviar, { envio, onPregunta })`: `enviar(extra)` sends the request with `extra` in its body. When the
 * server asks, so does the screen; accepted, it is sent again. Resolves to null when the person did not accept, and
 * throws whatever is not that question. Render `pregunta` anywhere: it goes over the windows.
 */
export function useAsignarIgual({ cancelar = 'Elegir otra' } = {}) {
  const [abierta, setAbierta] = useState(null);

  const conPregunta = useCallback(async (enviar, { envio = null, onPregunta } = {}) => {
    try {
      return await enviar({});
    } catch (err) {
      const info = fueraDeZona(err);
      if (!info) throw err;
      onPregunta?.(info);
      const igual = await new Promise((responder) => setAbierta({ ...info, envio, responder }));
      setAbierta(null);
      return igual ? enviar({ asignar_igual: true }) : null;
    }
  }, []);

  const pregunta = abierta && (
    <PreguntaFueraDeZona
      logistica={abierta.logistica}
      zona={abierta.zona}
      envio={abierta.envio}
      cancelar={cancelar}
      onResponder={abierta.responder}
    />
  );
  return { conPregunta, pregunta };
}
