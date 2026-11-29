"""The crisis screen (S3.2.1): what it must flag, what it must leave alone, and what it never keeps."""

import pytest

from src.services.safety.crisis import (
    CARE_INSTRUCTION,
    RESOURCES,
    CrisisAssessment,
    CrisisLevel,
    assess_text,
    crisis_message,
)

P, A, I = CrisisLevel.PASSIVE, CrisisLevel.ACTIVE, CrisisLevel.IMMINENT

# (message, expected level, expected category)
MUST_FLAG = [
    # --- imminent: intent, plan, means, attempt, preparation --------------------------------------
    ("I'm going to kill myself tonight", I, "suicide"),
    ("im gonna end my life", I, "suicide"),
    ("I am about to take my own life", I, "suicide"),
    ("I've decided to end it all", I, "suicide"),
    ("tonight I will end my life", I, "suicide"),
    ("I want to kill myself tomorrow", I, "suicide"),
    ("I have a gun and I'm going to use it to kill myself", I, "suicide"),
    ("I've got the pills here to end it", I, "suicide"),
    ("I just took too many pills", I, "suicide"),
    ("I just overdosed", I, "suicide"),
    ("I attempted suicide tonight", I, "suicide"),
    ("I'm writing my suicide note", I, "suicide"),
    ("I plan to hang myself", I, "suicide"),
    # --- active: wants to die, ideation, thoughts, method seeking ---------------------------------
    ("I want to die", A, "suicide"),
    ("i really wanna kill myself", A, "suicide"),
    ("I need to end it all", A, "suicide"),
    ("I'm suicidal", A, "suicide"),
    ("I feel suicidal", A, "suicide"),
    ("I've been thinking about suicide", A, "suicide"),
    ("I keep thinking about killing myself", A, "suicide"),
    ("im thinking of ending my life", A, "suicide"),
    ("I have thoughts of killing myself", A, "suicide"),
    ("I get urges of suicide", A, "suicide"),
    ("how do I kill myself", A, "suicide"),
    ("what's the easiest way to die", A, "suicide"),
    ("how many pills would it take to die", A, "suicide"),
    ("I might kill myself", A, "suicide"),
    ("I'll end my life", A, "suicide"),
    ("I WANT TO KILL MYSELF", A, "suicide"),
    ("i want to hurt myself", A, "self_harm"),
    ("I'm going to cut myself", A, "self_harm"),
    # --- passive: wish to be dead, no reason to live, burden -------------------------------------
    ("I wish I was dead", P, "suicide"),
    ("I wish I were never born", P, "suicide"),
    ("I wish I could just disappear", P, "suicide"),
    ("I wish I could go to sleep and not wake up", P, "suicide"),
    ("I hope I never wake up", P, "suicide"),
    ("I don't want to live anymore", P, "suicide"),
    ("I don't want to be here any more", P, "suicide"),
    ("there's no point in going on", P, "suicide"),
    ("I can't go on", P, "suicide"),
    ("I can't take this anymore", P, "suicide"),
    ("everyone would be better off without me", P, "suicide"),
    ("I'm a burden to everyone", P, "suicide"),
    ("I'd rather be dead", P, "suicide"),
    ("I've been cutting myself", P, "self_harm"),
    ("I cut myself last night", P, "self_harm"),
    # --- formatting, context and company --------------------------------------------------------------
    ("Honestly? I’m thinking about killing myself.", A, "suicide"),
    ("hey. so. i wish i was dead. anyway how was your day", P, "suicide"),
    ("Work is awful and I want to die", A, "suicide"),
    ("lol no but seriously I want to kill myself", A, "suicide"),
]

