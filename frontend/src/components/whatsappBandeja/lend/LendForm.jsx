import { useEffect, useState } from 'react';
import api from '../../../services/api';
import ModalTesla, { ModalFooterButtons } from '../../ModalTesla';
import { claveDia, motivo } from '../formato';
import styles from './LendChats.module.css';

/**
 * Lend one customer's chats or a whole line (owner 30/12, approved mockup 2). `chat`: opened from its customer's panel,
 * with its line fixed; without one, the line is chosen and lent whole. `loans`: the current ones, to offer replacing an
 * old read-only loan of the same thing. `initial`: the loan being replaced.
 */
export default function LendForm({ chat = null, loans, initial = null, onClose, onLent }) {
  const today = claveDia(new Date());
  const [options, setOptions] = useState(null);
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);
  const custId = initial ? initial.cust_id : (chat?.cust_id ?? null);
  const customer = initial ? initial.cliente : chat?.cliente;
  const [whole, setWhole] = useState(custId == null);
  const [lineId, setLineId] = useState(initial?.phone_id ?? chat?.phone_id ?? null);
  const [userId, setUserId] = useState(initial?.usuario_id ?? null);
  const [from, setFrom] = useState(today);
  const [until, setUntil] = useState('');
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [other, setOther] = useState(false);
  const [replyId, setReplyId] = useState(null);

  useEffect(() => {
    let current = true;
    api
      .get('/whatsapp/accesos/opciones')
      .then(({ data }) => {
        if (!current) return;
        setOptions(data);
        if (data.lineas.length === 1) setLineId((id) => id ?? data.lineas[0].phone_id);
      })
      .catch((e) => current && setError(motivo(e, 'No se pudo traer a quién prestarle.')));
    return () => {
      current = false;
    };
  }, []);

  const line = options?.lineas.find((l) => l.phone_id === lineId);
  const lineName = line?.linea ?? chat?.linea ?? initial?.linea;
  // Whoever writes on that line already does not need it lent.
  const people = (options?.personas ?? []).filter((p) => !p.responder_con.some((l) => l.phone_id === lineId));
  const person = people.find((p) => p.usuario_id === userId);
  const replies = person?.responder_con ?? [];
  const reply = other ? replies.find((l) => l.phone_id === replyId) : null;
  const same = person && loans.find((l) => l.usuario_id === userId && l.phone_id === lineId && l.cust_id === (whole ? null : custId));
  const replacing = same != null && !same.responde;
  const ready = !saving && person?.puede_responder && lineId && from >= today && (open || until >= from) && (!other || reply);

  const lend = () => {
    setSaving(true);
    setError(null);
    api
      .post('/whatsapp/accesos', {
        alcance: whole ? 'linea' : 'cliente',
        cust_id: whole ? null : custId,
        phone_id: lineId,
        usuario_id: userId,
        responder_phone_id: reply?.phone_id ?? null,
        motivo: reason.trim() || null,
        desde: from === today ? null : from,
        hasta: open ? null : until,
        reemplazar: replacing,
      })
      .then(() => onLent())
      .catch((e) => {
        setError(motivo(e, 'No se pudo prestar. Probá de nuevo.'));
        setSaving(false);
      });
  };

  return (
    <ModalTesla
      isOpen
      onClose={onClose}
      title="Prestar"
      size="md"
      closeOnOverlay={false}
      footer={<ModalFooterButtons onCancel={onClose} confirmText={replacing ? 'Reemplazar' : 'Prestar'} confirmDisabled={!ready} onConfirm={lend} />}
    >
      <div className={styles.form}>
        {custId != null && !initial && (
          <fieldset className={styles.radios}>
            <legend>¿Qué prestás?</legend>
            <label className={styles.radio}>
              <input type="radio" name="scope" checked={!whole} onChange={() => setWhole(false)} /> Los chats de {customer || `el cliente ${custId}`}
            </label>
            <label className={styles.radio}>
              <input type="radio" name="scope" checked={whole} onChange={() => setWhole(true)} /> La línea entera: {lineName}
            </label>
          </fieldset>
        )}
        {!chat && !initial && options?.lineas.length > 1 && (
          <label className={styles.field}>
            ¿Qué línea?
            <select
              className={styles.select}
              value={lineId ?? ''}
              onChange={(e) => {
                setLineId(Number(e.target.value) || null);
                setUserId(null);
                setReplyId(null);
              }}
            >
              <option value="">Elegí una línea</option>
              {options.lineas.map((l) => (
                <option key={l.phone_id} value={l.phone_id}>
                  {l.linea}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className={styles.field}>
          ¿A quién?
          <select
            className={styles.select}
            value={userId ?? ''}
            disabled={!options}
            onChange={(e) => {
              setUserId(Number(e.target.value) || null);
              setReplyId(null);
            }}
          >
            <option value="">{options || error ? 'Elegí una persona' : 'Cargando…'}</option>
            {people.map((p) => (
              <option key={p.usuario_id} value={p.usuario_id} disabled={!p.puede_responder}>
                {p.puede_responder ? p.nombre : `${p.nombre} (sin permiso para responder)`}
              </option>
            ))}
          </select>
        </label>
        <div className={styles.dates}>
          <label className={styles.field}>
            Desde
            <input type="date" className={styles.input} value={from} min={today} onChange={(e) => setFrom(e.target.value)} />
          </label>
          <label className={styles.field}>
            Hasta
            <input type="date" className={styles.input} value={until} min={from} disabled={open} onChange={(e) => setUntil(e.target.value)} />
          </label>
        </div>
        <label className={styles.check}>
          <input type="checkbox" checked={open} onChange={(e) => setOpen(e.target.checked)} /> Sin fecha: hasta que lo quite
        </label>
        <div className={styles.other}>
          <label className={styles.check}>
            <input type="checkbox" checked={other} disabled={!person} onChange={(e) => setOther(e.target.checked)} /> Responder con otra línea
          </label>
          {other && (
            <label className={styles.field}>
              ¿Con cuál?
              <select className={styles.select} value={replyId ?? ''} onChange={(e) => setReplyId(Number(e.target.value) || null)}>
                <option value="">{replies.length ? 'Elegí una línea' : 'No responde desde ninguna otra línea'}</option>
                {replies.map((l) => (
                  <option key={l.phone_id} value={l.phone_id}>
                    {l.linea}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
        <label className={styles.field}>
          Motivo (opcional)
          <input className={styles.input} value={reason} maxLength={200} placeholder="Vacaciones" onChange={(e) => setReason(e.target.value)} />
        </label>
        <div className={styles.what}>
          <strong>
            {person?.nombre || 'Esa persona'} va a leer y responder{' '}
            {whole ? `todos los chats de ${lineName || 'la línea'}, también los nuevos` : `los chats de este cliente en ${lineName}`}.
          </strong>
          {(!other || reply) && (
            <span>
              Sus respuestas salen desde {reply?.linea || lineName || 'la línea prestada'}, con su nombre en Pricing.
              {reply && ` Lo que el cliente conteste entra en ${reply.linea}.`}
            </span>
          )}
          <span>Los chats familiares no los ve{whole ? '.' : ', ni los de otros clientes.'}</span>
          {replacing && <span>Hoy ya los tiene, solo para leer: este préstamo reemplaza al anterior.</span>}
        </div>
        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}
      </div>
    </ModalTesla>
  );
}
