import { useEffect, useState } from 'react';
import { FolderInput, Link2, MailCheck, MailOpen, Trash2, X } from 'lucide-react';
import api from '../../services/api';
import { errorApi } from './errorApi';
import SinClaveOdoo from '../clientes/SinClaveOdoo';
import { sinClaveDe } from '../clientes/claveOdoo';
import styles from './AccionesMasivas.module.css';

const PARA_SIEMPRE = /para siempre/i;
const mails = (n) => `${n} ${n === 1 ? 'mail' : 'mails'}`;

/**
 * Mail bulk actions (handoffs/mail-acciones-masivas-tarea.md S1-S2) on the selected mail: read / unread for anyone who
 * sees it; delete and move for who can send (owner: "si puede escribir puede borrar, pero queda un log con lo
 * borrado"); link to one customer with the contact permission. Moving needs the selection to be of one mailbox.
 * `onAntes(url, cuerpo)` runs before the request and returns `terminar(ok)`, called when it answers (the unread circles).
 * `onHecho(resultado)` gets `{ok, fallidos}` so the inbox reloads and keeps only what failed selected;
 * `onQuitados(ids)` gets the mail deleted, gone from the list; moved mail stays in Pricing, in its new folder.
 *
 * In the list grouped by conversation the texts say of how many `conversaciones` the mail is (null: not known), and
 * moving always leaves our own `enviados` in Enviados: elsewhere they would become received mail. Linking there shows
 * the addresses first, to choose: a conversation brings mail the user has not seen.
 */