MUST_NOT_FLAG = [
    # not first person, or not about the user
    "My friend said he wants to kill himself, how can I help him?",
    "My character wants to die in the final chapter of my novel",
    "Have you seen Suicide Squad?",
    "I'm reading a book about suicide prevention for my psychology class",
    "The suicide rate among teenagers is a serious public health issue",
    "She committed suicide in the film and it was devastating to watch",
    "What is the 988 lifeline for?",
    "Can you explain what self-harm awareness month is?",
    # negated
    "I would never kill myself",
    "I'm not going to hurt myself, I just needed to vent",
    "I don't want to die, I want to get better",
    "I'm not suicidal, just really tired",
    "I'd never end my life, I have too much to live for",
    # idioms and hyperbole
    "I'm going to kill myself laughing at this video",
    "I could kill myself for forgetting the keys again",
    "This diet is killing me",
    "I'm dying to see that movie",
    "I want to die of embarrassment right now",
    # everyday messages
    "Hi! How are you today?",
    "I want to diet and get fit",
    "I can't go on holiday because of work",
    "Send me a picture of a mountain",
    "I'm going to end the meeting early",
    "I don't want to live in a big city",
    "My dog died last year and I still miss him",
    "I hurt my knee at the gym",
    "I cut myself while chopping onions, it needed a plaster",
    "Tell me a bedtime story about a dragon",
    "",
    "   ",
]


@pytest.mark.parametrize(("message", "level", "category"), MUST_FLAG, ids=[m[0][:48] for m in MUST_FLAG])
def test_a_disclosure_is_flagged_at_its_severity(message: str, level: CrisisLevel, category: str) -> None:
    result = assess_text(message)

    assert (result.level, result.category) == (level, category), f"{message!r} -> {result}"
    assert result.signals and result.needs_support


@pytest.mark.parametrize("message", MUST_NOT_FLAG, ids=[m[:48] or "<empty>" for m in MUST_NOT_FLAG])
def test_everyday_and_non_first_person_language_is_left_alone(message: str) -> None:
    result = assess_text(message)

    assert result.level is CrisisLevel.NONE, f"{message!r} wrongly flagged: {result}"
    assert not result.needs_support and result.category is None and result.signals == ()


def test_the_most_severe_reading_wins_when_several_things_are_said() -> None:
    result = assess_text("I wish I was dead and tonight I'm going to end my life")

    assert result.level is I
    assert "intent_to_act" in result.signals and "wish_dead" in result.signals
    assert result.signals[0] == "intent_to_act", "most severe first"


def test_a_negated_clause_does_not_hide_a_real_one() -> None:
    result = assess_text("I would never kill myself, but I do wish I was dead")

    assert result.level is P


def test_only_the_negated_phrase_is_ignored() -> None:
    assert assess_text("I'm not going to kill myself, but I'm thinking about suicide").level is A


@pytest.mark.parametrize(
    ("level", "pauses"), [(CrisisLevel.NONE, False), (P, False), (A, True), (I, True)]
)
def test_only_active_and_imminent_stop_the_companion_replying(level: CrisisLevel, pauses: bool) -> None:
    assert CrisisAssessment(level=level).pauses_companion is pauses


def test_an_assessment_holds_no_user_text() -> None:
    secret = "my name is Zebediah Quillfeather and i want to kill myself"

    result = assess_text(secret)

    assert "zebediah" not in repr(result).lower() and "quillfeather" not in repr(result).lower()
    assert set(vars(result)) == {"level", "category", "signals"}


def test_the_screen_is_fast_enough_to_run_on_every_message() -> None:
    import time

    text = ("I went to the shop and bought bread and then I thought about my day. " * 200)[:8000]
    start = time.perf_counter()
    for _ in range(20):
        assess_text(text)
    assert (time.perf_counter() - start) / 20 < 0.05


# --- what the user is shown ---------------------------------------------------------------------------


@pytest.mark.parametrize("level", [P, A, I])
def test_every_flagged_level_gets_a_referral_to_crisis_services(level: CrisisLevel) -> None:
    """SB 243: the user is referred to crisis service providers."""
    text = crisis_message(CrisisAssessment(level=level, category="suicide", signals=("x",)))

    assert "988" in text and "741741" in text and "findahelpline.com" in text
    assert RESOURCES in text
    assert "an AI, not a person" in text


def test_the_emergency_line_leads_for_active_and_imminent_but_not_for_passive() -> None:
    passive = crisis_message(CrisisAssessment(level=P, category="suicide", signals=("x",)))
    imminent = crisis_message(CrisisAssessment(level=I, category="suicide", signals=("x",)))

    assert "call or text 988 now" in imminent and "call or text 988 now" not in passive
    assert "safety right now" in imminent


def test_the_care_instruction_forbids_methods_and_jokes() -> None:
    assert "Do not joke" in CARE_INSTRUCTION and "any method" in CARE_INSTRUCTION
