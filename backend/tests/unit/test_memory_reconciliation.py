"""Unit tests for fact reconciliation (S2.1.2): what an extracted fact does to existing memory.

The model only *proposes*; these rules decide, so the properties that matter are
safety ones: nothing is lost unless the user said so, edits are never overwritten,
and a confused model can at worst create a duplicate.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from src.models.memory import ExtractedFact, MemoryFactRecord
from src.services.memory_reconciliation import Add, Delete, Supersede, is_single_valued, reconcile, select_shown

COMPANION = uuid.uuid4()
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def rec(key: str, value: str, *, pinned: bool = False, user_edited: bool = False, age_days: int = 0) -> MemoryFactRecord:
    return MemoryFactRecord(
        id=uuid.uuid4(), companion_id=COMPANION, category="other", key=key, value=value, confidence=0.9,
        source_message_id=None, pinned=pinned, user_edited=user_edited, superseded_by=None,
        created_at=T0 - timedelta(days=age_days), updated_at=T0 - timedelta(days=age_days),
    )


def cand(key: str, value: str, action: str = "add", target: int | None = None) -> ExtractedFact:
    return ExtractedFact(category="other", key=key, value=value, confidence=0.9, action=action, target=target)  # type: ignore[arg-type]


def run(current: list[MemoryFactRecord], *candidates: ExtractedFact, shown: list[MemoryFactRecord] | None = None):  # noqa: ANN201
    return reconcile(current, current if shown is None else shown, list(candidates))


# --- the acceptance criterion ----------------------------------------------------------------


def test_a_correction_replaces_the_old_fact_and_keeps_it_as_history() -> None:
    """"my favourite colour is blue" then "actually it's green": one live fact, blue retained."""
    blue = rec("favourite_colour", "blue")

    ops = run([blue], cand("favourite_colour", "green", "update", target=1))

    assert len(ops) == 1 and isinstance(ops[0], Supersede)
    assert ops[0].old.id == blue.id and ops[0].old.value == "blue", "the old value rides along, to be kept as history"
    assert ops[0].fact.value == "green"


# --- add / duplicates -------------------------------------------------------------------------


def test_a_new_fact_is_added() -> None:
    ops = run([], cand("pet_name", "Rex"))

    assert ops == [Add(fact=cand("pet_name", "Rex"))]


@pytest.mark.parametrize("key,value", [("pet_name", "Rex"), ("PET_NAME", "rex"), ("pet_name", "  Rex  ")])
def test_restating_a_known_fact_does_nothing(key: str, value: str) -> None:
    assert run([rec("pet_name", "Rex")], cand(key, value)) == []


def test_repeats_within_one_batch_are_added_once() -> None:
    ops = run([], cand("pet_name", "Rex"), cand("pet_name", "REX"))

    assert len(ops) == 1


def test_a_second_value_for_a_multi_valued_key_is_added_not_substituted() -> None:
    """Replacing "sister Anna" when the user mentions "brother Tom" would lose a true fact."""
    anna = rec("family_member", "sister Anna")

    ops = run([anna], cand("family_member", "brother Tom"))

    assert [type(op) for op in ops] == [Add]


# --- update ---------------------------------------------------------------------------------------


def test_an_explicit_update_supersedes_even_for_a_multi_valued_key() -> None:
    """When the model says it is a correction, that is its call to make."""
    anna = rec("family_member", "sister Anna")

    ops = run([anna], cand("family_member", "sister Annie", "update", target=1))

    assert isinstance(ops[0], Supersede) and ops[0].old.id == anna.id


def test_unflagged_correction_of_a_single_valued_key_still_supersedes() -> None:
    """The safety net for models that ignore the action protocol."""
    blue = rec("favourite_colour", "blue")

    ops = run([blue], cand("favourite_colour", "green"))

    assert len(ops) == 1 and isinstance(ops[0], Supersede) and ops[0].old.id == blue.id


def test_an_update_that_restates_the_same_value_is_a_no_op() -> None:
    assert run([rec("favourite_colour", "blue")], cand("favourite_colour", "Blue", "update", target=1)) == []


def test_target_numbers_index_the_shown_list_not_the_current_one() -> None:
    a, b, c = rec("a", "1"), rec("b", "2"), rec("c", "3")
    shown = [c, a, b]  # the model saw them in this order

    ops = reconcile([a, b, c], shown, [cand("a", "changed", "update", target=2)])

    assert isinstance(ops[0], Supersede) and ops[0].old.id == a.id


@pytest.mark.parametrize("target", [None, 0, 99])
def test_an_unusable_target_falls_back_to_matching_by_key(target: int | None) -> None:
    pet = rec("pet_name", "Rex")

    ops = run([pet], cand("pet_name", "Max", "update", target=target if target else None))

    assert isinstance(ops[0], Supersede) and ops[0].old.id == pet.id


def test_an_update_for_something_unknown_becomes_an_add() -> None:
    ops = run([rec("pet_name", "Rex")], cand("hobby", "chess", "update", target=None))

    assert [type(op) for op in ops] == [Add]


def test_a_target_that_vanished_since_it_was_shown_falls_back_gracefully() -> None:
    gone = rec("favourite_colour", "blue")

    ops = reconcile([], [gone], [cand("favourite_colour", "green", "update", target=1)])

    assert [type(op) for op in ops] == [Add], "no live fact to supersede, so it is stored as new"


def test_the_model_cannot_hit_the_same_fact_twice_in_one_batch() -> None:
    blue = rec("favourite_colour", "blue")

    ops = run([blue], cand("favourite_colour", "green", "update", target=1), cand("favourite_colour", "red", "update", target=1))

    assert len(ops) == 1 and ops[0].fact.value == "green"  # type: ignore[union-attr]


# --- delete ---------------------------------------------------------------------------------------


def test_delete_with_a_target_forgets_that_fact() -> None:
    dog = rec("pet_name", "Rex")

    ops = run([dog], cand("pet_name", "Rex", "delete", target=1))

    assert ops == [Delete(old=dog)]


def test_delete_without_a_target_matches_by_key() -> None:
    dog = rec("pet_name", "Rex")

    assert run([dog], cand("pet_name", "Rex", "delete")) == [Delete(old=dog)]


def test_delete_of_something_unknown_does_nothing() -> None:
    assert run([rec("pet_name", "Rex")], cand("hobby", "chess", "delete")) == []


# --- user edits win -----------------------------------------------------------------------------------


@pytest.mark.parametrize("action,target", [("update", 1), ("delete", 1), ("add", None)])
def test_a_fact_the_user_edited_is_never_touched(action: str, target: int | None) -> None:
    mine = rec("favourite_colour", "teal", user_edited=True)

    assert run([mine], cand("favourite_colour", "green", action, target)) == []


def test_the_user_edited_fact_does_not_block_unrelated_facts() -> None:
    mine = rec("favourite_colour", "teal", user_edited=True)

    ops = run([mine], cand("favourite_colour", "green"), cand("pet_name", "Rex"))

    assert [type(op) for op in ops] == [Add] and ops[0].fact.key == "pet_name"  # type: ignore[union-attr]


# --- choosing what to show the model ------------------------------------------------------------------------


def test_pinned_facts_are_shown_first_then_the_most_recently_touched() -> None:
    old, new, pinned_old = rec("a", "1", age_days=30), rec("b", "2", age_days=1), rec("c", "3", pinned=True, age_days=90)

    assert select_shown([old, new, pinned_old], limit=10) == [pinned_old, new, old]


def test_the_shown_list_is_capped() -> None:
    facts = [rec(f"k{i}", str(i), age_days=i) for i in range(10)]

    shown = select_shown(facts, limit=3)

    assert [f.key for f in shown] == ["k0", "k1", "k2"]


@pytest.mark.parametrize(
    "key,expected",
    [("favourite_colour", True), ("favorite_food", True), ("age", True), ("name", True), ("job_title", True),
     ("city", True), ("family_member", False), ("hobby", False), ("pet_name", False), ("friend", False),
     ("favourite", False), ("name_of_dog", False)],
)
def test_single_valued_keys(key: str, expected: bool) -> None:
    assert is_single_valued(key) is expected
