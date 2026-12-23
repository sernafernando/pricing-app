import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { useResync } from './useResync';

describe('useResync', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('joins the signals of one comeback in one call', () => {
    const callback = vi.fn();
    const { result } = renderHook(() => useResync(callback));
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'));
      window.dispatchEvent(new Event('online'));
      result.current(); // the stream reopened
      vi.advanceTimersByTime(500);
    });
    expect(callback).toHaveBeenCalledTimes(1);
  });

  it('a long run of events does not hold the call back', () => {
    const callback = vi.fn();
    const { result } = renderHook(() => useResync(callback));
    act(() => {
      for (let i = 0; i < 12; i += 1) {
        result.current();
        vi.advanceTimersByTime(30);
      }
    });
    expect(callback).toHaveBeenCalled();
  });
});
