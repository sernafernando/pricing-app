import { useEffect, useId, useRef, useState } from 'react';
import { Check, ChevronDown, Folder, Tag } from 'lucide-react';
import api from '../../services/api';
import { EtiquetaChip } from './Carpetas';
import { motivo } from './formato';
import { ordenarEtiquetas } from './organizacion';
import styles from './WhatsappBandeja.module.css';

/** A popup menu that closes on Escape or a click outside it. */
function useMenu() {
  const [abierto, setAbierto] = useState(false);
  const raiz = useRef(null);
  useEffect(() => {
    if (!abierto) return undefined;
    const fuera = (e) => raiz.current && !raiz.current.contains(e.target) && setAbierto(false);
    const escape = (e) => e.key === 'Escape' && setAbierto(false);
    document.addEventListener('mousedown', fuera);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('mousedown', fuera);
      document.removeEventListener('keydown', escape);
    };
  }, [abierto]);
  return { abierto, setAbierto, raiz };
}

const valida = (data) => data && 'carpeta_id' in data && Array.isArray(data.etiquetas);

/**
 * The open chat's folder and flags, under the conversation header (owner L6-L7): where it sits for me ("Mover a…" one
 * of my folders or back to the inbox) and its flags, put or taken off from "Etiquetas" (global ones by anyone who reads
 * the chat). A flag chip filters the list by that flag (`onEtiqueta`). Each change refreshes the list (`onCambio`);
 * a refused one shows the API's reason and keeps what was there. Nothing shows if the chat's organization can't be read.
 */
