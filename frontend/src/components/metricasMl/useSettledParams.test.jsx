import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import useSettledParams, { GESTURE_MS, QUIET_MS } from './useSettledParams';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const wait = (ms) => act(() => vi.advanceTimersByTime(ms));

describe('useSettledParams', () => {
  it('passes the first value and a single change at once', () => {
    const { result, rerender } = renderHook(({ value }) => useSettledParams(value), { initialProps: { value: 'a' } });
    expect(result.current).toBe('a');
    rerender({ value: 'b' });
    expect(result.current).toBe('b');
  });

  it('while changes come one after another, only the last one passes, once they stop', () => {
    const { result, rerender } = renderHook(({ value }) => useSettledParams(value), { initialProps: { value: 'a' } });
    rerender({ value: 'b' });
    for (const value of ['c', 'd', 'e']) {
      wait(QUIET_MS - 100);
      rerender({ value });
      expect(result.current).toBe('b');
    }
    wait(QUIET_MS - 1);
    expect(result.current).toBe('b');
    wait(1);
    expect(result.current).toBe('e');
  });

  it('a change after the gesture ended passes at once again', () => {
    const { result, rerender } = renderHook(({ value }) => useSettledParams(value), { initialProps: { value: 'a' } });
    rerender({ value: 'b' });
    wait(GESTURE_MS + 1);
    rerender({ value: 'c' });
    expect(result.current).toBe('c');
  });
});
