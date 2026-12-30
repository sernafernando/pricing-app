import { useCallback, useEffect, useState } from 'react';
import { UserPlus, Users } from 'lucide-react';
import api from '../../../services/api';
import { useAuthStore } from '../../../store/authStore';
import ModalTesla from '../../ModalTesla';
import panel from '../WhatsappBandeja.module.css';
import { motivo, telefono } from '../formato';
import LendForm from './LendForm';
import { coverTitle, doing, span } from './texts';
import styles from './LendChats.module.css';

/** The loans I may see (`GET /whatsapp/accesos`), asked again with `reload`. */
function useLoans(params, active = true) {
  const [loans, setLoans] = useState(null);
  const [error, setError] = useState(null);
  const custId = params?.cust_id;
  const reload = useCallback(
    () =>
      api
        .get('/whatsapp/accesos', { params: custId == null ? {} : { cust_id: custId } })
        .then(({ data }) => {
          setLoans(data);
          setError(null);
        })
        .catch((e) => setError(motivo(e, 'No se pudieron traer los préstamos.'))),
    [custId],
  );
  useEffect(() => {
    if (active) reload();
  }, [active, reload]);
  return { loans, error, reload };
}

function LoanRow({ loan, title, onChanged, onReplace }) {
  const [asking, setAsking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const remove = () => {
    setSaving(true);
    setError(null);
    api
      .delete(`/whatsapp/accesos/${loan.id}`)
      .then(() => onChanged())
      .catch((e) => {
        setError(motivo(e, 'No se pudo quitar. Probá de nuevo.'));
        setSaving(false);
      });
  };
  return (
    <li className={styles.row}>
      <span className={styles.rowText}>
        <strong>{title}</strong>
        <span>
          {doing(loan)}, {span(loan)}
        </span>
        {loan.motivo && <span>{loan.motivo}</span>}
      </span>
      {asking ? (
        <span className={styles.ask} role="group" aria-label="Quitar el préstamo">
          {loan.estado === 'por_empezar' ? 'El préstamo no va a empezar.' : `${loan.usuario} deja de ver${loan.responde ? ' y de responder' : ''} ahora.`}
          <button type="button" className="btn-tesla outline-subtle-danger sm" disabled={saving} onClick={remove}>
            Sí, quitar
          </button>
          <button type="button" className="btn-tesla secondary sm" disabled={saving} onClick={() => setAsking(false)}>
            Cancelar
          </button>
        </span>
      ) : (
        <span className={styles.rowActions}>
          {!loan.responde && (
            <button type="button" className="btn-tesla outline-subtle-primary sm" aria-label={`Reemplazar el de ${loan.usuario}`} onClick={() => onReplace(loan)}>
              Reemplazar
            </button>
          )}
          <button type="button" className="btn-tesla outline-subtle-danger sm" aria-label={`Quitar a ${loan.usuario}`} onClick={() => setAsking(true)}>
            Quitar
          </button>
        </span>
      )}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </li>
  );
}

/** In the customer's panel, for who may lend this chat's line: who covers this chat (its customer's loans and the whole
 *  line's), and "Prestar a otra persona". */
export function LendSection({ chat }) {
  const { loans: all, error, reload } = useLoans(chat.cust_id == null ? null : { cust_id: chat.cust_id });
  const [form, setForm] = useState(null); // {} = a new loan; {initial} = replacing that one
  const loans = all?.filter((l) => l.phone_id === chat.phone_id && (l.cust_id == null || l.cust_id === chat.cust_id));
  return (
    <section className={panel.panelSeccion} aria-label="Prestar chats">
      <h3>Prestar chats</h3>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      {loans?.length === 0 && (
        <p className={panel.panelNota}>{chat.cust_id == null ? 'Prestale la línea entera a quien te cubra.' : 'Prestale este cliente, o la línea entera, a quien te cubra.'}</p>
      )}
      {loans?.length > 0 && (
        <ul className={styles.list}>
          {loans.map((l) => (
            <LoanRow key={l.id} loan={l} title={`${l.usuario} · ${l.cust_id == null ? 'toda la línea' : 'este cliente'}`} onChanged={reload} onReplace={(initial) => setForm({ initial })} />
          ))}
        </ul>
      )}
      {loans && (
        <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => setForm({})}>
          <UserPlus size={14} aria-hidden="true" /> {loans.length ? 'Prestar a otra persona' : 'Prestar'}
        </button>
      )}
      {form && (
        <LendForm
          chat={chat}
          loans={loans}
          initial={form.initial}
          onClose={() => setForm(null)}
          onLent={() => {
            setForm(null);
            reload();
          }}
        />
      )}
    </section>
  );
}

