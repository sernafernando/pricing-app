import { useState } from 'react';
import { Send } from 'lucide-react';
import { vinculacionesTNAPI } from '../../services/vinculacionesTNAPI';
import AccionDialog from './AccionDialog';
import EnVivo from './EnVivo';
import VinculosTabla from './VinculosTabla';
import { formatEntero, formatPrecio } from './vinculacionesFormat';
import styles from './VinculacionesTN.module.css';

const api = vinculacionesTNAPI;
/** The API's cap of one pilot request. */
const MAX_PILOTO = 200;

const RESULTADO_CAMPO = (campo) => {
  if (campo.ok === true) return `${campo.campo} enviado (${campo.valor_nuevo})`;
  if (campo.ok === false) return `${campo.campo} falló (${campo.detalle || `código ${campo.status_code ?? '—'}`})`;
  return `${campo.campo} sin confirmar`;
};

/** "3 enviadas, 1 falló" for the bulk push summary. */
const textoResumen = ({ enviadas, fallidas }) =>
  `${enviadas.length} ${enviadas.length === 1 ? 'enviada' : 'enviadas'}, ${fallidas.length} ${fallidas.length === 1 ? 'falló' : 'fallaron'}`;

const COLUMNAS = [
  {
    id: 'piloto',
    titulo: 'Piloto',
    render: (fila) => (
      <span className={styles.apilado}>
        <span>{fila.en_piloto ? 'Sí' : 'No'}</span>
        {fila.envio_error && (
          <span className={styles.errorTexto} title={fila.envio_error.error ?? undefined}>
            Envío con error tras {fila.envio_error.intentos} intentos
          </span>
        )}
      </span>
    ),
  },
  {
    id: 'gbp',
    titulo: 'Últimos de GBP',
    render: (fila) => (
      <span className={styles.apilado}>
        <span>Precio {formatPrecio(fila.gbp_last_price)}</span>
        <span className={styles.secundario}>Promo {formatPrecio(fila.gbp_last_promo)}</span>
        <span className={styles.secundario}>Stock {formatEntero(fila.gbp_last_stock)}</span>
      </span>
    ),
  },
  { id: 'vivo', titulo: 'Tienda Nube en vivo', render: (fila) => <EnVivo tnVariantId={fila.tn_variant_id} /> },
];

/**
 * Fallan en GBP: GBP links them but has price, promo and stock in 0. They are the pilot: with
 * `admin.gestionar_tn_publicacion`, rows go in or out of the pilot (per row or the selected ones, up to 200) and a
 * pilot row can be pushed now (confirmation and reason), or the ticked rows / every pilot row at once with one reason
 * for the batch and a summary of what was sent and what failed. Refused variants are listed with their reason.
 */
