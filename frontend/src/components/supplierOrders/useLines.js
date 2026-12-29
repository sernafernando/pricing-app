import { useRef, useState } from 'react';
import { linesOf } from './orderFields';

/** The lines of an order while they are edited. A new one starts in the warehouse of the last one. */
export default function useLines(order, warehouses) {
  const [lines, setLines] = useState(() => linesOf(order));
  const added = useRef(0);
  const add = (product) => {
    added.current += 1;
    const key = `new-${added.current}`;
    setLines((now) => [
      ...now,
      { ...product, key, warehouse_id: now.at(-1)?.warehouse_id ?? warehouses[0]?.id ?? '', quantity: '1', unit_cost: '', discount: '' },
    ]);
  };
  return { lines, setLines, add };
}
