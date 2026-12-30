import { Users } from 'lucide-react';
import styles from './TextVariables.module.css';

/** Who a text is shared with. `people`: {users, roles}, or null when this user can't share. */
export default function Audience({ text, people }) {
  if (!people || text.user_ids.length + text.role_ids.length === 0) return null;
  const names = (list, ids, prefix) => ids.map((id) => prefix + (list.find((x) => x.id === id)?.name ?? '(inactivo)'));
  return (
    <span className={styles.audience}>
      <Users size={12} aria-hidden="true" /> {[...names(people.roles, text.role_ids, 'Rol '), ...names(people.users, text.user_ids, '')].join(', ')}
    </span>
  );
}
