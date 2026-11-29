import { useState } from "react";
import type { ModelSelection } from "../types/chat";

const KEY = "model-selection";

function load(): ModelSelection {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    if (typeof raw !== "object" || raw === null) return {};
    const text = (key: keyof ModelSelection): string | undefined => {
      const value = (raw as Record<string, unknown>)[key];
      return typeof value === "string" && value ? value : undefined;
    };
    return { modelId: text("modelId"), imageModelId: text("imageModelId"), videoModelId: text("videoModelId") };
  } catch {
    return {}; // blocked or damaged storage only costs the convenience
  }
}

/** Forget the choice, so the next person on this browser does not inherit it. */
export function clearModelSelection(): void {
  try {
    localStorage.removeItem(KEY);
  } catch {
    // nothing was stored
  }
}

/** The chosen models, kept across reloads and chats: a choice that silently resets can send a request elsewhere. */
export function useModelSelection(): [ModelSelection, (change: ModelSelection) => void] {
  const [selection, setSelection] = useState<ModelSelection>(load);
  const change = (next: ModelSelection): void => {
    const merged = { ...selection, ...next };
    setSelection(merged);
    try {
      localStorage.setItem(KEY, JSON.stringify(merged));
    } catch {
      // still applies to this page
    }
  };
  return [selection, change];
}
