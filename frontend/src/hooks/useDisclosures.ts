import { useEffect, useState } from "react";
import { FALLBACK_DISCLOSURES, getDisclosures, type Disclosures } from "../api/safetyClient";

/** The disclosures, starting from the built-in copy so the notice is on screen immediately and never missing. */
export function useDisclosures(): Disclosures {
  const [disclosures, setDisclosures] = useState<Disclosures>(FALLBACK_DISCLOSURES);

  useEffect(() => {
    let cancelled = false;
    getDisclosures()
      .then((loaded) => {
        if (!cancelled) setDisclosures(loaded);
      })
      .catch(() => undefined); // keep the fallback
    return () => {
      cancelled = true;
    };
  }, []);

  return disclosures;
}