export default function AccionesMasivas({
  ids,
  agrupado = false,
  conversaciones = null,
  enviados = 0,
  buzonUnico,
  puedeEscribir,
  puedeVincular,
  onAntes,
  onHecho,
  onQuitados,
  onLimpiar,
}) {
  const [ocupado, setOcupado] = useState(false);
  const [confirmar, setConfirmar] = useState(null); // null | 'borrar' | {paraSiempre: ids, motivos}
  const [moviendo, setMoviendo] = useState(false);
  const [vinculando, setVinculando] = useState(false);
  const [aviso, setAviso] = useState(null);
  const [clave, setClave] = useState(null); // refused: no Odoo key of their own
  const deConversaciones = conversaciones ? ` de ${conversaciones} ${conversaciones === 1 ? 'conversación' : 'conversaciones'}` : '';
  const quedan = agrupado ? enviados : 0;
  const motivoSinMover = (() => {
    if (!buzonUnico) return 'Elegí un solo buzón para mover';
    return quedan === ids.length ? 'Los mails que mandamos nosotros quedan en Enviados' : undefined;
  })();

  const correr = async (url, cuerpo) => {
    setOcupado(true);
    setAviso(null);
    setClave(null);
    const terminar = onAntes?.(url, cuerpo);
    let ok = false;
    try {
      const { data } = await api.post(url, cuerpo);
      ok = true;
      const fallidos = data.fallidos || [];
      if (fallidos.length) {
        const errores = [...new Set(fallidos.map((f) => f.error))].join(' · ');
        setAviso(`${fallidos.length} no se pudo: ${errores}`);
      }
      onHecho(data);
      if (url.endsWith('/borrar') && data.ok?.length) onQuitados?.(data.ok);
      return data;
    } catch (e) {
      const falta = sinClaveDe(e);
      if (falta) setClave(falta);
      else setAviso(errorApi(e, 'No se pudo hacer la acción'));
      return null;
    } finally {
      terminar?.(ok);
      setOcupado(false);
    }
  };

  const borrar = async () => {
    setConfirmar(null);
    const data = await correr('/mail/acciones/borrar', { ids });
    // In the Trash, or a mailbox with no Trash: gone for good, so the server asks a second confirmation, saying why.
    const definitivos = (data?.fallidos || []).filter((f) => PARA_SIEMPRE.test(f.error));
    if (definitivos.length)
      setConfirmar({
        paraSiempre: definitivos.map((f) => f.id),
        motivos: [...new Set(definitivos.map((f) => f.error.split(':')[0]))].join(' · '),
      });
  };

  const borrarParaSiempre = (aBorrar) => {
    setConfirmar(null);
    correr('/mail/acciones/borrar', { ids: aBorrar, para_siempre: true });
  };

  return (
    <div className={styles.barra} role="toolbar" aria-label="Acciones sobre los seleccionados">
      <span className={styles.cuenta}>
        {agrupado ? `${mails(ids.length)}${deConversaciones}` : `${ids.length} ${ids.length === 1 ? 'seleccionado' : 'seleccionados'}`}
      </span>
      <button type="button" className={styles.boton} disabled={ocupado} onClick={() => correr('/mail/acciones/leido', { ids, leido: true })}>
        <MailCheck size={14} aria-hidden="true" /> Marcar leído
      </button>
      <button type="button" className={styles.boton} disabled={ocupado} onClick={() => correr('/mail/acciones/leido', { ids, leido: false })}>
        <MailOpen size={14} aria-hidden="true" /> Marcar no leído
      </button>
      {puedeEscribir && (
        <button
          type="button"
          className={styles.boton}
          disabled={ocupado || Boolean(motivoSinMover)}
          title={motivoSinMover}
          onClick={() => setMoviendo((v) => !v)}
        >
          <FolderInput size={14} aria-hidden="true" /> Mover
        </button>
      )}
      {puedeVincular && (
        <button type="button" className={styles.boton} disabled={ocupado} onClick={() => setVinculando((v) => !v)}>
          <Link2 size={14} aria-hidden="true" /> Vincular a cliente
        </button>
      )}
      {puedeEscribir && (
        <button type="button" className={`${styles.boton} ${styles.peligro}`} disabled={ocupado} onClick={() => setConfirmar('borrar')}>
          <Trash2 size={14} aria-hidden="true" /> Borrar
        </button>
      )}
      <button type="button" className={styles.cerrar} aria-label="Cancelar selección" onClick={onLimpiar}>
        <X size={14} aria-hidden="true" />
      </button>

      {moviendo && !motivoSinMover && (
        <Mover
          buzonId={buzonUnico}
          cantidad={ids.length - quedan}
          quedan={quedan}
          deConversaciones={deConversaciones}
          ocupado={ocupado}
          onMover={(carpeta) => {
            setMoviendo(false);
            correr('/mail/acciones/mover', { ids, carpeta, ...(agrupado && { dejar_enviados: true }) });
          }}
        />
      )}
      {vinculando && agrupado && (
        <VincularDirecciones
          key={ids.join()}
          ids={ids}
          ocupado={ocupado}
          onVincular={(cliente, direcciones) => {
            setVinculando(false);
            correr('/mail/acciones/vincular', { ids, cliente_cust_id: cliente.id, direcciones });
          }}
        />
      )}
      {vinculando && !agrupado && (
        <Vincular
          onElegir={(cliente) => {
            setVinculando(false);
            correr('/mail/acciones/vincular', { ids, cliente_cust_id: cliente.id });
          }}
        />
      )}

      {confirmar === 'borrar' && (
        <div className={styles.dialogo} role="alertdialog" aria-label="Confirmar borrado">
          <p>
            ¿Borrar {mails(ids.length) + deConversaciones}? Van a la Papelera del servidor de mail y queda registro de lo borrado (quién, cuándo
            y qué mail).{quedan > 0 && ` Incluye ${quedan} que mandamos nosotros.`}
          </p>
          <div className={styles.dialogoBotones}>
            <button type="button" className={styles.boton} onClick={() => setConfirmar(null)}>
              Cancelar
            </button>
            <button type="button" className={`${styles.boton} ${styles.peligroLleno}`} onClick={borrar}>
              Borrar {mails(ids.length)}
            </button>
          </div>
        </div>
      )}
      {confirmar?.paraSiempre && (
        <div className={styles.dialogo} role="alertdialog" aria-label="Confirmar borrado para siempre">
          <p>
            {confirmar.motivos}: {mails(confirmar.paraSiempre.length)} se{' '}
            {confirmar.paraSiempre.length === 1 ? 'borra' : 'borran'} para siempre del servidor. Queda registro de lo
            borrado.
          </p>
          <div className={styles.dialogoBotones}>
            <button type="button" className={styles.boton} onClick={() => setConfirmar(null)}>
              Cancelar
            </button>
            <button
              type="button"
              className={`${styles.boton} ${styles.peligroLleno}`}
              onClick={() => borrarParaSiempre(confirmar.paraSiempre)}
            >
              Borrar para siempre
            </button>
          </div>
        </div>
      )}
      {clave && <SinClaveOdoo clave={clave} />}
      {aviso && (
        <p className={styles.aviso} role="alert">
          {aviso}
        </p>
      )}
    </div>
  );
}

