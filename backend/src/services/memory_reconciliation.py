"""Deciding what an extracted fact does to what the companion already knows (S2.1.2).

Pure functions, no I/O. The model proposes (`add` / `update` / `delete` plus a
target number); this module **decides**, so a small or confused model can never
cause more than a duplicate:

- A target is a position in the list *we* showed the model, mapped back to a
  record here. The model never names a database id.
- A fact the user edited is never changed (`user_edited` wins).
- An update keeps the old value: the old row is superseded, not overwritten, so
  the UI can later say "changed from X on <date>" (`product.md` §5).
- If the model does not flag a correction, we still supersede for keys that can
  only have one value ("favourite colour", "age"), and otherwise **add**, because
  replacing "sister Anna" when the user mentions "brother Tom" would lose a true fact.
"""

import re
from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from src.models.memory import ExtractedFact, MemoryFactRecord

#: Keys where a new value really does replace the old one. Deliberately short and
#: conservative: a wrong entry here deletes a true fact, a missing one only
#: leaves a duplicate for the model's own `update` to catch.
_SINGLE_VALUED: Final[re.Pattern[str]] = re.compile(
    r"^(?:favou?rite_.+|name|first_name|last_name|full_name|nickname|age|birthday|birth_date|birth_year|"
    r"city|home_city|hometown|country|job|job_title|occupation|employer|company|"
    r"relationship_status|marital_status|sexual_orientation|gender|pronouns)$"
)


class Add(BaseModel):
    """Store a new fact."""

    model_config = ConfigDict(frozen=True)
    fact: ExtractedFact


class Supersede(BaseModel):
    """Store a new fact that replaces `old`, keeping `old` as history."""

    model_config = ConfigDict(frozen=True)
    old: MemoryFactRecord
    fact: ExtractedFact


class Delete(BaseModel):
    """Forget `old`: the user said it is no longer true."""

    model_config = ConfigDict(frozen=True)
    old: MemoryFactRecord


Operation = Add | Supersede | Delete


def is_single_valued(key: str) -> bool:
    """Whether a key can only sensibly hold one value at a time."""
    return _SINGLE_VALUED.match(key.lower()) is not None


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


def select_shown(current: list[MemoryFactRecord], limit: int) -> list[MemoryFactRecord]:
    """Choose which known facts to show the model, bounding the prompt size.

    Pinned facts first (the user said they matter), then the most recently
    touched. Corrections usually concern something mentioned lately, so recency
    is a good proxy until memory grows large.

    Args:
        current: The companion's live facts.
        limit: Maximum to show.

    Returns:
        At most `limit` facts, in the order they will be numbered.
    """
    ranked = sorted(current, key=lambda f: (not f.pinned, -f.updated_at.timestamp()))
    return ranked[:limit]


def reconcile(
    current: list[MemoryFactRecord],
    shown: list[MemoryFactRecord],
    candidates: list[ExtractedFact],
) -> list[Operation]:
    """Turn extracted candidates into the operations to apply.

    Args:
        current: The companion's live facts *now* (re-read just before applying).
        shown: The facts numbered for the model, in the order shown. A target `n`
            refers to `shown[n - 1]`.
        candidates: Validated facts from the model.

    Returns:
        Operations in order. Never more than one per existing fact, and no
        operation on a `user_edited` fact.
    """
    live: dict[UUID, MemoryFactRecord] = {f.id: f for f in current}
    by_key: dict[str, list[MemoryFactRecord]] = {}
    for fact in current:
        by_key.setdefault(fact.key.lower(), []).append(fact)

    touched: set[UUID] = set()  # existing facts already acted on in this batch
    seen: set[tuple[str, str]] = {(f.key.lower(), _norm(f.value)) for f in current}
    operations: list[Operation] = []

    for candidate in candidates:
        key, value = candidate.key.lower(), _norm(candidate.value)

        target: MemoryFactRecord | None = None
        if candidate.target is not None and 1 <= candidate.target <= len(shown):
            named = shown[candidate.target - 1]
            target = live.get(named.id)  # gone since it was shown? then fall through to key matching

        keyed = [f for f in by_key.get(key, []) if f.id not in touched]
        if target is None and candidate.action != "add" and keyed:
            target = keyed[0]
        if target is None and candidate.action == "add" and keyed and is_single_valued(key):
            target = keyed[0]
            candidate = candidate.model_copy(update={"action": "update"})

        if target is None:
            if candidate.action == "delete":
                continue  # nothing to forget
            if (key, value) in seen:
                continue  # already known, or repeated within this batch
            seen.add((key, value))
            operations.append(Add(fact=candidate))
            continue

        if target.id in touched or target.user_edited:
            continue

        if candidate.action == "delete":
            touched.add(target.id)
            operations.append(Delete(old=target))
        elif _norm(target.value) == value and target.key.lower() == key:
            touched.add(target.id)  # restated, not changed: nothing to do
        else:
            touched.add(target.id)
            seen.add((key, value))
            operations.append(Supersede(old=target, fact=candidate))

    return operations
