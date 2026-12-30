import { useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import ResizeHandles from './ResizeHandles';
import styles from './FloatingWindow.module.css';

// Pages have shortcuts on `window`, and some only skip inputs: typed in a message, a "1" would classify a customer in
// Mi día. The keys stay in the window, except Ctrl+P (the calculator, on every page). A dialog opened from here is
// outside it in the document and keeps its own keys.
const keepKeys = (event) => {
  const calculator = (event.ctrlKey || event.metaKey) && event.key === 'p';
  if (!calculator && event.currentTarget.contains(event.target)) event.stopPropagation();
};

// The bottom-right corner every floating window shares, so two of them stand side by side and never on each other.
let dock = null;
const enterDock = (host) => {
  if (!dock) {
    dock = document.createElement('div');
    dock.className = styles.dock;
  }
  dock.append(host);
  if (!dock.isConnected) document.body.append(dock);
};
const leaveDock = (host) => {
  host.remove();
  if (!dock.hasChildNodes()) dock.remove();
};

/**
 * The frame of a window that floats over any page, bottom-right (Mail's composer): its place, its minimized bar and
 * its keys. On phones it takes the whole page under the top bar. `className` gives its width (`--floating-width`);
 * whoever uses it draws the header and hides the rest while `minimized`.
 * `inPage` false takes it out of the page and keeps `children` alive with what the user wrote (an expired session:
 * whoever sits at the login page has nothing to look at).
 * `onResize` lets the user drag its size (owner 30/12); `size` is the one saved: it is painted as far as it fits, and
 * gives way to the other windows, but stays as it was saved.
 */
export default function FloatingWindow({ className = '', minimized = false, inPage = true, size, onResize, children }) {
  const windowRef = useRef(null);
  const [host] = useState(() => {
    const element = document.createElement('div');
    element.className = styles.host;
    return element;
  });
  useLayoutEffect(() => {
    if (!inPage) return undefined;
    enterDock(host);
    return () => leaveDock(host);
  }, [host, inPage]);

  return createPortal(
    <div
      ref={windowRef}
      className={`${styles.window} ${onResize ? styles.resizable : ''} ${className}`}
      style={{ '--width': size?.width && `${size.width}px`, '--height': size?.height && `${size.height}px` }}
      data-minimized={minimized}
      onKeyDown={keepKeys}
    >
      {children}
      {onResize && !minimized && <ResizeHandles windowRef={windowRef} onResize={onResize} />}
    </div>,
    host,
  );
}
