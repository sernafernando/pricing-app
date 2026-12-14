import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import api from '../services/api';
import { motivo } from '../components/whatsappBandeja/formato';
import CargaManual from '../components/crmMiDia/CargaManual';
import ItemFila from '../components/crmMiDia/ItemFila';
import { CIERRES, CLASES, cierresDe, clave, correr, esCierre, hoy, minutos, ordenar } from '../components/crmMiDia/formato';
import styles from '../components/crmMiDia/MiDia.module.css';

const TECLAS = Object.fromEntries([...CLASES, ...CIERRES].map((c) => [c.tecla, c.tipo]));
const ESCRIBIENDO = ['INPUT', 'TEXTAREA', 'SELECT'];

/** One counter of the header. */
function Dato({ label, valor, alerta }) {
  return (
    <div className={alerta ? styles.datoAlerta : styles.dato}>
      <span className={styles.datoLabel}>{label}</span>
      <strong>{valor}</strong>
    </div>
  );
}

/**
 * CRM → Mi día (D4a PR 3, crm-d4-plan.md §9 + L5): the seller's Anura calls and WhatsApp conversations of one
 * Buenos Aires day (`GET /crm/actividad/{fecha}/items`), classified one by one from the keyboard (↑/↓ to move, 1..5 a
 * class, 0 "no correspondía responder", Supr clears), the unanswered chats first; the day's derived counters and median
 * response time on top (`GET /crm/actividad/{fecha}`), and the manual block. Days past the 7-day window are read-only.
 */
