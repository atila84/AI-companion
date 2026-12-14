import type { CatalogEntry } from "../types/chat";

interface CatalogPickerProps {
  /** Short label shown beside the select, e.g. "Chat". */
  label: string;
  /** Entries to offer. Empty renders a disabled select showing `emptyHint`. */
  entries: CatalogEntry[];
  value: string | undefined;
  onChange: (id: string | undefined) => void;
  /** Explains why nothing is selectable when `entries` is empty. */
  emptyHint?: string;
  /** The id "Default" resolves to for this person, so it can be named. */
  defaultId?: string;
  /** False: 18+ (uncensored) entries are shown but cannot be picked until the person verifies their age. */
  adultAllowed?: boolean;
}

/** "Dolphin Llama 3 (free, uncensored, 18+)". */
export function optionLabel(entry: CatalogEntry, adultAllowed = true): string {
  const adult = entry.uncensored ? (adultAllowed ? ", uncensored, 18+" : ", 18+: verify your age") : "";
  return `${entry.display_name} (${entry.cost_tier}${adult}${entry.external ? ", external service" : ""})`;
}

/**
 * One labeled dropdown over a backend catalog (text, image, or video).
 *
 * Presentational only — the parent owns fetching and selection state, so a
 * single implementation serves all three modalities. Selecting the blank
 * "Default" option clears the choice (`undefined`), letting the backend apply
 * its own routing/default rather than pinning a model client-side.
 */
export function CatalogPicker({
  label,
  entries,
  value,
  onChange,
  emptyHint,
  defaultId,
  adultAllowed = true,
}: CatalogPickerProps): React.JSX.Element {
  const isEmpty = entries.length === 0;
  const fallback = entries.find((entry) => entry.id === defaultId);

  return (
    <label className="catalog-picker">
      <span className="catalog-picker-label">{label}</span>
      <select
        value={value ?? ""}
        disabled={isEmpty}
        onChange={(e) => onChange(e.target.value || undefined)}
      >
        {isEmpty ? (
          <option value="">{emptyHint ?? "none available"}</option>
        ) : (
          <>
            <option value="">{fallback ? `Default: ${optionLabel(fallback, adultAllowed)}` : "Default"}</option>
            {value !== undefined && !entries.some((entry) => entry.id === value) && (
              <option value={value}>{value} (not available now)</option>
            )}
            {entries.map((entry) => (
              <option key={entry.id} value={entry.id} disabled={entry.uncensored && !adultAllowed}>
                {optionLabel(entry, adultAllowed)}
              </option>
            ))}
          </>
        )}
      </select>
    </label>
  );
}
