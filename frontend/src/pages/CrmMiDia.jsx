import { useCallback, useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import api from '../services/api';
import { motivo } from '../components/whatsappBandeja/formato';
import ItemFila from '../components/crmMiDia/ItemFila';
import { CLASES, NO_CORRESPONDIA, clave, correr, hoy, ordenar } from '../components/crmMiDia/formato';
import styles from '../components/crmMiDia/MiDia.module.css';

const TECLAS = Object.fromEntries([...CLASES.map((c) => [c.tecla, c.tipo]), ['0', NO_CORRESPONDIA]]);
const ESCRIBIENDO = ['INPUT', 'TEXTAREA', 'SELECT'];

/**
 * CRM → Mi día (D4a PR 3, crm-d4-plan.md §9 + L5): the seller's Anura calls and WhatsApp conversations of one
 * Buenos Aires day (`GET /crm/actividad/{fecha}/items`), classified one by one from the keyboard (↑/↓ to move, 1..5 a
 * class, 0 "no correspondía responder", Supr clears), the unanswered chats first. Days past the 7-day window are
 * read-only.
 */
export default function CrmMiDia() {
  const [fecha, setFecha] = useState(() => hoy());
  const [lista, setLista] = useState(null);
  const [actual, setActual] = useState(0);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState(null);
  const tope = hoy();

  useEffect(() => {
    let vigente = true;
    setLista(null);
    setError(null);
    setActual(0);
    api
      .get(`/crm/actividad/${fecha}/items`)
      .then(({ data }) => vigente && setLista({ editable: data.editable, items: ordenar(data.items) }))
      .catch((e) => vigente && setError(motivo(e, 'No se pudo leer el día.')));
    return () => {
      vigente = false;
    };
  }, [fecha]);

  const marcar = useCallback(
    async (indice, tipo) => {
      const item = lista?.items[indice];
      if (!item || !lista.editable || guardando) return;
      setGuardando(true);
      setError(null);
      try {
        const { data } = await api.put(`/crm/actividad/${fecha}/items/${item.origen}/${item.id}`, { tipo });
        const items = lista.items.map((i, n) => (n === indice ? data : i));
        setLista({ ...lista, items });
        if (tipo !== null) {
          const siguiente = items.findIndex((i, n) => n > indice && i.pendiente);
          if (siguiente >= 0) setActual(siguiente);
        }
      } catch (e) {
        setError(motivo(e, 'No se pudo clasificar.'));
      } finally {
        setGuardando(false);
      }
    },
    [fecha, guardando, lista],
  );

  useEffect(() => {
    const tecla = (e) => {
      if (!lista?.items.length || ESCRIBIENDO.includes(e.target.tagName) || e.ctrlKey || e.metaKey || e.altKey) return;
      const item = lista.items[actual];
      if (e.key === 'ArrowDown' || e.key === 'j') setActual((n) => Math.min(n + 1, lista.items.length - 1));
      else if (e.key === 'ArrowUp' || e.key === 'k') setActual((n) => Math.max(n - 1, 0));
      else if (e.key in TECLAS) {
        const tipo = TECLAS[e.key];
        if (tipo === NO_CORRESPONDIA ? item.origen === 'whatsapp' && !item.clasificable : item.clasificable) marcar(actual, tipo);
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
          <input type="date" className={styles.fecha} aria-label="Fecha" value={fecha} max={tope} onChange={(e) => e.target.value && setFecha(e.target.value)} />
          <button type="button" className="btn-tesla ghost sm" aria-label="Día siguiente" disabled={fecha >= tope} onClick={() => setFecha(correr(fecha, 1))}>
            <ChevronRight size={16} />
          </button>
        </div>
      </header>

      {error && <p className={styles.error}>{error}</p>}
      {lista && !lista.editable && <p className={styles.aviso}>Solo lectura: se corrige hasta 7 días atrás.</p>}

      {lista && (
        <>
          <p className={styles.ayuda}>
            Elegí una fila (o movete con ↑ ↓) y tocá <kbd>1</kbd>…<kbd>5</kbd> para la clase, <kbd>0</kbd> si el chat no pedía
            respuesta y <kbd>Supr</kbd> para quitarla.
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
    </div>
  );
}
