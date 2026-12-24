import { useEffect, useState } from 'react';
import ModalTesla from '../ModalTesla';
import { pedidosAPI } from './pedidosApi';
import {
  AREA,
  CAMPO,
  COMPARACION,
  ESTADO_SOMBRA,
  FORMA_PAGO,
  MOTIVO_REVISION,
  NOTA_ESPERADA,
  resultadoCampo,
  textoAccion,
  valorTexto,
} from './pedidosFormat';
import { formatFecha, mensajeError } from './vinculacionesFormat';
import PhoneTable from '../kit/PhoneTable';
import styles from './Pedidos.module.css';

const ladoDe = (campo, valor) => {
  const texto = valorTexto(campo, valor);
  return Array.isArray(texto) ? (
    <ul className={styles.lista}>
      {texto.map((linea, indice) => (
        <li key={`${indice}-${linea}`}>{linea}</li>
      ))}
    </ul>
  ) : (
    texto
  );
};

function Campos({ comparacion }) {
  const campos = Object.entries(comparacion?.fields ?? {});
  if (campos.length === 0) return <p className={styles.nota}>Todavía no hay un pedido de GBP para comparar.</p>;
  return (
    <PhoneTable>
      <table className={styles.tablaCampos} aria-label="Comparación campo por campo">
        <thead>
          <tr>
            <th scope="col">Campo</th>
            <th scope="col">Pricing mandaría</th>
            <th scope="col">GBP creó</th>
            <th scope="col">Resultado</th>
          </tr>
        </thead>
        <tbody>
          {campos.map(([nombre, entrada]) => {
            const { clave, texto } = resultadoCampo(entrada);
            return (
              <tr key={nombre}>
                <th scope="row">{CAMPO[nombre] ?? nombre}</th>
                <td>{ladoDe(nombre, entrada.ours)}</td>
                <td>{ladoDe(nombre, entrada.gbp)}</td>
                <td>
                  <span className={`${styles.resultado} ${styles[clave]}`}>{texto}</span>
                  {clave === 'esperada' && NOTA_ESPERADA[nombre] && <span className={styles.secundario}>{NOTA_ESPERADA[nombre]}</span>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </PhoneTable>
  );
}

const SI_NO = { true: 'Sí', false: 'No' };

/** One order of the shadow: why it needs a person, the GBP order we would send against the one GBP created, and what we would do next. */
export default function PedidoDetalle({ pedido, onClose }) {
  const [lectura, setLectura] = useState({ estado: 'cargando', datos: null });

  useEffect(() => {
    let activo = true;
    pedidosAPI
      .detalle(pedido.tn_order_id)
      .then(({ data }) => activo && setLectura({ estado: 'listo', datos: data }))
      .catch((err) => activo && setLectura({ estado: 'error', mensaje: mensajeError(err, 'No se pudo cargar el pedido.') }));
    return () => {
      activo = false;
    };
  }, [pedido.tn_order_id]);

  const { datos } = lectura;
  const contexto = datos?.comparison?.context ?? {};
  return (
    <ModalTesla
      isOpen
      onClose={onClose}
      title={`Pedido ${pedido.number ?? pedido.tn_order_id}`}
      subtitle={`Tienda Nube ${pedido.tn_order_id} · ${ESTADO_SOMBRA[pedido.state] ?? pedido.state}`}
      size="lg"
      footer={
        <button type="button" className="btn-tesla outline sm" onClick={onClose}>
          Cerrar
        </button>
      }
    >
      {lectura.estado === 'cargando' && <p className={styles.nota}>Cargando pedido…</p>}
      {lectura.estado === 'error' && <p className={styles.errorTexto}>{lectura.mensaje}</p>}
      {datos && (
        <div className={styles.detalle}>
          <p className={styles.resumenLinea}>
            {COMPARACION[datos.comparison_status] ?? datos.comparison_status}
            {datos.payment_kind && ` · ${FORMA_PAGO[datos.payment_kind] ?? datos.payment_kind}`}
            {datos.target_ssos_id && ` · ${AREA[datos.target_ssos_id]} (${datos.target_ssos_id})`}
          </p>
          {datos.review_reasons.length > 0 && (
            <ul className={styles.lista} aria-label="Motivos de revisión">
              {datos.review_reasons.map((motivo) => (
                <li key={motivo}>{MOTIVO_REVISION[motivo] ?? motivo}</li>
              ))}
            </ul>
          )}
          {datos.would_actions.length > 0 && (
            <div>
              <h3 className={styles.subtitulo}>Qué haría Pricing después (no se envía nada)</h3>
              <ul className={styles.lista}>
                {datos.would_actions.map((accion) => (
                  <li key={accion.action}>{textoAccion(accion)}</li>
                ))}
              </ul>
            </div>
          )}
          <Campos comparacion={datos.comparison} />
          {contexto.gbp_created_at && (
            <p className={styles.secundario}>
              GBP lo creó el {formatFecha(contexto.gbp_created_at)}
              {contexto.paid_before_gbp_created != null &&
                ` · Estaba pagado en ese momento: ${SI_NO[contexto.paid_before_gbp_created]}`}
            </p>
          )}
        </div>
      )}
    </ModalTesla>
  );
}
