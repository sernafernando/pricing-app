import { useEffect, useState } from 'react';
import SearchInput from '../SearchInput';
import { mensajeError } from '../ventasFueraPdf/formato';
import styles from './BuscadorOpciones.module.css';

const MINIMO = 2;

/**
 * A search that offers what it finds under the field. The ones that cannot be chosen are shown disabled with their
 * reason, so nobody thinks they do not exist.
 * - `buscar(texto)`: a promise of the options.
 * - `opcion(o)`: `{clave, titulo, detalle, motivo}`; with `motivo` it cannot be chosen.
 */
export default function BuscadorOpciones({ etiqueta, placeholder, buscar, opcion, onElegir, vacio }) {
  const [texto, setTexto] = useState('');
  const [resultado, setResultado] = useState(null);
  const consulta = texto.trim();
  const activa = consulta.length >= MINIMO;

  useEffect(() => {
    if (!activa) return undefined;
    let vigente = true;
    buscar(consulta).then(
      (opciones) => vigente && setResultado({ consulta, opciones }),
      (err) => vigente && setResultado({ consulta, error: mensajeError(err, 'No se pudo buscar. Cambiá el texto para buscar otra vez.') }),
    );
    return () => {
      vigente = false;
    };
  }, [activa, buscar, consulta]);

  const listo = activa && resultado?.consulta === consulta ? resultado : null;

  const elegir = (o) => {
    setTexto('');
    setResultado(null);
    onElegir(o);
  };

  return (
    <div className={styles.buscador}>
      <SearchInput
        value={texto}
        onChange={setTexto}
        debounce={300}
        placeholder={placeholder}
        inputProps={{ 'aria-label': etiqueta }}
      />
      {activa && !listo && (
        <p className={styles.nota} role="status">
          Buscando…
        </p>
      )}
      {listo?.error && (
        <p className={styles.error} role="alert">
          {listo.error}
        </p>
      )}
      {listo?.opciones?.length === 0 && (
        <p className={styles.nota} role="status">
          {vacio}
        </p>
      )}
      {listo?.opciones?.length > 0 && (
        <ul className={styles.lista} aria-label={`Resultados: ${etiqueta}`}>
          {listo.opciones.map((o) => {
            const { clave, titulo, detalle, motivo } = opcion(o);
            return (
              <li key={clave}>
                <button type="button" className={styles.opcion} disabled={Boolean(motivo)} onClick={() => elegir(o)}>
                  <span className={styles.titulo}>{titulo}</span>
                  <span className={styles.detalle}>{detalle}</span>
                  {motivo && <span className={styles.motivo}>{motivo}</span>}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
