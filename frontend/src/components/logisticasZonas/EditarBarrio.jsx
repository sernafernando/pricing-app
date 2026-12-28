import { useState } from 'react';
import api from '../../services/api';
import ModalTesla from '../ModalTesla';
import { plural } from './zonas';
import styles from './EditarBarrio.module.css';

/**
 * The barrio's name by hand, for one postal code or for every one of a barrio. Mounted only while open.
 * `objetivo`: `{ titulo, nombre, cps, aMano, entero }` (`entero`: `{ cordon, barrio }` when it is the whole barrio); `barrios`: the names already used in that cordón.
 */
export default function EditarBarrio({ objetivo, barrios, onClose, onGuardado }) {
  const [nombre, setNombre] = useState(objetivo.nombre);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState(null);

  const guardar = async (barrio) => {
    setGuardando(true);
    setError(null);
    try {
      await api.put('/codigos-postales/barrio', {
        codigos_postales: objetivo.cps,
        barrio,
        ...(objetivo.entero ? { barrio_entero: objetivo.entero } : {}),
      });
      onGuardado();
    } catch (err) {
      setError(err.response?.data?.detail || 'No se pudo guardar el barrio');
      setGuardando(false);
    }
  };

  return (
    <ModalTesla
      isOpen
      onClose={onClose}
      size="sm"
      title={objetivo.titulo}
      subtitle={plural(objetivo.cps.length, 'código postal', 'códigos postales')}
      footer={
        <>
          {objetivo.aMano && (
            <button type="button" className="btn-tesla ghost sm" disabled={guardando} onClick={() => guardar(null)}>
              Volver al nombre de Mercado Libre
            </button>
          )}
          <button type="button" className="btn-tesla secondary sm" disabled={guardando} onClick={onClose}>
            Cancelar
          </button>
          <button type="submit" form="editar-barrio" className="btn-tesla outline-subtle-primary sm" disabled={guardando || !nombre.trim()}>
            {guardando ? 'Guardando...' : 'Guardar'}
          </button>
        </>
      }
    >
      <form
        id="editar-barrio"
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          guardar(nombre);
        }}
      >
        <label className={styles.campo}>
          Barrio
          <input
            className={styles.input}
            value={nombre}
            maxLength={100}
            list="barrios-del-cordon"
            onChange={(e) => setNombre(e.target.value)}
          />
        </label>
        <datalist id="barrios-del-cordon">
          {barrios.map((barrio) => (
            <option key={barrio} value={barrio} />
          ))}
        </datalist>
        <p className={styles.ayuda}>
          Con el nombre de otro barrio del mismo cordón, quedan juntos. No cambia el cordón ni qué logística los hace.
        </p>
        {objetivo.entero && <p className={styles.ayuda}>También cambia en los códigos postales del barrio que nunca tuvieron un envío.</p>}
        {error && <p role="alert" className={styles.error}>{error}</p>}
      </form>
    </ModalTesla>
  );
}
