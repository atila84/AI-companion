import { useCallback, useEffect, useRef, useState } from "react";

/** Suggest a break after this much continuous chatting (SB 243 asks for this every 3 hours for known minors). */
export const BREAK_AFTER_MS = 3 * 60 * 60 * 1000;
/** A pause this long ends the "continuous" stretch: the user already took a break. */
export const IDLE_RESET_MS = 30 * 60 * 1000;
const CHECK_EVERY_MS = 60 * 1000;

/**
 * A gentle "you have been chatting for a while" reminder.
 *
 * A stretch starts at the first message and ends after 30 idle minutes. Every 3 hours of one stretch the
 * reminder appears, until dismissed. Call `noteActivity` whenever the user sends a message.
 */
export function useBreakReminder(now: () => number = Date.now): {
  visible: boolean;
  noteActivity: () => void;
  dismiss: () => void;
} {
  const [visible, setVisible] = useState(false);
  const stretchStart = useRef<number | null>(null);
  const lastActivity = useRef<number | null>(null);
  const remindedAt = useRef(0); // how many 3-hour marks of this stretch have already produced a reminder

  const noteActivity = useCallback((): void => {
    const t = now();
    if (lastActivity.current === null || t - lastActivity.current > IDLE_RESET_MS) {
      stretchStart.current = t; // a fresh stretch: the user had a break
      remindedAt.current = 0;
      setVisible(false);
    }
    lastActivity.current = t;
  }, [now]);

  useEffect(() => {
    const timer = setInterval(() => {
      if (stretchStart.current === null || lastActivity.current === null) return;
      const t = now();
      if (t - lastActivity.current > IDLE_RESET_MS) return; // idle: the stretch is over
      const marks = Math.floor((t - stretchStart.current) / BREAK_AFTER_MS);
      if (marks > remindedAt.current) {
        remindedAt.current = marks;
        setVisible(true);
      }
    }, CHECK_EVERY_MS);
    return () => clearInterval(timer);
  }, [now]);

  const dismiss = useCallback((): void => setVisible(false), []);
  return { visible, noteActivity, dismiss };
}