export default function OrganizarChat({ chatId, carpetas, etiquetas, onCambio, onEtiqueta, onOrganizar }) {
  const [estado, setEstado] = useState(null); // { carpeta_id, etiquetas }
  const [error, setError] = useState(null);
  const [ocupado, setOcupado] = useState(false);
  const mover = useMenu();
  const marcar = useMenu();
  const moverId = useId();
  const marcarId = useId();

  // Read again when the chat changes or the manager renames, recolors or deletes a flag: the chips follow.
  const claveEtiquetas = etiquetas.map((e) => `${e.id}:${e.nombre}:${e.color}:${e.global}`).join('|');
  useEffect(() => {
    let vigente = true;
    Promise.resolve()
      .then(() => api.get(`/whatsapp/chats/${chatId}/organizacion`))
      .then(({ data }) => vigente && setEstado(valida(data) ? data : null))
      .catch(() => vigente && setEstado(null));
    return () => {
      vigente = false;
    };
  }, [chatId, claveEtiquetas]);

  if (!estado) return null;

  const cambiar = (pedido, siVacio) => {
    setOcupado(true);
    setError(null);
    return pedido
      .then(({ data }) => {
        setEstado(valida(data) ? data : siVacio);
        onCambio();
      })
      .catch((e) => setError(motivo(e, 'No se pudo guardar el cambio.')))
      .finally(() => setOcupado(false));
  };

  const elegirCarpeta = (carpetaId) => {
    mover.setAbierto(false);
    if (carpetaId === estado.carpeta_id) return;
    cambiar(api.put(`/whatsapp/chats/${chatId}/carpeta`, { carpeta_id: carpetaId }), { ...estado, carpeta_id: carpetaId });
  };

  const puestas = new Set(estado.etiquetas.map((e) => e.id));
  const alternar = (etiqueta) => {
    const url = `/whatsapp/chats/${chatId}/etiquetas/${etiqueta.id}`;
    if (puestas.has(etiqueta.id)) {
      // DELETE may answer 204 (no body): the flag is then dropped here.
      cambiar(api.delete(url), { ...estado, etiquetas: estado.etiquetas.filter((e) => e.id !== etiqueta.id) });
    } else {
      cambiar(api.put(url), { ...estado, etiquetas: ordenarEtiquetas([...estado.etiquetas, etiqueta]) });
    }
  };

  const actual = carpetas.find((c) => c.id === estado.carpeta_id)?.nombre ?? 'Bandeja de entrada';
  const opciones = [{ id: null, nombre: 'Bandeja de entrada' }, ...carpetas];

  return (
    <div className={styles.organizar} role="group" aria-label="Carpeta y etiquetas del chat">
      <div className={styles.organizarMenu} ref={mover.raiz}>
        <button
          type="button"
          className={styles.organizarBoton}
          aria-label={`Mover a… (ahora en ${actual})`}
          aria-haspopup="menu"
          aria-expanded={mover.abierto}
          aria-controls={moverId}
          disabled={ocupado}
          onClick={() => mover.setAbierto((a) => !a)}
        >
          <Folder size={14} aria-hidden="true" />
          {actual}
          <ChevronDown size={14} aria-hidden="true" />
        </button>
        {mover.abierto && (
          <div className={styles.organizarPopup} id={moverId}>
            <ul role="menu" aria-label="Mover a" className={styles.organizarLista}>
              {opciones.map((c) => (
                <li
                  key={c.id ?? 'bandeja'}
                  role="menuitemradio"
                  aria-checked={c.id === estado.carpeta_id}
                  tabIndex={0}
                  className={styles.organizarItem}
                  onClick={() => elegirCarpeta(c.id)}
                  onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), elegirCarpeta(c.id))}
                >
                  {c.nombre}
                  {c.id === estado.carpeta_id && <Check size={14} aria-hidden="true" />}
                </li>
              ))}
            </ul>
            {carpetas.length === 0 && (
              <button
                type="button"
                className={styles.organizarCrear}
                onClick={() => {
                  mover.setAbierto(false);
                  onOrganizar();
                }}
              >
                Crear una carpeta
              </button>
            )}
          </div>
        )}
      </div>

      <span className={styles.organizarEtiquetas}>
        {estado.etiquetas.length === 0 && <span className={styles.organizarVacio}>Sin etiquetas</span>}
        {estado.etiquetas.map((e) => (
          <EtiquetaChip key={e.id} etiqueta={e} titulo={`Ver los chats con ${e.nombre}`} onClick={() => onEtiqueta(e.id)} />
        ))}
      </span>

      <div className={styles.organizarMenu} ref={marcar.raiz}>
        <button
          type="button"
          className={styles.organizarBoton}
          aria-haspopup="menu"
          aria-expanded={marcar.abierto}
          aria-controls={marcarId}
          onClick={() => marcar.setAbierto((a) => !a)}
        >
          <Tag size={14} aria-hidden="true" />
          Etiquetas
        </button>
        {marcar.abierto && (
          <div className={styles.organizarPopup} id={marcarId}>
            <ul role="menu" aria-label="Etiquetas del chat" className={styles.organizarLista}>
              {etiquetas.map((e) => (
                <li
                  key={e.id}
                  role="menuitemcheckbox"
                  aria-checked={puestas.has(e.id)}
                  aria-disabled={ocupado || undefined}
                  tabIndex={0}
                  className={styles.organizarItem}
                  onClick={() => !ocupado && alternar(e)}
                  onKeyDown={(ev) => (ev.key === 'Enter' || ev.key === ' ') && (ev.preventDefault(), !ocupado && alternar(e))}
                >
                  <span className={`${styles.etiquetaPunto} ${styles[`color_${e.color}`] ?? ''}`} aria-hidden="true" />
                  <span className={styles.organizarNombre}>{e.nombre}</span>
                  {e.global && <span className={styles.organizarGlobal}>Global</span>}
                  {puestas.has(e.id) && <Check size={14} aria-hidden="true" />}
                </li>
              ))}
            </ul>
            <button
              type="button"
              className={styles.organizarCrear}
              onClick={() => {
                marcar.setAbierto(false);
                onOrganizar();
              }}
            >
              Crear o cambiar etiquetas
            </button>
          </div>
        )}
      </div>

      {error && (
        <p className={styles.organizarError} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
