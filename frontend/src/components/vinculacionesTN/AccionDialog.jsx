import { useState } from 'react';
import { Search } from 'lucide-react';
import ModalTesla from '../ModalTesla';
import { vinculacionesTNAPI } from '../../services/vinculacionesTNAPI';
import { itemTexto, mensajeError } from './vinculacionesFormat';
import styles from './VinculacionesTN.module.css';

/**
 * The confirmation of one action of the window: a text, the reason (required unless `motivoRequerido` is false) and,
 * with `conItem`, an item picker (the row's candidates as quick picks plus a catalog search). `ejecutar({ motivo,
 * itemId })` calls the API and returns the success message; a refusal shows the API's Spanish message here and keeps
 * the dialog open. Closes only with Cancelar or the X.
 *
 * @param {object} props
 * @param {{ titulo: string, subtitulo?: string, texto?: string, boton: string, motivoRequerido?: boolean,
 *   conItem?: boolean, candidatos?: object[], peligro?: boolean,
 *   ejecutar: (datos: { motivo: string, itemId: number | null }) => Promise<string> }} props.accion
 * @param {() => void} props.onClose
 * @param {(mensaje: string) => void} props.onHecho
 */
export default function AccionDialog({ accion, onClose, onHecho }) {
  const { titulo, subtitulo, texto, boton, motivoRequerido = true, conItem = false, candidatos = [], peligro } = accion;
  const [motivo, setMotivo] = useState('');
  const [item, setItem] = useState(null);
  const [error, setError] = useState(null);
  const [guardando, setGuardando] = useState(false);

  const confirmar = async () => {
    if (conItem && !item) {
      setError('Elegí un ítem.');
      return;
    }
    if (motivoRequerido && !motivo.trim()) {
      setError('Escribí el motivo.');
      return;
    }
    setError(null);
    setGuardando(true);
    try {
      const mensaje = await accion.ejecutar({ motivo: motivo.trim(), itemId: item?.item_id ?? null });
      onHecho(mensaje);
    } catch (err) {
      setError(mensajeError(err, 'No se pudo guardar. Probá de nuevo.'));
      setGuardando(false);
    }
  };

  return (
    <ModalTesla
      isOpen
      onClose={onClose}
      closeOnOverlay={false}
      title={titulo}
      subtitle={subtitulo}
      size="md"
      footer={
        <div className={styles.modalAcciones}>
          <button type="button" className="btn-tesla outline sm" onClick={onClose} disabled={guardando}>
            Cancelar
          </button>
          <button
            type="button"
            className={`btn-tesla ${peligro ? 'danger' : 'primary'} sm`}
            onClick={confirmar}
            disabled={guardando}
          >
            {guardando ? 'Guardando…' : boton}
          </button>
        </div>
      }
    >
      <div className={styles.modal}>
        {texto && <p className={styles.modalTexto}>{texto}</p>}
        {conItem && <ItemPicker candidatos={candidatos} elegido={item} onElegir={setItem} />}
        <label className={styles.campo}>
          <span className={styles.label}>{motivoRequerido ? 'Motivo' : 'Motivo (opcional)'}</span>
          <textarea
            className={styles.textarea}
            rows={2}
            maxLength={500}
            value={motivo}
            aria-label="Motivo"
            onChange={(e) => setMotivo(e.target.value)}
          />
        </label>
        {error && (
          <p className={styles.errorTexto} role="alert">
            {error}
          </p>
        )}
      </div>
    </ModalTesla>
  );
}

/** The row's candidates as quick picks, and a search of the ERP items by code or description (up to 20). */
function ItemPicker({ candidatos, elegido, onElegir }) {
  const [q, setQ] = useState('');
  const [busqueda, setBusqueda] = useState({ estado: 'inicial', items: [] });

  const buscar = async (event) => {
    event.preventDefault();
    if (!q.trim()) return;
    setBusqueda({ estado: 'cargando', items: [] });
    try {
      const { data } = await vinculacionesTNAPI.buscarItems(q.trim());
      setBusqueda({ estado: 'listo', items: data ?? [] });
    } catch (err) {
      setBusqueda({ estado: 'error', items: [], mensaje: mensajeError(err, 'No se pudo buscar.') });
    }
  };

  const opcion = (item) => (
    <button
      key={item.item_id}
      type="button"
      className={`${styles.opcion} ${elegido?.item_id === item.item_id ? styles.opcionElegida : ''}`}
      aria-pressed={elegido?.item_id === item.item_id}
      onClick={() => onElegir(item)}
    >
      {itemTexto(item)}
    </button>
  );

  return (
    <div className={styles.picker}>
      <span className={styles.label}>Ítem</span>
      {candidatos.length > 0 && (
        <div className={styles.opciones} role="group" aria-label="Sugeridos por EAN y SKU">
          {candidatos.map(opcion)}
        </div>
      )}
      <form className={styles.pickerBuscar} onSubmit={buscar} role="search">
        <input
          type="search"
          className={styles.searchInput}
          aria-label="Buscar ítem"
          placeholder="Código o descripción"
          maxLength={100}
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <button type="submit" className="btn-tesla outline sm">
          <Search size={14} aria-hidden="true" /> Buscar
        </button>
      </form>
      {busqueda.estado === 'cargando' && <p className={styles.nota}>Buscando…</p>}
      {busqueda.estado === 'error' && <p className={styles.errorTexto}>{busqueda.mensaje}</p>}
      {busqueda.estado === 'listo' &&
        (busqueda.items.length ? (
          <div className={styles.opciones} role="group" aria-label="Resultados de la búsqueda">
            {busqueda.items.map(opcion)}
          </div>
        ) : (
          <p className={styles.nota}>No hay ítems con ese código o descripción.</p>
        ))}
      <p className={styles.nota}>{elegido ? `Elegido: ${itemTexto(elegido)}` : 'Todavía no elegiste un ítem.'}</p>
    </div>
  );
}
