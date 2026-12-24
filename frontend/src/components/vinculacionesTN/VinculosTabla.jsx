import { Fragment, useEffect, useState } from 'react';
import { AlertTriangle, History, Search } from 'lucide-react';
import { Pagination } from '../kit';
import { vinculacionesTNAPI } from '../../services/vinculacionesTNAPI';
import Historial from './Historial';
import { AVISO_GBP, MOTIVO_ESTADO, ORIGEN, formatPrecio, itemTexto, mensajeError } from './vinculacionesFormat';
import PhoneTable from '../kit/PhoneTable';
import styles from './VinculacionesTN.module.css';

const PAGE_SIZES = [25, 50, 100, 200];
const COLUMNAS_FIJAS = 8; // Producto, Publicado, Precio TN, Ítem elegido, GBP, Nuestro SKU, Candidatos EAN, Estado

function ItemCelda({ item }) {
  if (!item) return <span className={styles.secundario}>—</span>;
  return (
    <span className={styles.apilado}>
      <span className={styles.codigo}>{item.codigo ?? item.item_id}</span>
      {item.descripcion && <span className={styles.secundario}>{item.descripcion}</span>}
    </span>
  );
}

/** The cells every tab shows for a row: TN's data, each source's item and the state's reason. */
function CeldasFila({ fila }) {
  return (
    <>
      <td className={styles.producto}>
        <span className={styles.apilado}>
          <span className={styles.nombre}>{fila.producto_nombre ?? `Producto ${fila.tn_product_id}`}</span>
          <span className={styles.codigo}>{fila.variant_sku || 'Sin SKU'}</span>
          <span className={styles.secundario}>
            Prod. {fila.tn_product_id} · Var. {fila.tn_variant_id}
          </span>
        </span>
      </td>
      <td>{fila.published == null ? '—' : fila.published ? 'Sí' : 'No'}</td>
      <td className={styles.num}>
        <span className={styles.apilado}>
          <span>{formatPrecio(fila.precio_tn)}</span>
          {fila.precio_promocional_tn != null && (
            <span className={styles.secundario}>Promo {formatPrecio(fila.precio_promocional_tn)}</span>
          )}
        </span>
      </td>
      <td>
        <span className={styles.apilado}>
          <ItemCelda item={fila.item} />
          <span className={styles.pill}>{ORIGEN[fila.origen] ?? fila.origen}</span>
        </span>
      </td>
      <td>
        <ItemCelda item={fila.gbp_item} />
      </td>
      <td>
        <ItemCelda item={fila.sku_item} />
      </td>
      <td>
        {fila.candidatos_ean?.length ? (
          <ul className={styles.candidatos}>
            {fila.candidatos_ean.map((c) => (
              <li key={c.item_id}>{itemTexto(c)}</li>
            ))}
          </ul>
        ) : (
          <span className={styles.secundario}>—</span>
        )}
      </td>
      <td className={styles.estadoCelda}>
        <span className={styles.apilado}>
          {fila.motivo_estado && <span>{MOTIVO_ESTADO[fila.motivo_estado] ?? fila.motivo_estado}</span>}
          {fila.motivo && <span className={styles.secundario}>Motivo: {fila.motivo}</span>}
          {fila.updated_by && <span className={styles.secundario}>Por {fila.updated_by}</span>}
          {fila.motivo_estado === 'gbp_distinto_de_manual' && (
            <span className={styles.aviso}>
              <AlertTriangle size={12} aria-hidden="true" />
              <span>{AVISO_GBP}</span>
            </span>
          )}
        </span>
      </td>
    </>
  );
}

