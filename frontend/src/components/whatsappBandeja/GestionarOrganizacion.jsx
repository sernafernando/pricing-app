import { useId, useState } from 'react';
import { ArrowDown, ArrowUp, Pencil, Trash2 } from 'lucide-react';
import ModalTesla from '../ModalTesla';
import { EtiquetaChip } from './Carpetas';
import { motivo } from './formato';
import { COLORES, LARGO_NOMBRE, editable, nombreRepetido } from './organizacion';
import styles from './GestionarOrganizacion.module.css';

const COLOR_NUEVA = 'azul';

/** Runs a change of the hook: `listo` after it went through, the API's reason in `setError` when refused. */
function usarCambio() {
  const [error, setError] = useState(null);
  const [ocupado, setOcupado] = useState(false);
  const correr = (pedido, listo) => {
    setOcupado(true);
    setError(null);
    return pedido
      .then(() => listo?.())
      .catch((e) => setError(motivo(e, 'No se pudo guardar el cambio.')))
      .finally(() => setOcupado(false));
  };
  return { error, setError, ocupado, correr };
}

function Aviso({ texto }) {
  if (!texto) return null;
  return (
    <p className={styles.error} role="alert">
      {texto}
    </p>
  );
}

function Confirmar({ nombre, aviso, onSi, onNo, ocupado }) {
  return (
    <div className={styles.confirmar}>
      <span>{aviso}</span>
      <button type="button" className={styles.peligro} aria-label={`Confirmar borrar ${nombre}`} onClick={onSi} disabled={ocupado}>
        Borrar
      </button>
      <button type="button" className={styles.secundario} onClick={onNo}>
        Cancelar
      </button>
    </div>
  );
}

function Carpetas({ org }) {
  const [nueva, setNueva] = useState('');
  const [editando, setEditando] = useState(null); // { id, nombre }
  const [borrando, setBorrando] = useState(null);
  const { error, setError, ocupado, correr } = usarCambio();
  const tituloId = useId();
  const ultima = org.carpetas.length - 1;

  const crear = (e) => {
    e.preventDefault();
    const nombre = nueva.trim();
    if (!nombre) return;
    if (nombreRepetido(org.carpetas, nombre)) {
      setError('Ya tenés una carpeta con ese nombre.');
      return;
    }
    correr(org.crearCarpeta(nombre), () => setNueva(''));
  };

  const renombrar = (carpeta) => {
    const nombre = editando.nombre.trim();
    if (!nombre || nombre === carpeta.nombre) {
      setEditando(null);
      return;
    }
    if (nombreRepetido(org.carpetas, nombre, carpeta.id)) {
      setError('Ya tenés una carpeta con ese nombre.');
      return;
    }
    correr(org.renombrarCarpeta(carpeta.id, nombre), () => setEditando(null));
  };

  return (
    <section className={styles.seccion} aria-labelledby={tituloId}>
      <h3 id={tituloId} className={styles.titulo}>
        Mis carpetas
      </h3>
      <p className={styles.ayuda}>Solo las ves vos. Cada chat va en una sola de tus carpetas; si no, queda en la Bandeja de entrada.</p>
      {org.carpetas.length === 0 && <p className={styles.vacio}>Todavía no tenés carpetas.</p>}
      <ul className={styles.lista}>
        {org.carpetas.map((c, i) => (
          <li key={c.id} className={styles.fila}>
            {editando?.id === c.id ? (
              <span className={styles.edicion}>
                <input
                  className={styles.input}
                  aria-label={`Nombre de ${c.nombre}`}
                  value={editando.nombre}
                  maxLength={LARGO_NOMBRE}
                  onChange={(e) => setEditando({ id: c.id, nombre: e.target.value })}
                />
                <button type="button" className={styles.primario} aria-label={`Guardar ${c.nombre}`} onClick={() => renombrar(c)} disabled={ocupado}>
                  Guardar
                </button>
                <button type="button" className={styles.secundario} onClick={() => setEditando(null)}>
                  Cancelar
                </button>
              </span>
            ) : (
              <>
                <span className={styles.nombre} data-nombre>
                  {c.nombre}
                </span>
                <span className={styles.acciones}>
                  <button type="button" className={styles.icono} aria-label={`Subir ${c.nombre}`} disabled={i === 0 || ocupado} onClick={() => correr(org.moverCarpeta(c.id, -1))}>
                    <ArrowUp size={14} aria-hidden="true" />
                  </button>
                  <button type="button" className={styles.icono} aria-label={`Bajar ${c.nombre}`} disabled={i === ultima || ocupado} onClick={() => correr(org.moverCarpeta(c.id, 1))}>
                    <ArrowDown size={14} aria-hidden="true" />
                  </button>
                  <button type="button" className={styles.icono} aria-label={`Renombrar ${c.nombre}`} onClick={() => setEditando({ id: c.id, nombre: c.nombre })}>
                    <Pencil size={14} aria-hidden="true" />
                  </button>
                  <button type="button" className={styles.icono} aria-label={`Borrar ${c.nombre}`} onClick={() => setBorrando(c.id)}>
                    <Trash2 size={14} aria-hidden="true" />
                  </button>
                </span>
              </>
            )}
            {borrando === c.id && (
              <Confirmar
                nombre={c.nombre}
                aviso={`¿Borrar «${c.nombre}»? Sus chats vuelven a la Bandeja de entrada.`}
                ocupado={ocupado}
                onNo={() => setBorrando(null)}
                onSi={() => correr(org.borrarCarpeta(c.id), () => setBorrando(null))}
              />
            )}
          </li>
        ))}
      </ul>
      <form className={styles.nueva} onSubmit={crear}>
        <input
          className={styles.input}
          aria-label="Nueva carpeta"
          placeholder="Nueva carpeta"
          value={nueva}
          maxLength={LARGO_NOMBRE}
          onChange={(e) => setNueva(e.target.value)}
        />
        <button type="submit" className={styles.primario} disabled={ocupado || !nueva.trim()}>
          Crear carpeta
        </button>
      </form>
      <Aviso texto={error} />
    </section>
  );
}

