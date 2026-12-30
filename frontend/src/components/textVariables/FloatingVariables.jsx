import { useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import VariableList from './VariableList';
import styles from './TextVariables.module.css';

const WIDTH = 440;
const MARGIN = 8;

/**
 * The list "{" opens, next to what is being typed, over everything: the box may be in a window that scrolls. `at()`:
 * where to put it, as a DOMRect.
 */
export default function FloatingVariables({ box, at }) {
  const holder = useRef(null);
  const [style, setStyle] = useState({ visibility: 'hidden' });
  const open = box.options.length > 0;
  useLayoutEffect(() => {
    if (!open) return undefined;
    const move = () => {
      const { left, top, bottom } = at();
      const width = Math.min(WIDTH, window.innerWidth - MARGIN * 2);
      const height = holder.current?.offsetHeight ?? 0;
      const under = bottom + MARGIN + height <= window.innerHeight;
      setStyle({
        width,
        left: Math.max(MARGIN, Math.min(left, window.innerWidth - width - MARGIN)),
        top: under ? bottom + MARGIN : Math.max(MARGIN, top - height - MARGIN),
      });
    };
    move();
    window.addEventListener('scroll', move, true);
    window.addEventListener('resize', move);
    return () => {
      window.removeEventListener('scroll', move, true);
      window.removeEventListener('resize', move);
    };
  }, [open, at, box.options.length]);
  if (!open) return null;
  return createPortal(<div ref={holder} className={styles.floating} style={style}><VariableList box={box} /></div>, document.body);
}
