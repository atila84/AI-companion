import { useEffect, useState } from "react";
import { listStarters } from "../api/companionClient";
import type { Persona } from "../types/chat";

/** The starter with this slug: `undefined` while loading, `null` when there is none. */
export function useCharacter(slug: string | undefined): Persona | null | undefined {
  const [character, setCharacter] = useState<Persona | null | undefined>(undefined);
  useEffect(() => {
    let cancelled = false;
    setCharacter(undefined);
    listStarters()
      .then((all) => {
        if (!cancelled) setCharacter(all.find((p) => p.slug === slug && p.avatar_key) ?? null);
      })
      .catch(() => {
        if (!cancelled) setCharacter(null);
      });
    return () => {
      cancelled = true;
    };
  }, [slug]);
  return character;
}
