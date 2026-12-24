import { useEffect, useRef } from 'react';
import { useDraggable, useDroppable } from '@dnd-kit/core';
import { DIAS_CORTOS, diasDelEvento, fechaLarga, horaTexto, nombreDia, partesLocales } from './fechas';
import styles from './Calendario.module.css';

const MEDIA_HORA = 30;
const FRANJAS = Array.from({ length: 48 }, (_, i) => i * MEDIA_HORA);
const MAS_DE = 3; // month cells list this many events, then "+N más"

const nombreCompleto = (dia) => `${nombreDia(dia)} ${fechaLarga(dia, false)}`;

function etiqueta(ev) {
  if (ev.todo_el_dia) return `${ev.nombre}, todo el día`;
  return `${ev.nombre}, ${horaTexto(partesLocales(ev.inicio).minutos)} a ${horaTexto(partesLocales(ev.fin).minutos)}`;
}

const cubre = (ev, dia) => {
  const { desde, hasta } = diasDelEvento(ev);
  return desde <= dia && dia <= hasta;
};

/** One event: a button that opens it, draggable when the person may edit it. */
function Evento({ ev, className = '', style, conHora, onAbrir }) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({ id: `evento-${ev.id}`, disabled: !ev.puede_editar });
  return (
    <button
      type="button"
      ref={setNodeRef}
      className={`${styles.evento} ${ev.puede_editar ? '' : styles.eventoAjeno} ${isDragging ? styles.arrastrando : ''} ${className}`}
      style={style}
      aria-label={etiqueta(ev)}
      title={`${etiqueta(ev)}${ev.organizador?.nombre ? ` · ${ev.organizador.nombre}` : ''}`}
      {...attributes}
      {...listeners}
      onClick={(e) => {
        e.stopPropagation();
        onAbrir(ev);
      }}
    >
      {conHora && !ev.todo_el_dia && <span className={styles.eventoHora}>{horaTexto(partesLocales(ev.inicio).minutos)}</span>}
      {ev.nombre}
    </button>
  );
}

function CeldaMes({ dia, eventos, fueraDeMes, esHoy, onAbrir, onNuevo, onIrADia }) {
  const { setNodeRef, isOver } = useDroppable({ id: `dia-${dia}` });
  const visibles = eventos.slice(0, MAS_DE);
  return (
    <div
      ref={setNodeRef}
      role="group"
      aria-label={nombreCompleto(dia)}
      className={`${styles.celda} ${fueraDeMes ? styles.fueraDeMes : ''} ${esHoy ? styles.esHoy : ''} ${isOver ? styles.sobre : ''}`}
      onClick={() => onNuevo({ dia })}
    >
      <button
        type="button"
        className={styles.numeroDia}
        aria-label={`Ver el día ${fechaLarga(dia, false)}`}
        onClick={(e) => {
          e.stopPropagation();
          onIrADia(dia);
        }}
      >
        {Number(dia.slice(8))}
      </button>
      {visibles.map((ev) => (
        <Evento key={ev.id} ev={ev} conHora onAbrir={onAbrir} />
      ))}
      {eventos.length > MAS_DE && (
        <button
          type="button"
          className={styles.mas}
          onClick={(e) => {
            e.stopPropagation();
            onIrADia(dia);
          }}
        >
          +{eventos.length - MAS_DE} más
        </button>
      )}
    </div>
  );
}

const ordenar = (a, b) => (a.todo_el_dia !== b.todo_el_dia ? (a.todo_el_dia ? -1 : 1) : Date.parse(a.inicio) - Date.parse(b.inicio));

/** On a phone the frame slides sideways (its CSS): brings the asked day's column into sight. No-op when all fits. */
function mostrarColumna(marco, indice, total) {
  const libre = marco.scrollWidth - marco.clientWidth;
  if (libre > 0) marco.scrollLeft = (libre * indice) / (total - 1);
}

/** Month: whole weeks, each day with its events (all-day first), a click on the day creates one there. */
export function VistaMes({ dias, fecha, mes, hoy, eventos, onAbrir, onNuevo, onIrADia }) {
  const marco = useRef(null);
  useEffect(() => {
    mostrarColumna(marco.current, dias.indexOf(fecha) % 7, 7);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only on open: the page remounts it for each month
  }, []);
  return (
    <div className={`${styles.marco} ${styles.deslizaDias}`} ref={marco}>
      <div className={`${styles.cabeceraDias} ${styles.cabeceraMes}`}>
        {DIAS_CORTOS.map((d) => (
          <div key={d} className={styles.cabeceraDia}>
            {d}
          </div>
        ))}
      </div>
      <div className={styles.mes}>
        {dias.map((dia) => (
          <CeldaMes
            key={dia}
            dia={dia}
            eventos={eventos.filter((ev) => cubre(ev, dia)).sort(ordenar)}
            fueraDeMes={dia.slice(0, 7) !== mes}
            esHoy={dia === hoy}
            onAbrir={onAbrir}
            onNuevo={onNuevo}
            onIrADia={onIrADia}
          />
        ))}
      </div>
    </div>
  );
}

function Franja({ dia, minutos, onNuevo }) {
  const { setNodeRef, isOver } = useDroppable({ id: `slot-${dia}-${minutos}` });
  return <div ref={setNodeRef} className={`${styles.franja} ${isOver ? styles.sobre : ''}`} aria-hidden="true" onClick={() => onNuevo({ dia, minutos })} />;
}

