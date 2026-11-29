import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BREAK_AFTER_MS, IDLE_RESET_MS, useBreakReminder } from "./useBreakReminder";

const MINUTE = 60 * 1000;
let clock = 0;

beforeEach(() => {
  vi.useFakeTimers();
  clock = 1_000_000;
});

afterEach(() => vi.useRealTimers());

/** Move time forward, keeping the user "active" every 10 minutes unless told otherwise. */
function advance(ms: number, activity: { noteActivity: () => void } | null): void {
  for (let elapsed = 0; elapsed < ms; elapsed += MINUTE) {
    clock += MINUTE;
    if (activity && (elapsed / MINUTE) % 10 === 0) act(() => activity.noteActivity());
    act(() => vi.advanceTimersByTime(MINUTE));
  }
}

function setup() {
  return renderHook(() => useBreakReminder(() => clock));
}

describe("useBreakReminder", () => {
  it("is quiet at first and for the first three hours of continuous chatting", () => {
    const { result } = setup();

    act(() => result.current.noteActivity());
    advance(BREAK_AFTER_MS - 5 * MINUTE, result.current);

    expect(result.current.visible).toBe(false);
  });

  it("suggests a break after three hours of continuous chatting", () => {
    const { result } = setup();

    act(() => result.current.noteActivity());
    advance(BREAK_AFTER_MS + 2 * MINUTE, result.current);

    expect(result.current.visible).toBe(true);
  });

  it("can be dismissed, and comes back after another three hours", () => {
    const { result } = setup();
    act(() => result.current.noteActivity());
    advance(BREAK_AFTER_MS + 2 * MINUTE, result.current);

    act(() => result.current.dismiss());
    expect(result.current.visible).toBe(false);
    advance(BREAK_AFTER_MS - 10 * MINUTE, result.current);
    expect(result.current.visible).toBe(false);

    advance(15 * MINUTE, result.current);
    expect(result.current.visible).toBe(true);
  });

  it("does not remind someone who already took a break", () => {
    const { result } = setup();
    act(() => result.current.noteActivity());
    advance(2 * 60 * MINUTE, result.current);

    advance(IDLE_RESET_MS + 5 * MINUTE, null); // away for over 30 minutes
    act(() => result.current.noteActivity()); // and back: a fresh stretch
    advance(2 * 60 * MINUTE, result.current); // would be >4h in total if it were one stretch

    expect(result.current.visible).toBe(false);
  });

  it("does not nag while the user is away", () => {
    const { result } = setup();
    act(() => result.current.noteActivity());

    advance(BREAK_AFTER_MS + 60 * MINUTE, null);

    expect(result.current.visible).toBe(false);
  });
});
