/**
 * FacturaItems — "Ítems de la factura" under a tactical's invoice line (sell in factura items, design §3 UI flow,
 * mock `handoffs/sell-in-factura-items-mock.png`): the operation's invoiced lines (or its OC lines before the invoice),
 * each with the line's value, its own value ("propio"), its group's or "Sin descuento"; ticking rows to "Agrupar…",
 * "Poner valor…", "Sin descuento" or "Usar el de la línea"; collapsible group rows whose value can be edited; the
 * "Ítem nuevo sin cargar" and "Sin % para costo SI" flags; and the "Total sell in de la factura (neto sin IVA)" preview. The list lives on the
 * operation (`operacion.lista`, `facturaItems.js`) and goes out with the line (`grupos` / `items`). On a per-unit line
 * with no amount of its own each row has its amount to type; the ones left empty get no discount.
 * `onGrillas`, a state setter of the page, gets the rows shown: its notice before saving names the empty ones.
 */
import { ChevronDown, ChevronRight } from 'lucide-react';
import { useEffect, useState } from 'react';
import { sellInAPI } from '../../services/sellInAPI';
import {
  LISTA_VACIA,
  repartosFactura,
  agrupar,
  cambiarGrupo,
  cambiarValorItem,
  escribirMonto,
  decimal,
  dinero2,
  estadoDe,
  ponerValor,
  previsualizar,
  problemaDelGrupo,
  problemaDelValor,
  resumenDe,
  sinDescuento,
  textoValor,
  usarLinea,
  SIN_NETO,
  SIN_TIPO_DE_CAMBIO,
  tieneAlgunMonto,
} from './facturaItems';
import { claveDeGrilla, sinMontoPropio } from './tacticalLineas';
import Seg from './Seg';
import styles from './FacturaItems.module.css';

const UNIDADES_GRUPO = [
  { value: 'por_unidad', label: 'por unidad' },
  { value: 'porcentaje', label: '%' },
  { value: 'monto_total', label: 'monto total' },
];
const UNIDADES_ITEM = UNIDADES_GRUPO.slice(0, 2);

/** A preview amount that cannot be computed yet ('sin tipo de cambio' / 'sin neto'), shown as such, never as 0. */
const pendiente = (m) => typeof m === 'string';
const FALTA = {
  [SIN_TIPO_DE_CAMBIO]: 'Sin tipo de cambio: se calcula cuando la operación lo tenga',
  [SIN_NETO]: 'Sin neto: se calcula cuando la factura lo tenga',
};
const etiquetaReparto = (valor) => repartosFactura().find((r) => r.value === valor)?.label;

/** The operation's lines for the grid, read again when its invoice pick changes. */
function useFacturado(operacion) {
  const facturas = operacion.facturasCt ?? [];
  const clave = `${operacion.id}|${facturas.join(',')}|${operacion.bonoId ?? ''}`;
  const [estado, setEstado] = useState({ clave: null, datos: null, error: false });
  useEffect(() => {
    let activo = true;
    const [id, cts, bonoId] = clave.split('|');
    sellInAPI
      .facturado(Number(id), { facturas: cts ? cts.split(',').map(Number) : [], bonoId: bonoId ? Number(bonoId) : null })
      .then(({ data }) => activo && setEstado({ clave, datos: data, error: false }))
      .catch(() => activo && setEstado({ clave, datos: null, error: true }));
    return () => {
      activo = false;
    };
  }, [clave]);
  return estado.clave === clave ? estado : { clave, datos: null, error: false };
}

