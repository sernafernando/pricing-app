import { KeyboardSensor, MouseSensor, TouchSensor, useSensor, useSensors } from '@dnd-kit/core';

/**
 * dnd-kit sensors for a board whose cards fill the screen. How a card is picked up depends on what touches it, never on
 * the window's width: a mouse drags at once (after `distance` px, so a click still opens the card), a finger has to
 * hold it still first, because one that moves at once is scrolling. A phone on its side and a tablet are wide too.
 *
 * The card needs `touch-action: manipulation`: with `none` a finger on it could not scroll.
 *
 * @param {object} options
 * @param {number} options.distance Pixels the mouse moves before the drag starts.
 * @param {object} [options.keyboard] KeyboardSensor options.
 */
export default function useDragSensors({ distance, keyboard }) {
  return useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 250, tolerance: 8 } }),
    useSensor(KeyboardSensor, keyboard),
  );
}
