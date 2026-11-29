import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => cleanup());

// jsdom does not implement scrolling; the message list scrolls to the newest message.
Element.prototype.scrollIntoView = () => undefined;

// jsdom under newer Node versions exposes no usable localStorage; give tests a real in-memory one.
const stored = new Map<string, string>();
Object.defineProperty(globalThis, "localStorage", {
  configurable: true,
  value: {
    getItem: (key: string): string | null => stored.get(key) ?? null,
    setItem: (key: string, value: string): void => void stored.set(key, value),
    removeItem: (key: string): void => void stored.delete(key),
    clear: (): void => stored.clear(),
  },
});
