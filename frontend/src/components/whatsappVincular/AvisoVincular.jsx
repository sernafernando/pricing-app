import { useState } from 'react';
import { AlertTriangle, QrCode, X } from 'lucide-react';
import { useAuthStore } from '../../store/authStore';
import VincularCelular from './VincularCelular';
import { useAvisosCerrados } from './useAvisosCerrados';
import { useLineasVinculables } from './useLineasVinculables';
import styles from './VincularCelular.module.css';

/** What the notice says of a line, in two parts: the first in bold. */
function texto(l) {
  if (l.estado === 'otro_numero')
    return [
      `El celular conectado a ${l.linea} tiene otro número.`,
      `No se guarda ninguno de sus chats.${l.puede ? '' : ' Desvinculalo en ese celular, en Dispositivos vinculados, y vinculá el de esta línea.'}`,
    ];
  if (l.estado === 'falta_numero') return [`Falta escribir el número de ${l.linea}.`, 'Hay un celular conectado, pero no entran ni salen mensajes hasta que lo escribas.'];
  if (!l.propia) return [`Se desvinculó el celular de ${l.linea}.`, 'No entran ni salen mensajes. Si lo tenés a mano, vinculalo vos.'];
  return ['Tu celular se desvinculó de Pricing.', `No entran ni salen mensajes de ${l.linea}.`];
}

/**
 * The notice over the WhatsApp inbox: every line this user may link whose phone got unlinked, one row each with its
 * own "Vincular celular" and its own X (`useAvisosCerrados`). Nothing while every phone is connected or WhatsApp's
 * state is not known.
 */
export default function AvisoVincular() {
  const { lineas, releer } = useLineasVinculables();
  const usuarioId = useAuthStore((state) => state.user?.id);
  const [vinculando, setVinculando] = useState(null);
  const { cerrado, cerrar } = useAvisosCerrados(usuarioId, lineas);
  const caidas = lineas.filter((l) => l.aviso && ['desvinculada', 'otro_numero', 'falta_numero'].includes(l.estado) && !cerrado(l));
  return (
    <>
      {caidas.length > 0 && (
        <ul role="alert" className={styles.avisos}>
          {caidas.map((l) => {
            const [titulo, detalle] = texto(l);
            return (
              <li key={l.phone_id} className={styles.aviso}>
                <AlertTriangle size={18} className={styles.alerta} aria-hidden="true" />
                <span className={styles.avisoTexto}>
                  <b>{titulo}</b> {detalle}
                </span>
                {l.puede && (
                  <button type="button" className="btn-tesla outline-subtle-primary sm" aria-label={`Vincular celular: ${l.linea}`} onClick={() => setVinculando(l)}>
                    <QrCode size={14} aria-hidden="true" /> Vincular celular
                  </button>
                )}
                <button type="button" className="btn-tesla ghost sm icon-only" aria-label={`Cerrar el aviso de ${l.linea}`} title="Cerrar" onClick={() => cerrar(l)}>
                  <X size={16} aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {vinculando && <VincularCelular key={vinculando.phone_id} linea={vinculando} onCerrar={() => setVinculando(null)} onCambio={releer} />}
    </>
  );
}
