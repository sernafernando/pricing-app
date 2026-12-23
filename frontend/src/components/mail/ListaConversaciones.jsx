import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Paperclip, Send } from 'lucide-react';
import api from '../../services/api';
import CuentaTag from './CuentaTag';
import { fechaCorta } from './formato';
import { claveDe } from './conversaciones';
import styles from './ListaConversaciones.module.css';

const NIVEL_MAXIMO = 5; // deeper replies keep this indent: the column is 400px

/**
 * The mail list grouped by conversation, as Thunderbird does (odd/tasks/mail-conversaciones.md S1, S4, S7): one row per
 * conversation; its arrow opens the tree underneath, each reply under the mail it answers. Closed, a row (and its
 * checkbox) is the whole conversation; open, it is its first mail. Arrow keys move the focus and open or close.
 * `carga` changes with every load from the server: the open trees reload with it. A load of the same `vista` (filters
 * and page) keeps the row the user is looking at where it was.
 */
export default function ListaConversaciones({
  conversaciones,
  carga,
  vista,
  seleccion,
  onSeleccionar,
  abierta,
  onAbrir,
  nombreCarpeta,
  children,
}) {
  const [desplegadas, setDesplegadas] = useState(() => new Set());
  const [arboles, setArboles] = useState({}); // {key: {carga, mensajes, error}}; one that failed is asked for again
  const lista = useRef(null);
  const ancla = useRef(null); // {clave, top, vista}: the first row in view

  useEffect(() => {
    let vigente = true;
    for (const c of conversaciones) {
      const clave = claveDe(c);
      if (!desplegadas.has(clave) || (arboles[clave]?.carga === carga && !arboles[clave].error)) continue;
      api
        .get(`/mail/mensajes/${c.ids[c.ids.length - 1]}/conversacion`)
        .then(({ data }) => vigente && setArboles((a) => ({ ...a, [clave]: { carga, mensajes: data } })))
        .catch(() => vigente && setArboles((a) => ({ ...a, [clave]: { ...a[clave], carga, error: true } }))); // a tree already shown stays
    }
    return () => {
      vigente = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only a load or an opened row asks for trees
  }, [desplegadas, carga]);

  const mirar = () => {
    const ul = lista.current;
    const arriba = ul.getBoundingClientRect().top;
    const fila = [...ul.querySelectorAll('li[data-clave]')].find((li) => li.getBoundingClientRect().bottom > arriba);
    ancla.current = fila ? { clave: fila.dataset.clave, top: fila.getBoundingClientRect().top, vista } : null;
  };
  useLayoutEffect(() => {
    const antes = ancla.current;
    const ul = lista.current;
    if (antes && antes.vista === vista && ul.scrollTop > 0) {
      const fila = [...ul.querySelectorAll('li[data-clave]')].find((li) => li.dataset.clave === antes.clave);
      if (fila) ul.scrollTop += fila.getBoundingClientRect().top - antes.top;
    }
    mirar();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- after a load; scrolling and opening rows record it too
  }, [carga, vista]);
  useLayoutEffect(mirar);

  const desplegar = (clave, abrir) =>
    setDesplegadas((d) => {
      const nuevas = new Set(d);
      if (abrir) nuevas.add(clave);
      else nuevas.delete(clave);
      return nuevas;
    });

  const teclas = (e) => {
    const li = e.target.closest('li[data-clave]');
    if (!li || e.target.type === 'checkbox' || e.altKey || e.ctrlKey || e.metaKey) return;
    const filas = [...lista.current.querySelectorAll('button[data-fila]')];
    const actual = filas.indexOf(li.querySelector('button[data-fila]'));
    const { clave, varios, hija } = li.dataset;
    const cabeza = () => filas.findLastIndex((f, i) => i <= actual && !f.closest('li').dataset.hija);
    let destino = null;
    if (e.key === 'ArrowDown') destino = actual + 1;
    else if (e.key === 'ArrowUp') destino = actual - 1;
    else if (e.key === 'ArrowRight' && varios && !desplegadas.has(clave)) desplegar(clave, true);
    else if (e.key === 'ArrowRight' && varios) destino = actual + 1;
    else if (e.key === 'ArrowLeft' && hija) destino = cabeza();
    else if (e.key === 'ArrowLeft' && varios) desplegar(clave, false);
    else return;
    e.preventDefault();
    if (destino !== null) filas[destino]?.focus();
  };

  return (
    <ul ref={lista} className={styles.lista} aria-label="Mails" onKeyDown={teclas} onScroll={mirar}>
      {conversaciones.map((c) => {
        const clave = claveDe(c);
        const varios = c.ids.length > 1;
        const arbol = arboles[clave];
        const desplegada = varios && desplegadas.has(clave);
        const [primero, ...respuestas] = (desplegada && arbol?.mensajes) || [];
        const deLaFila = primero ? [primero.id] : c.ids;
        const marcados = deLaFila.filter((id) => seleccion.has(id)).length;
        const sinLeer = deLaFila.filter((id) => c.ids_no_leidos.includes(id)).length;
        const asunto = c.asunto || '(sin asunto)';
        const activa = abierta?.clave === clave && (!primero || abierta.mensajeId === primero.id);
        const coincide = deLaFila.some((id) => c.coincidencias.includes(id));
        const fila = primero || c;
        const Flecha = desplegada ? ChevronDown : ChevronRight;
        return [
          <li key={clave} data-clave={clave} data-varios={varios || undefined} data-ids={deLaFila.join(' ')} className={styles.item}>
            <label className={styles.check}>
              <input
                type="checkbox"
                aria-label={primero || !varios ? `Seleccionar ${asunto}` : `Seleccionar la conversación ${asunto}`}
                checked={marcados === deLaFila.length}
                ref={(el) => {
                  if (el) el.indeterminate = marcados > 0 && marcados < deLaFila.length;
                }}
                onChange={() => onSeleccionar(deLaFila, marcados < deLaFila.length)}
              />
            </label>
            {varios ? (
              <button
                type="button"
                tabIndex={-1}
                className={styles.flecha}
                aria-expanded={desplegada}
                aria-label={`${desplegada ? 'Cerrar' : 'Abrir'} los ${c.ids.length} mails de ${asunto}`}
                onClick={() => desplegar(clave, !desplegada)}
              >
                <Flecha size={16} aria-hidden="true" />
              </button>
            ) : (
              <span className={styles.flecha} />
            )}
            <button
              type="button"
              data-fila
              data-leido={sinLeer ? 'false' : 'true'}
              className={`${styles.fila} ${activa ? styles.activa : ''} ${sinLeer ? styles.noLeido : ''} ${coincide ? styles.coincide : ''}`}
              onClick={() => onAbrir(c, primero?.id ?? null)}
            >
              <span className={styles.arriba}>
                <span className={styles.de}>
                  {primero ? de(primero) : `${c.solo_enviados ? 'Para: ' : ''}${c.participantes.join(', ')}`}
                </span>
                {varios && (
                  <span className={styles.cuenta} title={`${c.ids.length} mails`}>
                    {c.ids.length}
                  </span>
                )}
                {sinLeer > 0 && <span className={varios && !primero ? styles.sinLeer : styles.srOnly}>{primero || !varios ? 'No leído' : `${sinLeer} sin leer`}</span>}
                <span className={styles.fecha}>{fechaCorta(fila.fecha)}</span>
              </span>
              <span className={styles.asunto}>
                {(primero ? !primero.entrante : c.solo_enviados) && <Send size={12} aria-label="Enviado" />}
                <span className={styles.corte}>{asunto}</span>
                {fila.tiene_adjuntos && <Paperclip size={12} aria-label="Con adjuntos" />}
              </span>
              <span className={styles.extracto}>{fila.extracto}</span>
              {!primero && c.coincidencias.length > 0 && varios && (
                <span className={styles.coinciden}>
                  {c.coincidencias.length === 1 ? 'Coincide 1' : `Coinciden ${c.coincidencias.length}`} de {c.ids.length}
                </span>
              )}
              {c.vinculo && (
                <span className={styles.cuentaCliente}>
                  <CuentaTag vinculo={c.vinculo} />
                </span>
              )}
            </button>
          </li>,
          desplegada && arbol?.error && (
            <li key={`${clave}-error`} role="alert" className={styles.aviso}>
              No se pudo abrir la conversación
            </li>
          ),
          ...respuestas.map((m) => {
            const noLeido = c.ids_no_leidos.includes(m.id);
            const coincideHija = c.coincidencias.includes(m.id);
            return (
              <li
                key={`${clave}-${m.id}`}
                data-clave={clave}
                data-hija
                data-ids={m.id}
                className={`${styles.item} ${styles.hija}`}
                style={{ '--nivel': Math.min(m.nivel, NIVEL_MAXIMO) }}
              >
                <label className={styles.check}>
                  <input
                    type="checkbox"
                    aria-label={`Seleccionar ${de(m)}, ${m.asunto || '(sin asunto)'}`}
                    checked={seleccion.has(m.id)}
                    onChange={() => onSeleccionar([m.id], !seleccion.has(m.id))}
                  />
                </label>
                <button
                  type="button"
                  data-fila
                  data-leido={noLeido ? 'false' : 'true'}
                  className={`${styles.fila} ${abierta?.clave === clave && abierta.mensajeId === m.id ? styles.activa : ''} ${noLeido ? styles.noLeido : ''} ${coincideHija ? styles.coincide : ''}`}
                  title={m.asunto || undefined}
                  onClick={() => onAbrir(c, m.id)}
                >
                  <span className={styles.arriba}>
                    {!m.entrante && <Send size={12} aria-label="Enviado" />}
                    <span className={styles.de}>{de(m)}</span>
                    <span className={styles.carpeta}>{nombreCarpeta(m)}</span>
                    {m.tiene_adjuntos && <Paperclip size={12} aria-label="Con adjuntos" />}
                    <span className={styles.fecha}>{fechaCorta(m.fecha)}</span>
                  </span>
                  <span className={styles.extracto}>{m.extracto}</span>
                  {noLeido && <span className={styles.srOnly}>No leído</span>}
                  {coincideHija && <span className={styles.srOnly}>Coincide</span>}
                </button>
              </li>
            );
          }),
        ];
      })}
      {children}
    </ul>
  );
}

function de(m) {
  return m.de_nombre || m.de || '';
}