export default function FallanGbpTab({ version, puedePublicar, onHecho }) {
  const [accion, setAccion] = useState(null);
  const [seleccionadas, setSeleccionadas] = useState(() => new Set());
  const [rechazadas, setRechazadas] = useState([]);
  const [resumenEnvio, setResumenEnvio] = useState(null);

  const piloto = (ids, incluir) =>
    setAccion({
      titulo: incluir ? 'Incluir en el piloto' : 'Sacar del piloto',
      subtitulo: ids.length === 1 ? `Variante ${ids[0]}` : `${ids.length} variantes`,
      texto: incluir
        ? 'Los valores de hoy de Tienda Nube quedan como punto de partida: no se envía nada por ser distintos. Desde ahí, Pricing envía precio y stock solo cuando cambian de nuestro lado.'
        : 'Pricing deja de enviar precio y stock de estas variantes a Tienda Nube.',
      boton: incluir ? 'Incluir' : 'Sacar',
      motivoRequerido: false,
      ejecutar: async ({ motivo }) => {
        const { data } = await api.piloto(ids, incluir, motivo);
        setRechazadas(data.rechazadas ?? []);
        setSeleccionadas(new Set());
        return `Piloto actualizado: ${data.actualizadas?.length ?? 0} ${data.actualizadas?.length === 1 ? 'variante' : 'variantes'}.`;
      },
    });

  const empujar = (fila) =>
    setAccion({
      titulo: 'Empujar ahora a Tienda Nube',
      subtitulo: `${fila.producto_nombre ?? `Producto ${fila.tn_product_id}`} · variante ${fila.tn_variant_id}`,
      texto: 'Se envían ahora nuestro precio y stock de esta variante a Tienda Nube. Es un envío real y queda auditado.',
      boton: 'Empujar',
      peligro: true,
      ejecutar: async ({ motivo }) => {
        const { data } = await api.empujarAhora(fila.tn_variant_id, motivo);
        if (!data?.length) return 'No había nada para enviar.';
        return `Enviado a Tienda Nube: ${data.map(RESULTADO_CAMPO).join(' · ')}`;
      },
    });

  const empujarVarios = (ids) =>
    setAccion({
      titulo: 'Empujar ahora a Tienda Nube',
      subtitulo: ids ? `${ids.length} ${ids.length === 1 ? 'variante seleccionada' : 'variantes seleccionadas'}` : 'Todas las variantes del piloto',
      texto:
        'Se envían ahora nuestro precio y stock de cada variante a Tienda Nube, con un solo motivo para todas. Es un envío real y queda auditado. Las que no estén en el piloto se saltean.',
      boton: 'Empujar',
      peligro: true,
      ejecutar: async ({ motivo }) => {
        const { data } = await api.empujarVarios(ids ? { tnVariantIds: ids, motivo } : { todos: true, motivo });
        setResumenEnvio(data);
        setSeleccionadas(new Set());
        return textoResumen(data);
      },
    });

  const seleccion = puedePublicar
    ? {
        ids: seleccionadas,
        onToggle: (id) =>
          setSeleccionadas((prev) => {
            const next = new Set(prev);
            if (next.has(id)) next.delete(id);
            else if (next.size < MAX_PILOTO) next.add(id);
            return next;
          }),
        // Only this page's rows: ticks on other pages stay.
        onToggleTodas: (idsPagina, marcar) =>
          setSeleccionadas((prev) => {
            const next = new Set(prev);
            for (const id of idsPagina) {
              if (!marcar) next.delete(id);
              else if (next.size < MAX_PILOTO) next.add(id);
            }
            return next;
          }),
      }
    : undefined;

  const renderAcciones = puedePublicar
    ? (fila) => (
        <>
          <button
            type="button"
            className="btn-tesla outline sm"
            aria-label={`${fila.en_piloto ? 'Sacar del piloto' : 'Incluir en piloto'} la variante ${fila.tn_variant_id}`}
            onClick={() => piloto([fila.tn_variant_id], !fila.en_piloto)}
          >
            {fila.en_piloto ? 'Sacar del piloto' : 'Incluir en piloto'}
          </button>
          {fila.en_piloto && (
            <button
              type="button"
              className="btn-tesla outline sm"
              aria-label={`Empujar ahora la variante ${fila.tn_variant_id}`}
              onClick={() => empujar(fila)}
            >
              <Send size={14} aria-hidden="true" /> Empujar ahora
            </button>
          )}
        </>
      )
    : undefined;

  const ids = [...seleccionadas];
  return (
    <>
      <p className={styles.explicacion}>
        Pricing solo empuja precio y stock de las variantes en el piloto, y solo cuando cambian de nuestro lado,
        partiendo de lo que hoy tiene Tienda Nube. Con el envío apagado, solo registra lo que empujaría.
      </p>
      {puedePublicar && (
        <div className={styles.botones} role="group" aria-label="Acciones del piloto">
          <button type="button" className="btn-tesla outline sm" onClick={() => empujarVarios(null)}>
            <Send size={14} aria-hidden="true" /> Empujar todos los del piloto
          </button>
        </div>
      )}
      {resumenEnvio && (
        <div className={styles.rechazadas} role="status" aria-label="Resultado del envío a Tienda Nube">
          <p className={styles.rechazadasTitulo}>{textoResumen(resumenEnvio)}</p>
          {resumenEnvio.fallidas.length > 0 && (
            <ul>
              {resumenEnvio.fallidas.map((f) => (
                <li key={f.tn_variant_id}>
                  Variante {f.tn_variant_id}: {f.motivo}
                </li>
              ))}
            </ul>
          )}
          <button type="button" className="btn-tesla ghost sm" onClick={() => setResumenEnvio(null)}>
            Cerrar
          </button>
        </div>
      )}
      {puedePublicar && ids.length > 0 && (
        <div className={styles.barraSeleccion} aria-label="Acciones con las seleccionadas" role="group">
          <span>
            {ids.length} {ids.length === 1 ? 'seleccionada' : 'seleccionadas'} (máximo {MAX_PILOTO})
          </span>
          <button type="button" className="btn-tesla primary sm" onClick={() => piloto(ids, true)}>
            Incluir en piloto ({ids.length})
          </button>
          <button type="button" className="btn-tesla outline sm" onClick={() => piloto(ids, false)}>
            Sacar del piloto ({ids.length})
          </button>
          <button type="button" className="btn-tesla outline sm" onClick={() => empujarVarios(ids)}>
            <Send size={14} aria-hidden="true" /> Empujar ahora ({ids.length})
          </button>
        </div>
      )}
      {rechazadas.length > 0 && (
        <div className={styles.rechazadas} role="status" aria-label="Variantes que no cambiaron">
          <p className={styles.rechazadasTitulo}>
            {rechazadas.length === 1 ? 'Una variante no cambió:' : `${rechazadas.length} variantes no cambiaron:`}
          </p>
          <ul>
            {rechazadas.map((r) => (
              <li key={r.tn_variant_id}>
                Variante {r.tn_variant_id}: {r.motivo}
              </li>
            ))}
          </ul>
          <button type="button" className="btn-tesla ghost sm" onClick={() => setRechazadas([])}>
            Cerrar
          </button>
        </div>
      )}
      <VinculosTabla
        estado="falla_gbp"
        ariaLabel="Fallan en GBP"
        version={version}
        columnasExtra={COLUMNAS}
        seleccion={seleccion}
        renderAcciones={renderAcciones}
      />
      {accion && (
        <AccionDialog
          accion={accion}
          onClose={() => setAccion(null)}
          onHecho={(mensaje) => {
            setAccion(null);
            onHecho(mensaje);
          }}
        />
      )}
    </>
  );
}
