import { useState } from 'react';
import api from '../../services/api';
import { ModalAlert } from '../ModalTesla';
import { motivo } from '../whatsappBandeja/formato';
import styles from './ClienteAltaModal.module.css';

const ERROR_REVISAR = 'No se pudo consultar GBP. Probá de nuevo.';
const ERROR_RESOLVER = 'No se pudo resolver el alta. Probá de nuevo.';

/** What GBP answered for the document: the customers to link, or whether it can be released. */
function Revision({ revision, ocupado, onVincular, onLiberar }) {
  if (revision.coincidencias.length) {
    return (
      <div>
        <p className={styles.nota}>GBP tiene estos clientes con el documento. Vinculá el que corresponde al alta:</p>
        <ul className={styles.existentes}>
          {revision.coincidencias.map((c) => (
            <li key={c.cust_id} className={styles.existente}>
              <span>
                <strong>N° {c.cust_id}</strong> · {c.nombre || 'Sin nombre'}
                {c.en_pricing && ' · ya está en Pricing'}
              </span>
              <button
                type="button"
                className="btn-tesla outline-subtle-primary sm"
                onClick={() => onVincular(c.cust_id)}
                disabled={ocupado}
              >
                Vincular N° {c.cust_id}
              </button>
            </li>
          ))}
        </ul>
      </div>
    );
  }
  if (revision.cust_id_gbp) {
    return (
      <p className={styles.nota}>
        GBP creó este cliente con el N° {revision.cust_id_gbp}, pero ahora no lo muestra. El documento no se puede
        liberar: probá de nuevo en unos minutos.
      </p>
    );
  }
  if (!revision.puede_liberar) {
    return (
      <p className={styles.nota}>
        GBP todavía no muestra ningún cliente con el documento, pero puede estar creándolo. Se puede liberar en{' '}
        {revision.minutos_para_liberar} min.
      </p>
    );
  }
  return (
    <div className={styles.existente}>
      <span>GBP respondió que no tiene ningún cliente con el documento: el alta no se creó.</span>
      <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={onLiberar} disabled={ocupado}>
        Liberar documento
      </button>
    </div>
  );
}

/**
 * An earlier create of `documento` whose GBP outcome is unknown. It normally settles alone; from here a person checks
 * GBP live (`POST /clientes/alta/pendiente/revisar`) and links the customer GBP has or releases the document
 * (`.../resolver`, which reads GBP again). It never creates in GBP.
 *
 * - `onVinculado(cliente)`: the customer is in Pricing (`{cust_id, nombre, documento, odoo_estado}`).
 * - `onLiberado()`: the document is free again.
 * - `onOcupado(ocupado)`: a request is running: the document must not change meanwhile.
 */
export default function AltaPendiente({ documento, mensaje, onVinculado, onLiberado, onOcupado }) {
  const [revision, setRevision] = useState(null);
  const [ocupado, setOcupado] = useState(false);
  const [error, setError] = useState(null);

  const ejecutar = async (accion, porDefecto) => {
    setOcupado(true);
    onOcupado?.(true);
    setError(null);
    try {
      await accion();
    } catch (e) {
      // What was shown may no longer be true: it is checked again before deciding.
      setRevision(null);
      setError(motivo(e, porDefecto));
    } finally {
      setOcupado(false);
      onOcupado?.(false);
    }
  };

  const revisar = () =>
    ejecutar(async () => {
      const { data } = await api.post('/clientes/alta/pendiente/revisar', { documento });
      setRevision(data);
    }, ERROR_REVISAR);

  const resolver = (cuerpo) =>
    ejecutar(async () => {
      const { data } = await api.post('/clientes/alta/pendiente/resolver', { documento, ...cuerpo });
      if (data.resultado === 'vinculado') onVinculado(data.cliente);
      else await onLiberado();
    }, ERROR_RESOLVER);

  return (
    <div className={styles.form}>
      <div role="alert">
        <ModalAlert type="warning">
          {mensaje || 'Hay un alta anterior de este documento sin confirmar en GBP. Suele completarse sola en unos minutos.'}
        </ModalAlert>
      </div>
      <p className={styles.nota}>Si sigue pendiente, revisala: se consulta GBP y no se crea ningún cliente.</p>
      <div>
        <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={revisar} disabled={ocupado}>
          {ocupado ? 'Consultando GBP...' : 'Revisar en GBP'}
        </button>
      </div>
      {revision && (
        <Revision
          revision={revision}
          ocupado={ocupado}
          onVincular={(custId) => resolver({ accion: 'vincular', cust_id: custId })}
          onLiberar={() => resolver({ accion: 'liberar' })}
        />
      )}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
