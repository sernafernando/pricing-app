import { useState } from 'react';
import mail from '../mail/Templates.module.css';

const toggle = (ids, id) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]);

/** Who a text is shared with: `value` and `onChange` carry {user_ids, role_ids}. `people`: {users, roles}. */
export default function SharePicker({ people, value, onChange }) {
  const [find, setFind] = useState('');
  const matches = ({ name }) => name.toLowerCase().includes(find.trim().toLowerCase());
  const check = (label, key, id) => (
    <label key={`${key}${id}`} className={mail.check}>
      <input type="checkbox" checked={value[key].includes(id)} onChange={() => onChange({ [key]: toggle(value[key], id) })} /> {label}
    </label>
  );
  return (
    <fieldset className={mail.share}>
      <legend className={mail.fieldName}>Compartir con</legend>
      <span className={mail.hint}>Sin nadie marcado, es solo tuya.</span>
      <input type="text" aria-label="Buscar usuario o rol" placeholder="Buscar usuario o rol" className={mail.input} value={find} onChange={(e) => setFind(e.target.value)} />
      <div className={mail.people}>
        {people.roles.filter(matches).map((r) => check(`Rol ${r.name}`, 'role_ids', r.id))}
        {people.users.filter(matches).map((u) => check(u.name, 'user_ids', u.id))}
      </div>
    </fieldset>
  );
}
