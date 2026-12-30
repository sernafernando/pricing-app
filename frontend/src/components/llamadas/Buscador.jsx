import { useEffect, useState } from 'react';
import { Link2 } from 'lucide-react';
import ModalTesla from '../ModalTesla';
import { errorApi } from '../mail/errorApi';
import SinClaveOdoo from '../clientes/SinClaveOdoo';
import { sinClaveDe } from '../clientes/claveOdoo';
import styles from './Llamadas.module.css';

/**
 * A button that opens a search and links the row to what is picked. `buscar(q)` answers `[{id, nombre, detalle}]`
 * and `vincular(opcion)` does the write; its error shows here and leaves the search open.
 */
export default function Buscador({ texto, titulo, nota, etiqueta, buscar, vincular, onVinculado }) {
  const [abierto, setAbierto] = useState(false);
  const [q, setQ] = useState('');
  const [opciones, setOpciones] = useState(null);
  const [error, setError] = useState(null);
  const [clave, setClave] = useState(null); // refused: no Odoo key of their own
  const [guardando, setGuardando] = useState(false);

  useEffect(() => {
    if (!abierto || q.trim().length < 2) {
      setOpciones(null);
      return undefined;
    }
    let vigente = true; // a slow answer for an older search must not overwrite a newer one
    const espera = setTimeout(() => {
      buscar(q.trim())
        .then((lista) => vigente && setOpciones(lista))
        .catch((err) => vigente && setError(errorApi(err, 'No se pudo buscar')));
    }, 250);
    return () => {
      vigente = false;
      clearTimeout(espera);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `buscar` is a constant function of its caller
  }, [abierto, q]);

  const cerrar = () => {
    setAbierto(false);
    setQ('');
    setError(null);
    setClave(null);
  };
  const elegir = async (opcion) => {
    setGuardando(true);
    setError(null);
    setClave(null);
    try {
      await vincular(opcion);
      cerrar();
      onVinculado();
    } catch (err) {
      const falta = sinClaveDe(err);
      if (falta) setClave(falta);
      else setError(errorApi(err, 'No se pudo vincular'));
    } finally {
      setGuardando(false);
    }
  };

  return (
    <>
      <button type="button" className={styles.vincular} onClick={() => setAbierto(true)}>
        <Link2 size={12} aria-hidden="true" /> {texto}
      </button>
      <ModalTesla isOpen={abierto} onClose={cerrar} title={titulo} size="sm">
        <p className={styles.nota}>{nota}</p>
        <input
          className={styles.input}
          aria-label={etiqueta}
          placeholder={etiqueta}
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setError(null);
          }}
        />
        {clave && <SinClaveOdoo clave={clave} />}
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
        {opciones?.length === 0 && <p className={styles.nota}>Sin resultados.</p>}
        {opciones?.length > 0 && (
          <ul className={styles.opciones}>
            {opciones.map((o) => (
              <li key={o.id}>
                <button type="button" className={styles.opcion} disabled={guardando} onClick={() => elegir(o)}>
                  <span>{o.nombre}</span>
                  <span className={styles.nota}>{o.detalle}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </ModalTesla>
    </>
  );
}