/**
 * One tab's list of TN variants (`GET /tn-vinculaciones?estado=…`): search, pagination, the shared columns, the tab's
 * extra columns and actions, and each row's history (expandable). `version` reads it again after an action.
 *
 * @param {object} props
 * @param {string} props.estado
 * @param {string} props.ariaLabel
 * @param {number} props.version
 * @param {{ id: string, titulo: string, num?: boolean, render: (fila: object) => import('react').ReactNode }[]} [props.columnasExtra]
 * @param {(fila: object) => import('react').ReactNode} [props.renderAcciones]
 * @param {(grupo: { tnProductId: number, nombre: string, filas: object[] }) => import('react').ReactNode} [props.renderGrupo]
 *   Groups the rows by TN product, with this in the group's header row.
 * @param {{ ids: Set<number>, onToggle: (id: number) => void, onToggleTodas: (idsPagina: number[], marcar: boolean) => void }} [props.seleccion] Select-all acts on this page's ids only.
 * @param {import('react').ReactNode} [props.filtros] Extra filter controls next to the search.
 */
export default function VinculosTabla({
  estado,
  ariaLabel,
  version,
  columnasExtra = [],
  renderAcciones,
  renderGrupo,
  seleccion,
  filtros,
}) {
  const [texto, setTexto] = useState('');
  const [q, setQ] = useState('');
  const [offset, setOffset] = useState(0);
  const [pageSize, setPageSize] = useState(50);
  const [intento, setIntento] = useState(0);
  const [lectura, setLectura] = useState({ estado: 'cargando', filas: [], total: 0 });
  const [abiertos, setAbiertos] = useState(() => new Set());

  useEffect(() => {
    let activo = true;
    setLectura((prev) => ({ ...prev, estado: 'cargando' }));
    vinculacionesTNAPI
      .listar({ estado, q: q || undefined, page: Math.floor(offset / pageSize) + 1, page_size: pageSize })
      .then(({ data }) => {
        if (!activo) return;
        setLectura({ estado: 'listo', filas: data.filas ?? [], total: data.total ?? 0 });
      })
      .catch((err) => {
        if (!activo) return;
        setLectura({ estado: 'error', filas: [], total: 0, mensaje: mensajeError(err, 'No se pudo cargar la lista.') });
      });
    return () => {
      activo = false;
    };
  }, [estado, q, offset, pageSize, version, intento]);

  const buscar = (event) => {
    event.preventDefault();
    setOffset(0);
    setQ(texto.trim());
  };

  const toggleHistorial = (id) =>
    setAbiertos((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const { filas } = lectura;
  const columnas = COLUMNAS_FIJAS + columnasExtra.length + 1 + (seleccion ? 1 : 0);
  const idsPagina = filas.map((f) => f.tn_variant_id);
  const todasMarcadas = seleccion && idsPagina.length > 0 && idsPagina.every((id) => seleccion.ids.has(id));

  const grupos = [];
  if (renderGrupo) {
    for (const fila of filas) {
      const ultimo = grupos.at(-1);
      if (ultimo && ultimo.tnProductId === fila.tn_product_id) ultimo.filas.push(fila);
      else grupos.push({ tnProductId: fila.tn_product_id, nombre: fila.producto_nombre ?? `Producto ${fila.tn_product_id}`, filas: [fila] });
    }
  }

  const renderFila = (fila) => {
    const abierto = abiertos.has(fila.tn_variant_id);
    return (
      <Fragment key={fila.tn_variant_id}>
        <tr>
          {seleccion && (
            <td className={styles.check}>
              <input
                type="checkbox"
                aria-label={`Seleccionar la variante ${fila.tn_variant_id}`}
                checked={seleccion.ids.has(fila.tn_variant_id)}
                onChange={() => seleccion.onToggle(fila.tn_variant_id)}
              />
            </td>
          )}
          <CeldasFila fila={fila} />
          {columnasExtra.map((col) => (
            <td key={col.id} className={col.num ? styles.num : undefined}>
              {col.render(fila)}
            </td>
          ))}
          <td className={styles.acciones}>
            <span className={styles.botones}>
              {renderAcciones?.(fila)}
              <button
                type="button"
                className="btn-tesla ghost sm"
                aria-expanded={abierto}
                aria-label={`Historial de la variante ${fila.tn_variant_id}`}
                onClick={() => toggleHistorial(fila.tn_variant_id)}
              >
                <History size={14} aria-hidden="true" /> Historial
              </button>
            </span>
          </td>
        </tr>
        {abierto && (
          <tr className={styles.filaHistorial}>
            <td colSpan={columnas}>
              <Historial tnVariantId={fila.tn_variant_id} />
            </td>
          </tr>
        )}
      </Fragment>
    );
  };

  return (
    <>
      <section className={styles.filtros} aria-label={`Filtros de ${ariaLabel}`}>
        <form className={styles.buscar} onSubmit={buscar} role="search">
          <input
            type="search"
            className={styles.searchInput}
            aria-label="Buscar variantes"
            placeholder="Producto, SKU, código o id de variante"
            maxLength={100}
            value={texto}
            onChange={(e) => setTexto(e.target.value)}
          />
          <button type="submit" className="btn-tesla outline sm" aria-label="Buscar en la lista">
            <Search size={14} aria-hidden="true" />
          </button>
        </form>
        {filtros}
      </section>

      <section className={styles.card}>
        {lectura.estado === 'error' ? (
          <div className={styles.error} role="alert">
            <span>{lectura.mensaje}</span>
            <button type="button" className="btn-tesla outline sm" onClick={() => setIntento((n) => n + 1)}>
              Reintentar
            </button>
          </div>
        ) : lectura.estado === 'cargando' && filas.length === 0 ? (
          <p className={styles.nota} role="status">
            Cargando variantes…
          </p>
        ) : filas.length === 0 ? (
          <p className={styles.nota}>{q ? 'Ninguna variante coincide con la búsqueda.' : 'No hay variantes en esta solapa.'}</p>
        ) : (
          <PhoneTable className={styles.scroller} fixed={seleccion ? 2 : 1}>
            <table className={styles.table} aria-label={ariaLabel}>
              <thead>
                <tr>
                  {seleccion && (
                    <th scope="col" className={styles.check}>
                      <input
                        type="checkbox"
                        aria-label="Seleccionar todas las de la página"
                        checked={Boolean(todasMarcadas)}
                        onChange={() => seleccion.onToggleTodas(idsPagina, !todasMarcadas)}
                      />
                    </th>
                  )}
                  <th scope="col">Producto TN</th>
                  <th scope="col">Publicado</th>
                  <th scope="col" className={styles.num}>
                    Precio TN
                  </th>
                  <th scope="col">Ítem elegido</th>
                  <th scope="col">GBP</th>
                  <th scope="col">Nuestro SKU</th>
                  <th scope="col">Candidatos EAN</th>
                  <th scope="col">Estado</th>
                  {columnasExtra.map((col) => (
                    <th key={col.id} scope="col" className={col.num ? styles.num : undefined}>
                      {col.titulo}
                    </th>
                  ))}
                  <th scope="col" className={styles.acciones}>
                    <span className={styles.srOnly}>Acciones</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {renderGrupo
                  ? grupos.map((grupo) => (
                      <Fragment key={`grupo-${grupo.tnProductId}`}>
                        <tr className={styles.filaGrupo}>
                          <th scope="row" colSpan={columnas - 1}>
                            {grupo.nombre} · Producto {grupo.tnProductId} · {grupo.filas.length}{' '}
                            {grupo.filas.length === 1 ? 'variante' : 'variantes'}
                          </th>
                          <td className={styles.acciones}>{renderGrupo(grupo)}</td>
                        </tr>
                        {grupo.filas.map(renderFila)}
                      </Fragment>
                    ))
                  : filas.map(renderFila)}
              </tbody>
            </table>
          </PhoneTable>
        )}
        {lectura.total > 0 && (
          <Pagination
            total={lectura.total}
            offset={offset}
            pageSize={pageSize}
            pageSizeOptions={PAGE_SIZES}
            onOffsetChange={setOffset}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setOffset(0);
            }}
            summary={
              <span>
                mostrando {offset + 1}-{Math.min(offset + pageSize, lectura.total)} de {lectura.total.toLocaleString('es-AR')}{' '}
                variantes
              </span>
            }
          />
        )}
      </section>
    </>
  );
}