function CeldaTodoElDia({ dia, eventos, onAbrir }) {
  const { setNodeRef, isOver } = useDroppable({ id: `dia-${dia}` });
  return (
    <div ref={setNodeRef} role="group" aria-label={`${nombreCompleto(dia)}, todo el día`} className={`${styles.todoElDiaCelda} ${isOver ? styles.sobre : ''}`}>
      {eventos.map((ev) => (
        <Evento key={ev.id} ev={ev} onAbrir={onAbrir} />
      ))}
    </div>
  );
}

// The day's timed events as blocks: top and height from the minutes, overlapping ones side by side.
function bloques(eventos, dia) {
  const tramos = eventos
    .map((ev) => {
      const a = partesLocales(ev.inicio);
      const b = partesLocales(ev.fin);
      const desde = a.dia < dia ? 0 : a.minutos;
      const hasta = b.dia > dia ? 24 * 60 : b.minutos;
      return { ev, desde, hasta: Math.max(hasta, desde + 20) };
    })
    .sort((x, y) => x.desde - y.desde || y.hasta - x.hasta);
  const resultado = [];
  let grupo = [];
  let finGrupo = -1;
  const cerrar = () => {
    const carriles = Math.max(1, ...grupo.map((t) => t.carril + 1));
    grupo.forEach((t) => resultado.push({ ...t, carriles }));
    grupo = [];
  };
  for (const t of tramos) {
    if (t.desde >= finGrupo) cerrar();
    const ocupados = grupo.filter((g) => g.hasta > t.desde).map((g) => g.carril);
    let carril = 0;
    while (ocupados.includes(carril)) carril += 1;
    grupo.push({ ...t, carril });
    finGrupo = Math.max(finGrupo, t.hasta);
  }
  cerrar();
  return resultado;
}

function ColumnaDia({ dia, eventos, onAbrir, onNuevo }) {
  return (
    <div role="group" aria-label={nombreCompleto(dia)} className={styles.columnaDia}>
      {FRANJAS.map((m) => (
        <Franja key={m} dia={dia} minutos={m} onNuevo={onNuevo} />
      ))}
      {bloques(eventos, dia).map(({ ev, desde, hasta, carril, carriles }) => (
        <Evento
          key={ev.id}
          ev={ev}
          className={styles.eventoBloque}
          style={{
            top: `calc(var(--alto-media-hora) * ${desde / MEDIA_HORA})`,
            height: `calc(var(--alto-media-hora) * ${(hasta - desde) / MEDIA_HORA} - 2px)`,
            left: `${(carril / carriles) * 100}%`,
            width: `calc(${100 / carriles}% - 4px)`,
          }}
          onAbrir={onAbrir}
        />
      ))}
    </div>
  );
}

/** Week and day: the all-day row, then half-hour slots from 00:00 to 24:00, scrolled to 08:00 on open. */
export function VistaTiempo({ dias, fecha, hoy, eventos, onAbrir, onNuevo }) {
  const marco = useRef(null);
  const horas = useRef(null);
  useEffect(() => {
    // The hours scroll by themselves on a computer; on a phone the whole frame does, under its sticky day names.
    const caja = horas.current.scrollHeight > horas.current.clientHeight ? horas.current : marco.current;
    caja.scrollTop = (8 * 60 * horas.current.scrollHeight) / (24 * 60);
    if (dias.length > 1) mostrarColumna(marco.current, dias.indexOf(fecha), dias.length);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only on open: the page remounts it for each period
  }, []);
  const columnas = `56px repeat(${dias.length}, minmax(0, 1fr))`;
  return (
    <div className={`${styles.marco} ${styles.semana} ${dias.length > 1 ? styles.deslizaDias : ''}`} ref={marco}>
      <div className={styles.encabezadoFijo}>
        <div className={styles.cabeceraDias} style={{ gridTemplateColumns: columnas }}>
          <div className={styles.esquina} />
          {dias.map((dia) => (
            <div key={dia} className={`${styles.cabeceraDia} ${dia === hoy ? styles.esHoy : ''}`}>
              {nombreDia(dia).slice(0, 3)} {Number(dia.slice(8))}
            </div>
          ))}
        </div>
        <div className={styles.todoElDia} style={{ gridTemplateColumns: columnas }}>
          <div className={styles.etiquetaTodoElDia}>Todo el día</div>
          {dias.map((dia) => (
            <CeldaTodoElDia key={dia} dia={dia} eventos={eventos.filter((ev) => ev.todo_el_dia && cubre(ev, dia))} onAbrir={onAbrir} />
          ))}
        </div>
      </div>
      <div className={styles.horas} style={{ gridTemplateColumns: columnas }} ref={horas}>
        <div className={styles.columnaHoras} aria-hidden="true">
          {Array.from({ length: 24 }, (_, h) => (
            <div key={h} className={styles.hora}>
              {h === 0 ? '' : horaTexto(h * 60)}
            </div>
          ))}
        </div>
        {dias.map((dia) => (
          <ColumnaDia key={dia} dia={dia} eventos={eventos.filter((ev) => !ev.todo_el_dia && cubre(ev, dia))} onAbrir={onAbrir} onNuevo={onNuevo} />
        ))}
      </div>
    </div>
  );
}