export default function CrmMiDia() {
  const [fecha, setFecha] = useState(() => hoy());
  const [dia, setDia] = useState(null);
  const [lista, setLista] = useState(null);
  const [actual, setActual] = useState(0);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState(null);
  const tope = hoy();
  // The day on screen now: an answer that arrives after a day change belongs to the old day and is dropped.
  const vigente = useRef(fecha);

  // A day after today has nothing to show and the backend refuses it: the picker never opens one.
  const elegirFecha = (valor) => {
    if (valor && valor <= tope) setFecha(valor);
  };

  const leerDia = useCallback(
    () => api.get(`/crm/actividad/${fecha}`).then(({ data }) => vigente.current === fecha && setDia(data)),
    [fecha],
  );

  useEffect(() => {
    vigente.current = fecha;
    let activa = true;
    setDia(null);
    setLista(null);
    setError(null);
    setActual(0);
    Promise.all([api.get(`/crm/actividad/${fecha}`), api.get(`/crm/actividad/${fecha}/items`)])
      .then(([d, i]) => {
        if (!activa) return;
        setDia(d.data);
        setLista({ editable: i.data.editable, items: ordenar(i.data.items) });
      })
      .catch((e) => activa && setError(motivo(e, 'No se pudo leer el día.')));
    return () => {
      activa = false;
    };
  }, [fecha]);

  const marcar = useCallback(
    async (indice, tipo) => {
      const item = lista?.items[indice];
      if (!item || !lista.editable || guardando) return;
      setGuardando(true);
      setError(null);
      let data;
      try {
        ({ data } = await api.put(`/crm/actividad/${fecha}/items/${item.origen}/${item.id}`, { tipo }));
      } catch (e) {
        if (vigente.current === fecha) setError(motivo(e, 'No se pudo clasificar.'));
        setGuardando(false);
        return;
      }
      if (vigente.current !== fecha) {
        setGuardando(false); // saved on its own day; the day now on screen reads its own items
        return;
      }
      const items = lista.items.map((i, n) => (n === indice ? data : i));
      setLista({ ...lista, items });
      if (tipo !== null) {
        const siguiente = items.findIndex((i, n) => n > indice && i.pendiente);
        if (siguiente >= 0) setActual(siguiente);
      }
      // The class is saved; a failed re-read only leaves the counters stale.
      await leerDia().catch(() => vigente.current === fecha && setError('Clasificado, pero no se pudieron actualizar los contadores.'));
      setGuardando(false);
    },
    [fecha, guardando, leerDia, lista],
  );

  useEffect(() => {
    const tecla = (e) => {
      if (!lista?.items.length || ESCRIBIENDO.includes(e.target.tagName) || e.ctrlKey || e.metaKey || e.altKey) return;
      const item = lista.items[actual];
      if (e.key === 'ArrowDown' || e.key === 'j') setActual((n) => Math.min(n + 1, lista.items.length - 1));
      else if (e.key === 'ArrowUp' || e.key === 'k') setActual((n) => Math.max(n - 1, 0));
      else if (e.key in TECLAS) {
        const tipo = TECLAS[e.key];
        if (esCierre(tipo) ? cierresDe(item).some((c) => c.tipo === tipo) && !item.clasificable : item.clasificable) marcar(actual, tipo);
      } else if ((e.key === 'Delete' || e.key === 'Backspace') && item.tipo) marcar(actual, null);
      else return;
      e.preventDefault();
    };
    window.addEventListener('keydown', tecla);
    return () => window.removeEventListener('keydown', tecla);
  }, [actual, lista, marcar]);

  return (
    <div className={styles.pagina}>
      <header className={styles.encabezado}>
        <h1>Mi día</h1>
        <div className={styles.fechas}>
          <button type="button" className="btn-tesla ghost sm" aria-label="Día anterior" onClick={() => setFecha(correr(fecha, -1))}>
            <ChevronLeft size={16} />
          </button>
          <input type="date" className={styles.fecha} aria-label="Fecha" value={fecha} max={tope} onChange={(e) => elegirFecha(e.target.value)} />
          <button type="button" className="btn-tesla ghost sm" aria-label="Día siguiente" disabled={fecha >= tope} onClick={() => setFecha(correr(fecha, 1))}>
            <ChevronRight size={16} />
          </button>
        </div>
      </header>

      {dia && (
        <section className={styles.resumen} aria-label="Resumen del día">
          <Dato label="Llamadas" valor={dia.llamadas ?? 'Sin interno'} />
          <Dato label="Conversaciones" valor={dia.conversaciones} />
          <Dato label="Sin clasificar" valor={dia.sin_clasificar} alerta={dia.sin_clasificar > 0} />
          <Dato label="Sin responder" valor={dia.sin_responder} alerta={dia.sin_responder > 0} />
          <Dato label="Mediana de respuesta" valor={dia.mediana_respuesta_min == null ? '—' : minutos(dia.mediana_respuesta_min)} />
          {CLASES.map((c) => (
            <Dato key={c.tipo} label={c.label} valor={dia[c.contador]} />
          ))}
        </section>
      )}

      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      {lista && !lista.editable && <p className={styles.aviso}>Solo lectura: se corrige hasta 7 días atrás.</p>}

      {lista && (
        <>
          <p className={styles.ayuda}>
            Elegí una fila (o movete con ↑ ↓, o <kbd>j</kbd> <kbd>k</kbd>) y tocá <kbd>1</kbd>…<kbd>5</kbd> para la clase,{' '}
            <kbd>9</kbd> si lo contactaste por mail, <kbd>0</kbd> si no pedía respuesta (listo) y <kbd>Supr</kbd> o <kbd>⌫</kbd>{' '}
            para quitarla.
          </p>
          {lista.items.length === 0 ? (
            <p className={styles.vacio}>No hay llamadas ni conversaciones este día.</p>
          ) : (
            <ul className={styles.lista} aria-label="Llamadas y conversaciones">
              {lista.items.map((item, n) => (
                <ItemFila
                  key={clave(item)}
                  item={item}
                  actual={n === actual}
                  editable={lista.editable}
                  guardando={guardando}
                  onElegir={() => setActual(n)}
                  onMarcar={(tipo) => marcar(n, tipo)}
                />
              ))}
            </ul>
          )}
        </>
      )}

      {dia && (
        <CargaManual
          key={fecha}
          fecha={fecha}
          dia={dia}
          editable={Boolean(lista?.editable)}
          onGuardado={(guardado) => guardado.fecha === vigente.current && setDia(guardado)}
        />
      )}
    </div>
  );
}
