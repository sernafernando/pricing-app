import { CircleAlert, CircleCheck } from 'lucide-react';
import styles from './Serials.module.css';

/** `tone`: success, warning or danger. `children`: what can be done about it. */
export default function Message({ tone, title, text, children }) {
  const Icon = tone === 'success' ? CircleCheck : CircleAlert;
  return (
    <div className={`${styles.msg} ${styles[tone]}`}>
      <Icon size={18} aria-hidden="true" />
      <span><strong>{title}</strong>{text}{children}</span>
    </div>
  );
}
