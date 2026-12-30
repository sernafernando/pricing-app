import { useEffect, useRef, useState } from 'react';
import styles from './FloatingWindow.module.css';

const STEP = 16; // px of an arrow key
const SIDES = { width: '--width', height: '--height' };
const GROWS = { ArrowLeft: ['width', 1], ArrowRight: ['width', -1], ArrowUp: ['height', 1], ArrowDown: ['height', -1] };

/**
 * The left edge, the top edge and the corner between them of a floating window (its other sides sit on the screen's).
 * While it is dragged only the window's element changes; its limits are in the CSS, so what is painted is what
 * `onResize` gets, once, when the user lets go: `{ width?, height? }`, only the sides that changed.
 */
export default function ResizeHandles({ windowRef, onResize }) {
  const [painted, setPainted] = useState({ width: 0, height: 0 });
  const change = useRef(null); // the one in progress: { x, y, from, before }

  useEffect(() => {
    const observer = new ResizeObserver(() => {
      const { width, height } = windowRef.current.getBoundingClientRect();
      setPainted({ width: Math.round(width), height: Math.round(height) });
    });
    observer.observe(windowRef.current);
    return () => observer.disconnect();
  }, [windowRef]);

  const measure = () => {
    const { width, height } = windowRef.current.getBoundingClientRect();
    return { width: Math.round(width), height: Math.round(height) };
  };
  const begin = (x = 0, y = 0) => {
    const { style } = windowRef.current;
    const before = Object.fromEntries(Object.entries(SIDES).map(([side, name]) => [side, style.getPropertyValue(name)]));
    change.current = { x, y, from: measure(), before };
  };
  const resize = (side, px) => windowRef.current.style.setProperty(SIDES[side], `${Math.round(px)}px`);
  const finish = () => {
    if (!change.current) return;
    const { from, before } = change.current;
    change.current = null;
    const now = measure();
    const changed = {};
    for (const side of Object.keys(SIDES)) {
      if (now[side] !== from[side]) changed[side] = now[side];
      else windowRef.current.style.setProperty(SIDES[side], before[side]); // a bigger size that did not fit stays saved
    }
    if (Object.keys(changed).length) onResize(changed);
  };

  const dragging = (...sides) => ({
    onMouseDown: (event) => event.preventDefault(), // the text being written keeps the focus
    onPointerDown: (event) => {
      if (event.button !== 0) return;
      event.currentTarget.setPointerCapture(event.pointerId);
      begin(event.clientX, event.clientY);
    },
    onPointerMove: (event) => {
      if (!change.current || !event.currentTarget.hasPointerCapture(event.pointerId)) return;
      const { x, y, from } = change.current;
      if (sides.includes('width')) resize('width', from.width + x - event.clientX);
      if (sides.includes('height')) resize('height', from.height + y - event.clientY);
    },
    onLostPointerCapture: finish, // let go, or taken by the browser
  });
  const keys = (side) => ({
    onKeyDown: (event) => {
      const [grows, sign] = GROWS[event.key] ?? [];
      if (grows !== side) return;
      event.preventDefault();
      if (!change.current) begin();
      resize(side, measure()[side] + sign * STEP);
    },
    onKeyUp: finish,
    onBlur: finish,
  });

  return (
    <>
      <div
        role="separator"
        tabIndex={0}
        aria-orientation="vertical"
        aria-label="Ancho de la ventana"
        aria-valuenow={painted.width}
        aria-valuemin={0}
        aria-valuemax={window.innerWidth}
        className={styles.leftEdge}
        {...dragging('width')}
        {...keys('width')}
      />
      <div
        role="separator"
        tabIndex={0}
        aria-orientation="horizontal"
        aria-label="Alto de la ventana"
        aria-valuenow={painted.height}
        aria-valuemin={0}
        aria-valuemax={window.innerHeight}
        className={styles.topEdge}
        {...dragging('height')}
        {...keys('height')}
      />
      <div aria-hidden="true" data-corner className={styles.corner} {...dragging('width', 'height')} />
    </>
  );
}