/** "Prestados", next to the filters: what is lent now and what others lent me. */
export function LentButton() {
  const me = useAuthStore((state) => state.user?.id);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(null);
  const [lines, setLines] = useState([]);
  const { loans, error, reload } = useLoans(null, open);
  useEffect(() => {
    if (!open) return undefined;
    let current = true;
    api
      .get('/whatsapp/accesos/opciones')
      .then(({ data }) => current && setLines(data.lineas))
      .catch(() => current && setLines([])); // the loans still show; lending asks again and says why
    return () => {
      current = false;
    };
  }, [open]);
  const several = lines.length > 1;
  const given = loans?.filter((l) => l.usuario_id !== me) ?? [];
  const received = loans?.filter((l) => l.usuario_id === me) ?? [];
  const what = (l) => (l.cust_id == null ? `Toda la línea ${l.linea}` : `${l.cliente || `Cliente ${l.cust_id}`}${several ? ` en ${l.linea}` : ''}`);
  return (
    <>
      <button type="button" className={panel.filtro} onClick={() => setOpen(true)}>
        <Users size={14} aria-hidden="true" /> Prestados
      </button>
      {open && form && (
        <LendForm
          loans={given}
          initial={form.initial}
          onClose={() => setForm(null)}
          onLent={() => {
            setForm(null);
            reload();
          }}
        />
      )}
      {open && !form && (
        <ModalTesla isOpen onClose={() => setOpen(false)} title="Chats prestados" size="md">
          <div className={styles.groups}>
            {error && (
              <p className={styles.error} role="alert">
                {error}
              </p>
            )}
            {!loans && !error && <p className={panel.panelNota}>Cargando…</p>}
            {loans && (lines.length > 0 || given.length > 0) && (
              <section className={styles.group}>
                <div className={styles.head}>
                  <h3>{several ? 'Prestados ahora' : 'Los que presté'}</h3>
                  {lines.length > 0 && (
                    <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => setForm({})}>
                      <UserPlus size={14} aria-hidden="true" /> Prestar una línea
                    </button>
                  )}
                </div>
                {given.length === 0 && <p className={panel.panelNota}>No hay ninguno. Para prestar un solo cliente, abrí su chat y tocá Prestar en su panel.</p>}
                <ul className={styles.list}>
                  {given.map((l) => (
                    <LoanRow key={l.id} loan={l} title={`${what(l)} · ${l.usuario}`} onChanged={reload} onReplace={(initial) => setForm({ initial })} />
                  ))}
                </ul>
              </section>
            )}
            {received.length > 0 && (
              <section className={styles.group}>
                <h3>Los que me prestaron</h3>
                <ul className={styles.list}>
                  {received.map((l) => (
                    <li key={l.id} className={styles.row}>
                      <span className={styles.rowText}>
                        <strong>{l.cust_id == null ? `Toda la línea ${l.linea}` : l.cliente || `Cliente ${l.cust_id}`}</strong>
                        <span>
                          {l.vendedor || l.linea}. {doing(l)}, {span(l, 'sin fecha de fin')}
                        </span>
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {loans?.length === 0 && lines.length === 0 && <p className={panel.panelNota}>No tenés chats prestados.</p>}
          </div>
        </ModalTesla>
      )}
    </>
  );
}

/** Above the reply box of a chat I cover: for whom, and which number the answer leaves from. */
export function CoverNote({ loan }) {
  const from = `${loan.responde_linea} (${telefono(loan.responde_numero)})`;
  return (
    <p className={styles.cover}>
      <strong>{coverTitle(loan)}</strong>{' '}
      {loan.otra_linea ? `Respondés desde ${from}: el cliente ve ese número y lo que conteste entra ahí.` : `Respondés desde ${from}.`}
    </p>
  );
}