function NuevoGrupo({ lista, moneda, tipoInicial, onAgrupar, onCancelar }) {
  const [grupo, setGrupo] = useState({ nombre: '', tipo: tipoInicial, valor: '', reparto: '' });
  const [error, setError] = useState(null);
  const cambiar = (cambios) => setGrupo((g) => ({ ...g, ...cambios }));
  const confirmar = () => {
    const problema = problemaDelGrupo(lista, grupo);
    if (problema) setError(problema);
    else onAgrupar(grupo);
  };
  return (
    <div className={styles.panel} role="group" aria-label="Agrupar ítems">
      <input
        className={styles.textoInput}
        aria-label="Nombre del grupo"
        placeholder="Nombre del grupo"
        maxLength={60}
        value={grupo.nombre}
        onChange={(e) => cambiar({ nombre: e.target.value })}
      />
      {grupo.tipo !== 'porcentaje' && <span className={styles.moneda}>{moneda}</span>}
      <input
        className={styles.valorInput}
        inputMode="decimal"
        aria-label="Valor del grupo nuevo"
        placeholder="—"
        value={grupo.valor}
        onChange={(e) => cambiar({ valor: e.target.value })}
      />
      <Seg
        size="xxs"
        label="Unidad del grupo nuevo"
        options={UNIDADES_GRUPO}
        value={grupo.tipo}
        onChange={(tipo) => cambiar({ tipo, reparto: tipo === 'monto_total' ? grupo.reparto : '' })}
      />
      {grupo.tipo === 'monto_total' && (
        <select
          className={styles.criterioSelect}
          aria-label="Reparto del grupo nuevo"
          value={grupo.reparto}
          onChange={(e) => cambiar({ reparto: e.target.value })}
        >
          <option value="">Elegí cómo repartir</option>
          {repartosFactura().map((r) => (
            <option key={r.value} value={r.value}>
              {r.label}
            </option>
          ))}
        </select>
      )}
      <button type="button" className={styles.primario} onClick={confirmar}>
        Agrupar
      </button>
      <button type="button" className={styles.accion} onClick={onCancelar}>
        Cancelar
      </button>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

function ValorPropio({ moneda, tipoInicial, onAplicar, onCancelar }) {
  const [tipo, setTipo] = useState(tipoInicial);
  const [valor, setValor] = useState('');
  const [error, setError] = useState(null);
  const confirmar = () => {
    const problema = problemaDelValor(tipo, valor);
    if (problema) setError(problema);
    else onAplicar(tipo, valor);
  };
  return (
    <div className={styles.panel} role="group" aria-label="Poner valor">
      {tipo === 'por_unidad' && <span className={styles.moneda}>{moneda}</span>}
      <input
        className={styles.valorInput}
        inputMode="decimal"
        aria-label="Valor propio"
        placeholder="—"
        value={valor}
        onChange={(e) => setValor(e.target.value)}
      />
      <Seg size="xxs" label="Unidad del valor propio" options={UNIDADES_ITEM} value={tipo} onChange={setTipo} />
      <button type="button" className={styles.primario} onClick={confirmar}>
        Aplicar
      </button>
      <button type="button" className={styles.accion} onClick={onCancelar}>
        Cancelar
      </button>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

/** The amount of a row on a per-unit line with none of its own; one input while it is empty, new or typed. */
function MontoDelProducto({ estado, moneda, fila, onMonto }) {
  return (
    <span className={`${styles.propio} ${styles.conCodigo}`} data-codigo={fila.codigo}>
      {estado.tipo === 'sin_cargar' && <span className={styles.flag}>Ítem nuevo sin cargar</span>}
      <span className={styles.moneda}>{moneda}</span>
      <input
        className={styles.valorInput}
        inputMode="decimal"
        placeholder="—"
        aria-label={`Monto por unidad de ${fila.codigo}`}
        value={estado.tipo === 'por_unidad' ? estado.valor : ''}
        onChange={(e) => onMonto(e.target.value)}
      />
      <span>por unidad</span>
    </span>
  );
}

function Descuento({ estado, grupo, linea, moneda, fila, onValor, onMonto }) {
  if (sinMontoPropio(linea) && ['linea', 'sin_cargar', 'por_unidad'].includes(estado.tipo)) {
    return <MontoDelProducto estado={estado} moneda={moneda} fila={fila} onMonto={onMonto} />;
  }
  if (estado.tipo === 'sin_cargar') return <span className={styles.flag}>Ítem nuevo sin cargar</span>;
  if (estado.tipo === 'sin') return <span className={styles.sin}>Sin descuento</span>;
  if (estado.tipo === 'linea') return <span className={styles.heredado}>{`${textoValor(linea.modo, linea.monto, moneda)} (línea)`}</span>;
  if (estado.tipo === 'grupo') {
    if (!grupo || grupo.tipo === 'monto_total') return <span className={styles.heredado}>parte del grupo</span>;
    return <span className={styles.heredado}>{`${textoValor(grupo.tipo, grupo.valor, moneda)} del grupo`}</span>;
  }
  return (
    <span className={styles.propio}>
      {estado.tipo === 'por_unidad' && <span className={styles.moneda}>{moneda}</span>}
      <input
        className={styles.valorInput}
        inputMode="decimal"
        aria-label={`Valor propio de ${fila.codigo}`}
        value={estado.valor}
        onChange={(e) => onValor(e.target.value)}
      />
      <span>{estado.tipo === 'porcentaje' ? '%' : 'por unidad'}</span>
      <span className={styles.tag}>propio</span>
    </span>
  );
}

export default function FacturaItems({ operacion, linea, moneda, onCambiar, onGrillas }) {
  const { datos, error } = useFacturado(operacion);
  const clave = claveDeGrilla(linea, operacion);
  useEffect(() => {
    onGrillas?.((grillas) => ({ ...grillas, [clave]: datos && { filas: datos.items ?? [], facturado: datos.facturado } }));
  }, [onGrillas, clave, datos]);
  const [elegidos, setElegidos] = useState([]);
  const [panel, setPanel] = useState(null); // 'agrupar' | 'valor' | null
  const [plegados, setPlegados] = useState([]);
  const lista = operacion.lista ?? LISTA_VACIA;

  if (error) return <div className={styles.aviso}>No se pudieron cargar los ítems de la factura.</div>;
  if (!datos) return <div className={styles.aviso}>Cargando los ítems de la factura…</div>;
  const filas = datos.items ?? [];
  if (!filas.length) return <div className={styles.aviso}>La operación no tiene ítems facturados ni en la orden de compra.</div>;

  const sinMonto = sinMontoPropio(linea);
  const tipoInicial = sinMonto ? 'por_unidad' : 'porcentaje';
  const vista = previsualizar({ datos, lista, linea, moneda });
  const ids = elegidos.filter((id) => filas.some((f) => f.item_id === id));
  const aplicar = (nueva) => {
    onCambiar(nueva);
    setElegidos([]);
    setPanel(null);
  };
  const alternar = (id) => setElegidos((e) => (e.includes(id) ? e.filter((x) => x !== id) : [...e, id]));
  const grupos = Object.fromEntries(lista.grupos.map((g) => [g.nombre, g]));
  const estados = Object.fromEntries(filas.map((f) => [f.item_id, estadoDe(lista, f, datos.facturado)]));
  const sueltas = filas.filter((f) => estados[f.item_id].tipo !== 'grupo' || !grupos[estados[f.item_id].grupo]);
  const monedaFila = (f) => f.moneda ?? datos.moneda;

  const filaDeItem = (f) => {
    const estado = estados[f.item_id];
    const monto = vista?.porItem[f.item_id];
    return (
      <tr key={f.item_id} className={estado.tipo === 'sin' ? styles.apagada : undefined}>
        <td>
          <input
            type="checkbox"
            aria-label={`Elegir ${f.codigo}`}
            checked={ids.includes(f.item_id)}
            onChange={() => alternar(f.item_id)}
          />
        </td>
        <td>
          {f.descripcion} <span className={styles.codigo}>{f.codigo}</span>
        </td>
        <td>{f.categoria ?? '—'}</td>
        <td className={styles.num}>{f.cantidad.toLocaleString('es-AR')}</td>
        <td className={styles.num}>{f.precio_unit != null ? dinero2(monedaFila(f), Number(f.precio_unit)) : '—'}</td>
        <td className={styles.num}>{f.neto != null ? decimal(f.neto) : '—'}</td>
        <td className={styles.descuento}>
          {f.sin_porcentaje && (
            <span
              className={styles.flag}
              title="El sell in de este ítem no tiene porcentaje para el costo SI (sin costo, o 1000 % o más): revisalo."
            >
              Sin % para costo SI
            </span>
          )}{' '}
          <Descuento
            estado={estado}
            grupo={grupos[estado.grupo]}
            linea={linea}
            moneda={moneda}
            fila={f}
            onValor={(valor) => onCambiar(cambiarValorItem(lista, f.item_id, valor))}
            onMonto={(valor) => onCambiar(escribirMonto(lista, filas, f.item_id, valor))}
          />
        </td>
        <td className={styles.num}>{pendiente(monto) ? monto : monto ? decimal(monto) : '—'}</td>
      </tr>
    );
  };

  return (
    <div className={styles.items} role="region" aria-label="Ítems de la factura">
      <div className={styles.barra}>
        <span className={styles.titulo}>
          {`Ítems de la factura · ${resumenDe(lista, filas, datos.facturado, linea)}`}
          {!datos.facturado && <span className={styles.help}> · según la orden de compra, sin factura todavía</span>}
        </span>
        {ids.length > 0 && <span className={styles.contador}>{`${ids.length} ${ids.length === 1 ? 'seleccionado' : 'seleccionados'}`}</span>}
        <button type="button" className={styles.accion} disabled={!ids.length} onClick={() => setPanel('agrupar')}>
          Agrupar…
        </button>
        <button type="button" className={styles.accion} disabled={!ids.length} onClick={() => setPanel('valor')}>
          Poner valor…
        </button>
        <button type="button" className={styles.accion} disabled={!ids.length} onClick={() => aplicar(sinDescuento(lista, filas, ids))}>
          Sin descuento
        </button>
        {!sinMonto && (
          <button type="button" className={styles.accion} disabled={!ids.length} onClick={() => aplicar(usarLinea(lista, filas, ids))}>
            Usar el de la línea
          </button>
        )}
      </div>
      {sinMonto && (
        <p className={styles.help}>
          {tieneAlgunMonto(lista)
            ? 'Un producto sin monto no recibe descuento.'
            : 'Ningún producto tiene monto todavía: cargá al menos uno para poder guardar la línea.'}
        </p>
      )}
      {panel === 'agrupar' && ids.length > 0 && (
        <NuevoGrupo
          lista={lista}
          moneda={moneda}
          tipoInicial={tipoInicial}
          onAgrupar={(grupo) => aplicar(agrupar(lista, filas, ids, grupo))}
          onCancelar={() => setPanel(null)}
        />
      )}
      {panel === 'valor' && ids.length > 0 && (
        <ValorPropio
          moneda={moneda}
          tipoInicial={tipoInicial}
          onAplicar={(tipo, valor) => aplicar(ponerValor(lista, filas, ids, tipo, valor))}
          onCancelar={() => setPanel(null)}
        />
      )}
      <div className={styles.scroll}>
        <table className={styles.tabla}>
          <thead>
            <tr>
              <th aria-label="Elegir" />
              <th>Producto</th>
              <th>Categoría</th>
              <th className={styles.num}>Cant.</th>
              <th className={styles.num}>Precio unit.</th>
              <th className={styles.num}>Neto facturado</th>
              <th className={styles.num}>Descuento</th>
              <th className={styles.num}>Sell in</th>
            </tr>
          </thead>
          <tbody>
            {lista.grupos.map((g) => {
              const miembros = filas.filter((f) => estados[f.item_id].tipo === 'grupo' && estados[f.item_id].grupo === g.nombre);
              const plegado = plegados.includes(g.nombre);
              const cambiar = (cambios) => onCambiar(cambiarGrupo(lista, g.nombre, cambios));
              return [
                <tr key={`grupo-${g.nombre}`} className={styles.grupo}>
                  <td>
                    <button
                      type="button"
                      className={styles.plegar}
                      aria-expanded={!plegado}
                      aria-label={`${plegado ? 'Desplegar' : 'Plegar'} grupo ${g.nombre}`}
                      onClick={() =>
                        setPlegados((p) => (plegado ? p.filter((x) => x !== g.nombre) : [...p, g.nombre]))
                      }
                    >
                      {plegado ? <ChevronRight size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
                    </button>
                  </td>
                  <td colSpan={5} className={styles.grupoNombre}>
                    {`Grupo «${g.nombre}» · ${miembros.length} ${miembros.length === 1 ? 'ítem' : 'ítems'}`}
                    {g.tipo === 'monto_total' && etiquetaReparto(g.reparto) ? ` · ${etiquetaReparto(g.reparto)}` : ''}
                  </td>
                  <td className={styles.descuento}>
                    <span className={styles.propio}>
                      {g.tipo !== 'porcentaje' && <span className={styles.moneda}>{moneda}</span>}
                      <input
                        className={styles.valorInput}
                        inputMode="decimal"
                        aria-label={`Valor del grupo ${g.nombre}`}
                        value={g.valor}
                        onChange={(e) => cambiar({ valor: e.target.value })}
                      />
                      <Seg
                        size="xxs"
                        label={`Unidad del grupo ${g.nombre}`}
                        options={UNIDADES_GRUPO}
                        value={g.tipo}
                        onChange={(tipo) => cambiar({ tipo, reparto: tipo === 'monto_total' ? g.reparto : '' })}
                      />
                      {g.tipo === 'monto_total' && (
                        <select
                          className={styles.criterioSelect}
                          aria-label={`Reparto del grupo ${g.nombre}`}
                          value={g.reparto}
                          onChange={(e) => cambiar({ reparto: e.target.value })}
                        >
                          <option value="">Elegí cómo repartir</option>
                          {repartosFactura().map((r) => (
                            <option key={r.value} value={r.value}>
                              {r.label}
                            </option>
                          ))}
                        </select>
                      )}
                    </span>
                  </td>
                  <td className={`${styles.num} ${styles.fuerte}`}>
                    {!vista ? '—' : pendiente(vista.porGrupo[g.nombre]) ? vista.porGrupo[g.nombre] : dinero2(vista.moneda, vista.porGrupo[g.nombre] ?? 0)}
                  </td>
                </tr>,
                ...(plegado ? [] : miembros.map(filaDeItem)),
              ];
            })}
            {sueltas.map(filaDeItem)}
          </tbody>
          <tfoot>
            <tr>
              <td colSpan={6}>Total sell in de la factura (neto sin IVA)</td>
              <td colSpan={2} className={`${styles.num} ${styles.fuerte}`}>
                {!vista
                  ? 'Se calcula cuando ingrese la factura'
                  : vista.falta
                    ? FALTA[vista.falta]
                    : `${dinero2(vista.moneda, vista.total)}${vista.porcentaje != null ? ` · ${decimal(vista.porcentaje)} % del neto` : ''}`}
              </td>
            </tr>
          </tfoot>
        </table>
      </div>
      <p className={styles.help}>
        Un ítem que aparezca en una factura posterior queda sin descuento y marcado «Ítem nuevo sin cargar» hasta que
        alguien le ponga un valor. Cambiar cualquier valor vuelve el tactical a «pendiente de aprobación».
      </p>
    </div>
  );
}
