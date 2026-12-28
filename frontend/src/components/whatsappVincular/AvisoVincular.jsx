import { useState } from 'react';
import { AlertTriangle, QrCode } from 'lucide-react';
import VincularCelular from './VincularCelular';
import { useLineasVinculables } from './useLineasVinculables';
import styles from './VincularCelular.module.css';

/** What the notice says of a line, in two parts: the first in bold. */
function texto(l) {
  if (l.estado === 'otro_numero')
    return [`El celular conectado a ${l.linea} tiene otro número.`, l.puede ? 'No se guarda ninguno de sus chats.' : 'No se guarda ninguno de sus chats. Avisale a quien configura WhatsApp.'];
  if (l.estado === 'falta_numero') return [`Falta cargar el número de ${l.linea}.`, 'Hasta entonces no entran ni salen mensajes: pedíselo a quien configura WhatsApp.'];
  if (!l.puede) return [`Se desvinculó el celular de ${l.linea}.`, 'Para vincularlo falta cargar su número: pedíselo a quien configura WhatsApp.'];
  if (l.compartida) return [`Se desvinculó el celular de ${l.linea}.`, 'No entran ni salen mensajes. Si lo tenés a mano, vinculalo vos.'];
  return ['Tu celular se desvinculó de Pricing.', `No entran ni salen mensajes de ${l.linea}.`];
}

/**
 * The notice over the WhatsApp inbox: the shared lines, and the user's own, whose phone got unlinked, each with its
 * "Vincular celular". Nothing while every phone is connected or WhatsApp's state is not known.
 */
export default function AvisoVincular() {
  const { lineas, releer } = useLineasVinculables();
  const [vinculando, setVinculando] = useState(null);
  const caidas = lineas.filter((l) => l.aviso && ['desvinculada', 'otro_numero', 'falta_numero'].includes(l.estado));
  return (
    <>
      {caidas.map((l) => {
        const [titulo, detalle] = texto(l);
        return (
          <div key={l.phone_id} role="alert" className={styles.aviso}>
            <AlertTriangle size={18} className={styles.alerta} aria-hidden="true" />
            <span className={styles.avisoTexto}>
              <b>{titulo}</b> {detalle}
            </span>
            {l.puede && (
              <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => setVinculando(l)}>
                <QrCode size={14} aria-hidden="true" /> Vincular celular
              </button>
            )}
          </div>
        );
      })}
      {vinculando && <VincularCelular linea={vinculando} onCerrar={() => setVinculando(null)} onCambio={releer} />}
    </>
  );
}