function Etiquetas({ org, puedeGlobales }) {
  const [nueva, setNueva] = useState({ nombre: '', color: COLOR_NUEVA, global: false });
  const [editando, setEditando] = useState(null); // { id, nombre, color }
  const [borrando, setBorrando] = useState(null);
  const { error, setError, ocupado, correr } = usarCambio();
  const tituloId = useId();

  const repetida = (nombre, global, excluir = null) =>
    nombreRepetido(org.etiquetas, nombre, excluir, global)
      ? global
        ? 'Ya hay una etiqueta global con ese nombre.'
        : 'Ya tenés una etiqueta con ese nombre.'
      : null;

  const crear = (e) => {
    e.preventDefault();
    const nombre = nueva.nombre.trim();
    if (!nombre) return;
    const global = puedeGlobales && nueva.global;
    const motivoRepetida = repetida(nombre, global);
    if (motivoRepetida) {
      setError(motivoRepetida);
      return;
    }
    correr(org.crearEtiqueta(nombre, nueva.color, global), () => setNueva({ nombre: '', color: COLOR_NUEVA, global: false }));
  };

  const guardar = (etiqueta) => {
    const nombre = editando.nombre.trim();
    if (!nombre) return;
    const motivoRepetida = repetida(nombre, etiqueta.global, etiqueta.id);
    if (motivoRepetida) {
      setError(motivoRepetida);
      return;
    }
    correr(org.editarEtiqueta(etiqueta.id, { nombre, color: editando.color }), () => setEditando(null));
  };

  return (
    <section className={styles.seccion} aria-labelledby={tituloId}>
      <h3 id={tituloId} className={styles.titulo}>
        Etiquetas
      </h3>
      <p className={styles.ayuda}>
        Sirven para filtrar los chats, estén en la carpeta que estén. Las personales las ves solo vos; las globales las ven
        todos y cualquiera puede ponerlas o sacarlas de un chat.
        {!puedeGlobales && ' Las globales las crean quienes tienen el permiso de etiquetas globales.'}
      </p>
      <ul className={styles.lista}>
        {org.etiquetas.map((e) => {
          const puede = editable(e, puedeGlobales);
          return (
            <li key={e.id} className={styles.fila}>
              {editando?.id === e.id ? (
                <span className={styles.edicion}>
                  <input
                    className={styles.input}
                    aria-label={`Nombre de ${e.nombre}`}
                    value={editando.nombre}
                    maxLength={LARGO_NOMBRE}
                    onChange={(ev) => setEditando({ ...editando, nombre: ev.target.value })}
                  />
                  <select
                    className={styles.select}
                    aria-label={`Color de ${e.nombre}`}
                    value={editando.color}
                    onChange={(ev) => setEditando({ ...editando, color: ev.target.value })}
                  >
                    {COLORES.map((c) => (
                      <option key={c.key} value={c.key}>
                        {c.label}
                      </option>
                    ))}
                  </select>
                  <button type="button" className={styles.primario} aria-label={`Guardar ${e.nombre}`} onClick={() => guardar(e)} disabled={ocupado}>
                    Guardar
                  </button>
                  <button type="button" className={styles.secundario} onClick={() => setEditando(null)}>
                    Cancelar
                  </button>
                </span>
              ) : (
                <>
                  <span className={styles.nombre}>
                    <EtiquetaChip etiqueta={e} />
                    <span className={styles.tipo}>{e.global ? 'Global' : 'Personal'}</span>
                  </span>
                  {puede && (
                    <span className={styles.acciones}>
                      <button
                        type="button"
                        className={styles.icono}
                        aria-label={`Editar ${e.nombre}`}
                        onClick={() => setEditando({ id: e.id, nombre: e.nombre, color: e.color })}
                      >
                        <Pencil size={14} aria-hidden="true" />
                      </button>
                      <button type="button" className={styles.icono} aria-label={`Borrar ${e.nombre}`} onClick={() => setBorrando(e.id)}>
                        <Trash2 size={14} aria-hidden="true" />
                      </button>
                    </span>
                  )}
                </>
              )}
              {borrando === e.id && (
                <Confirmar
                  nombre={e.nombre}
                  aviso={
                    e.global
                      ? `¿Borrar «${e.nombre}»? Se quita de todos los chats, para todos.`
                      : `¿Borrar «${e.nombre}»? Se quita de tus chats.`
                  }
                  ocupado={ocupado}
                  onNo={() => setBorrando(null)}
                  onSi={() => correr(org.borrarEtiqueta(e.id), () => setBorrando(null))}
                />
              )}
            </li>
          );
        })}
      </ul>
      <form className={styles.nueva} onSubmit={crear}>
        <input
          className={styles.input}
          aria-label="Nueva etiqueta"
          placeholder="Nueva etiqueta"
          value={nueva.nombre}
          maxLength={LARGO_NOMBRE}
          onChange={(e) => setNueva({ ...nueva, nombre: e.target.value })}
        />
        <select className={styles.select} aria-label="Color" value={nueva.color} onChange={(e) => setNueva({ ...nueva, color: e.target.value })}>
          {COLORES.map((c) => (
            <option key={c.key} value={c.key}>
              {c.label}
            </option>
          ))}
        </select>
        {puedeGlobales && (
          <label className={styles.check}>
            <input type="checkbox" checked={nueva.global} onChange={(e) => setNueva({ ...nueva, global: e.target.checked })} />
            Global: la ven todos
          </label>
        )}
        <button type="submit" className={styles.primario} disabled={ocupado || !nueva.nombre.trim()}>
          Crear etiqueta
        </button>
      </form>
      <Aviso texto={error} />
    </section>
  );
}

/**
 * The folders and flags manager (owner L7-L8): my folders (create, rename, reorder, delete: their chats go back to
 * the inbox) and the flags I see. Anyone creates and changes their personal flags; the global ones only with
 * `whatsapp.etiquetas_globales` (`puedeGlobales`), the backend refuses them otherwise. `org`: the `useOrganizacion`
 * hook. Closes only from its buttons.
 */
export default function GestionarOrganizacion({ org, puedeGlobales, onClose }) {
  return (
    <ModalTesla
      isOpen
      onClose={onClose}
      closeOnOverlay={false}
      title="Carpetas y etiquetas"
      size="md"
      footer={
        <button type="button" className={styles.secundario} onClick={onClose}>
          Cerrar
        </button>
      }
    >
      <div className={styles.cuerpo}>
        <Carpetas org={org} />
        <Etiquetas org={org} puedeGlobales={puedeGlobales} />
      </div>
    </ModalTesla>
  );
}