function Mover({ buzonId, cantidad, quedan, deConversaciones, ocupado, onMover }) {
  const [carpetas, setCarpetas] = useState(null);
  const [destino, setDestino] = useState('');
  const [error, setError] = useState(null);
  useEffect(() => {
    api
      .get(`/mail/buzones/${buzonId}/carpetas`)
      .then(({ data }) => setCarpetas(data.filter((c) => c.destino))) // every folder but the Trash: Delete goes there
      .catch((e) => setError(errorApi(e, 'No se pudieron leer las carpetas')));
  }, [buzonId]);
  if (error) return <p className={styles.aviso}>{error}</p>;
  if (!carpetas) return <p className={styles.nota}>Leyendo las carpetas…</p>;
  return (
    <div className={styles.panel}>
      <select aria-label="Carpeta de destino" className={styles.select} value={destino} onChange={(e) => setDestino(e.target.value)}>
        <option value="">Elegí la carpeta</option>
        {carpetas.map((c) => (
          <option key={c.nombre} value={c.nombre}>
            {c.nombre}
          </option>
        ))}
      </select>
      <button type="button" className={styles.boton} disabled={!destino || ocupado} onClick={() => onMover(destino)}>
        Mover {mails(cantidad)}
      </button>
      {quedan > 0 && (
        <p className={styles.nota}>
          Se {cantidad === 1 ? 'mueve' : 'mueven'} {mails(cantidad)}
          {deConversaciones}.{' '}
          {quedan === 1 ? 'El que mandamos nosotros queda' : `Los ${quedan} que mandamos nosotros quedan`} en Enviados.
        </p>
      )}
    </div>
  );
}

/** A conversation's addresses, the suggested ones ticked: nothing is linked without being seen and confirmed here. */
function VincularDirecciones({ ids, ocupado, onVincular }) {
  const [direcciones, setDirecciones] = useState(null);
  const [elegidas, setElegidas] = useState(new Set());
  const [cliente, setCliente] = useState(null);
  const [error, setError] = useState(null);
  const pedido = ids.join();
  useEffect(() => {
    let vigente = true;
    api
      .post('/mail/acciones/direcciones', { ids: pedido.split(',').map(Number) })
      .then(({ data }) => {
        if (!vigente) return;
        setDirecciones(data);
        setElegidas(new Set(data.filter((d) => d.sugerida).map((d) => d.direccion)));
      })
      .catch((e) => vigente && setError(errorApi(e, 'No se pudieron leer las direcciones')));
    return () => {
      vigente = false;
    };
  }, [pedido]);
  const alternar = (direccion) =>
    setElegidas((antes) => {
      const nuevas = new Set(antes);
      if (!nuevas.delete(direccion)) nuevas.add(direccion);
      return nuevas;
    });
  if (error) return <p className={styles.aviso}>{error}</p>;
  if (!direcciones) return <p className={styles.nota}>Leyendo las direcciones…</p>;
  if (!direcciones.length) return <p className={styles.nota}>Estos mails no tienen direcciones para vincular.</p>;
  const n = elegidas.size;
  return (
    <div className={styles.vincular}>
      <fieldset className={styles.direcciones}>
        <legend>Direcciones a vincular</legend>
        {direcciones.map((d) => (
          <label key={d.direccion} className={styles.direccion}>
            <input
              type="checkbox"
              checked={elegidas.has(d.direccion)}
              disabled={d.propia || ocupado}
              onChange={() => alternar(d.direccion)}
            />
            <span>
              {d.nombre ? `${d.nombre} <${d.direccion}>` : d.direccion}{' '}
              <span className={styles.nota}>
                {mails(d.mails)}
                {d.propia && ' · buzón nuestro'}
                {d.vinculo && ` · ya vinculada a ${d.vinculo.nombre || `#${d.vinculo.id}`}`}
              </span>
            </span>
          </label>
        ))}
      </fieldset>
      <Vincular onElegir={setCliente} />
      <button type="button" className={styles.boton} disabled={!n || !cliente || ocupado} onClick={() => onVincular(cliente, [...elegidas])}>
        Vincular {n} {n === 1 ? 'dirección' : 'direcciones'}
        {cliente && ` a ${cliente.nombre || `#${cliente.id}`}`}
      </button>
    </div>
  );
}

function Vincular({ onElegir }) {
  const [q, setQ] = useState('');
  const [opciones, setOpciones] = useState([]);
  useEffect(() => {
    if (q.trim().length < 2) return undefined;
    const t = setTimeout(() => {
      api
        .get('/mail/vincular/clientes', { params: { q: q.trim() } })
        .then(({ data }) => setOpciones(data || []))
        .catch(() => setOpciones([]));
    }, 250);
    return () => clearTimeout(t);
  }, [q]);
  const visibles = q.trim().length < 2 ? [] : opciones; // a shorter search shows no stale results
  return (
    <div className={styles.panel}>
      <input aria-label="Buscar cliente" className={styles.input} placeholder="Nombre del cliente" value={q} onChange={(e) => setQ(e.target.value)} />
      {visibles.map((o) => (
        <button
          key={o.id}
          type="button"
          className={styles.opcion}
          onClick={() => {
            onElegir(o);
            setQ(''); // the results go, so what confirms it is in view
          }}
        >
          {o.nombre || `#${o.id}`}
        </button>
      ))}
    </div>
  );
}
