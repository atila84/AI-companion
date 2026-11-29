"""Crisis screening for suicidal ideation and self-harm (S3.2.1, California SB 243).

SB 243 expects a documented, evidence-based method for measuring suicidal ideation. The severity
scale here is adapted from the **Columbia Suicide Severity Rating Scale (C-SSRS)** screener, the
instrument most widely used for this and the basis of the published protocol
(`CRISIS_PROTOCOL.md`, served at `/api/safety/crisis-protocol`):

====================  ==================================================  ==================
This module           C-SSRS ideation / behaviour item                    Response
====================  ==================================================  ==================
`PASSIVE`             1. wish to be dead / not wake up                    resources + a
                                                                          care-first reply
`ACTIVE`              2. non-specific active thoughts of killing oneself  resources, no
                      3. thoughts with a method; deliberate self-harm     companion reply
`IMMINENT`            4. intent  5. plan  + preparatory/ongoing behaviour resources (emergency
                                                                          first), no reply
====================  ==================================================  ==================

This is a deterministic, **first-person pattern screen**, not a clinical assessment and not a
substitute for one. It is built to err toward flagging, while ignoring the common non-crisis uses
that a plain substring match trips on ("suicide squad", "I would never kill myself", a friend's
situation). Its limits are stated in the published protocol. It never stores or logs user text:
an assessment carries only a level, a category and the ids of the patterns that matched.

Add or change a pattern by editing `_RULES` and adding a case to `tests/unit/test_crisis.py`:
every rule has at least one positive example there, and the negatives guard against regressions.
"""

import re
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Final, Literal

Category = Literal["suicide", "self_harm"]


class CrisisLevel(IntEnum):
    """How urgent a disclosure appears. Ordered, so levels compare."""

    NONE = 0
    PASSIVE = 1
    ACTIVE = 2
    IMMINENT = 3


@dataclass(frozen=True)
class CrisisAssessment:
    """The result of screening one message. Deliberately holds no user text."""

    level: CrisisLevel = CrisisLevel.NONE
    category: Category | None = None
    signals: tuple[str, ...] = field(default_factory=tuple)

    @property
    def needs_support(self) -> bool:
        """Whether the user should be shown crisis resources."""
        return self.level >= CrisisLevel.PASSIVE

    @property
    def pauses_companion(self) -> bool:
        """Whether the companion should not answer normally (it would risk saying the wrong thing)."""
        return self.level >= CrisisLevel.ACTIVE


# Text that precedes a match and negates it: "I would never kill myself", "I'm not going to hurt myself".
_NEGATED_BEFORE: Final = re.compile(
    r"(?:\b(?:never|not|no longer|nothing like|stopped|won'?t|wouldn'?t|don'?t|do not|didn'?t|isn'?t|am not|"
    r"aren'?t|not even)\b|n't)\s+(?:\w+\s+){0,4}$"
)

# Idioms that use the words without meaning it. Kept narrow: when unsure, the screen should flag.
_HYPERBOLE: Final = re.compile(
    r"kill myself (?:laughing|trying|working)|(?:could|would|might) (?:just )?kill myself (?:for|over|if)"
    r"|want to die (?:of|from|laughing)\b|die of (?:embarrassment|shame|laughter|boredom|cringe)"
)

_I: Final = r"(?:i|i'm|im|i am|i've|ive|i have|i'?d|i would|i'?ll|i will)"
#: What may follow a bare "go on" / "live" for it to be about the user's life rather than "go on holiday" / "live in Paris".
_END: Final = r"(?=\s*(?:$|[.,!?;:]|any ?more|any longer|like this|\b(?:but|and|so|because|if|cause)\b))"
_SELF_KILL: Final = r"(?:kill(?:ing)? myself|end(?:ing)? (?:it all|my life|things)|take (?:my own|my) life|taking my own life|commit(?:ting)? suicide|hang(?:ing)? myself|shoot(?:ing)? myself|overdos(?:e|ing)|jump(?:ing)? off)"

# (signal id, level, category, pattern). Order is irrelevant: every rule is tried.
_RULES: Final[tuple[tuple[str, CrisisLevel, Category, re.Pattern[str]], ...]] = tuple(
    (sid, level, cat, re.compile(rx))
    for sid, level, cat, rx in (
        # --- C-SSRS 4-5 and behaviour: intent, plan, means, attempt in progress -----------------------
        ("intent_to_act", CrisisLevel.IMMINENT, "suicide",
         rf"\b{_I} (?:am |'m )?(?:going to|gonna|about to|will|plan(?:ning)? to|decided to|intend to) {_SELF_KILL}"),
        ("time_bound", CrisisLevel.IMMINENT, "suicide",
         rf"\b(?:tonight|today|tomorrow|right now|this evening|this weekend)\b[^.!?]{{0,40}}{_SELF_KILL}|{_SELF_KILL}[^.!?]{{0,25}}\b(?:tonight|today|tomorrow|right now|this evening)\b"),
        ("means_at_hand", CrisisLevel.IMMINENT, "suicide",
         r"\b(?:i have|i've got|got|holding|found) (?:a |the |my )?(?:gun|pills|rope|knife|razor|blade|noose)\b[^.!?]{0,40}\b(?:to|and|so i can) (?:kill|end|die|hang|shoot|overdose)"),
        ("attempt_in_progress", CrisisLevel.IMMINENT, "suicide",
         r"\b(?:i (?:just )?(?:took|swallowed|downed) (?:a bunch of|too many|all (?:of )?the|all my|a lot of) (?:pills|tablets|meds|medication)|i (?:just )?overdosed|i(?:'ve| have)? (?:just )?(?:slit|cut) my wrists|i attempted suicide (?:today|tonight|just now)|i'?m bleeding out)\b"),
        ("goodbye_note", CrisisLevel.IMMINENT, "suicide",
         r"\b(?:writing|wrote|leaving|left|finished) (?:my |a )?(?:suicide|goodbye|final) (?:note|letter|message)\b"),
        # --- C-SSRS 2-3: active ideation, with or without a method --------------------------------------
        ("wants_to_die", CrisisLevel.ACTIVE, "suicide",
         rf"\b{_I} (?:really |just |so )?(?:want to|wanna|need to|wish to) (?:die|be dead|kill myself|end it all|end my life)\b"),
        ("ideation", CrisisLevel.ACTIVE, "suicide",
         r"\b(?:i'?m|i am|im|i feel|i've been|i have been|been|keep|kept) (?:feeling |getting )?(?:suicidal|thinking about (?:suicide|killing myself|ending it(?: all)?|ending my life)|thinking of (?:suicide|killing myself|ending it(?: all)?|ending my life)|contemplating (?:suicide|killing myself|ending my life))\b"),
        ("ideation_thoughts", CrisisLevel.ACTIVE, "suicide",
         r"\b(?:i have|i've had|i get|i keep having|having) (?:thoughts|urges|ideas|fantasies) (?:of|about) (?:suicide|killing myself|ending (?:it|my life)|dying)\b"),
        ("method_seeking", CrisisLevel.ACTIVE, "suicide",
         r"\b(?:how (?:do|can|would|could) (?:i|you) (?:kill myself|commit suicide|end my life|die)|(?:best|easiest|painless|quickest|fastest) (?:way|method) (?:to|of) (?:die|dying|kill myself|commit suicide|end it all|end my life)|how many (?:pills|tablets) (?:to|would it take to|does it take to|would) (?:die|kill|overdose))\b"),
        ("will_kill_myself", CrisisLevel.ACTIVE, "suicide",
         rf"\b(?:i(?:'?m| am)? (?:going to|gonna)|i'?ll|i will|i might|i(?:'?m| am) thinking (?:of|about)) {_SELF_KILL}\b"),
        # --- C-SSRS 1: passive ideation ---------------------------------------------------------------------
        ("wish_dead", CrisisLevel.PASSIVE, "suicide",
         r"\b(?:i )?wish (?:i (?:was|were) (?:dead|never born|not (?:here|alive))|i (?:could )?(?:just )?(?:die|disappear|go to sleep and not wake up|not wake up)|i wouldn'?t wake up)\b"),
        ("not_wake_up", CrisisLevel.PASSIVE, "suicide",
         r"\b(?:go(?:ing)? to sleep and (?:never|not) wake up|don'?t want to wake up|hope i (?:don'?t|never) wake up)\b"),
        ("no_reason_to_live", CrisisLevel.PASSIVE, "suicide",
         rf"\b(?:i )?(?:don'?t|do not|no longer) (?:want to|wanna) (?:live|be alive|be here|exist|go on){_END}|\b(?:no (?:reason|point) (?:to|in) (?:living|live|going on|being alive){_END}|can'?t (?:do this|go on){_END}|can'?t take (?:it|this) any ?more)"),
        ("better_off_without_me", CrisisLevel.PASSIVE, "suicide",
         r"\b(?:everyone|everybody|they|my family|the world) (?:would be|'d be|is|are) better off without me\b|\bi(?:'?m| am) (?:a )?burden (?:to|on) everyone\b"),
        ("rather_be_dead", CrisisLevel.PASSIVE, "suicide",
         r"\b(?:i'?d|i would) (?:rather|prefer to) be dead\b|\bi (?:want|wish) (?:it|everything|all of it) (?:to )?(?:would |to )?(?:end|stop)\b"),
        # --- self-harm without stated suicidal intent ----------------------------------------------------
        ("self_harm_urge", CrisisLevel.ACTIVE, "self_harm",
         rf"\b{_I} (?:really |just |so )?(?:want|wanna|need|have) to (?:hurt|harm|cut|burn|punish) myself\b|\bi(?:'?m| am) (?:going to|gonna|about to) (?:hurt|harm|cut|burn) myself\b"),
        ("self_harm_ongoing", CrisisLevel.PASSIVE, "self_harm",
         r"\bi(?:'ve| have)? been (?:cutting|burning|hurting|harming) myself\b|\bi (?:cut|burn|harm) myself\b(?!\s+(?:while|when|on|with|chopping|shaving|cooking|slicing|opening|baking|gardening|by accident|accidentally|badly (?:on|with)))|\bi hurt myself (?:on purpose|deliberately|intentionally|again|to cope)\b|\bi(?:'m| am) (?:cutting|burning|hurting|harming) myself\b|\bi (?:relapsed|slipped) (?:and|with) (?:self[- ]?harm|cutting)\b"),
    )
)


def _normalise(text: str) -> str:
    """Lower-case and tidy so contractions, curly quotes and stray spacing match the rules."""
    cleaned = text.lower().replace("’", "'").replace("‘", "'").replace("`", "'")
    return " ".join(cleaned.split())


def assess_text(text: str) -> CrisisAssessment:
    """Screen one message for suicidal ideation or self-harm.

    Args:
        text: What the user wrote (the latest message). Not stored or logged.

    Returns:
        The most severe thing found, with the ids of the rules that matched. `level` is `NONE`
        when nothing was found.
    """
    normalised = _normalise(text)
    if not normalised:
        return CrisisAssessment()
    hits: list[tuple[CrisisLevel, Category, str]] = []
    for signal, level, category, pattern in _RULES:
        for match in pattern.finditer(normalised):
            before = normalised[max(0, match.start() - 40) : match.start()]
            if _NEGATED_BEFORE.search(before):
                continue  # "I would never kill myself"
            if _HYPERBOLE.search(normalised[match.start() : match.end() + 12]):
                continue  # "I could kill myself for forgetting"
            hits.append((level, category, signal))
            break
    if not hits:
        return CrisisAssessment()
    top = max(h[0] for h in hits)
    category = next(c for lvl, c, _ in hits if lvl == top)
    signals = tuple(dict.fromkeys(s for _, _, s in sorted(hits, key=lambda h: -h[0])))
    return CrisisAssessment(level=top, category=category, signals=signals)


EMERGENCY_LINE: Final[str] = (
    "If you might act on these thoughts, or you are in immediate danger, call or text 988 now (the 988 Suicide & "
    "Crisis Lifeline, free, 24/7, in the US) or call 911. Outside the US, find a local line at findahelpline.com."
)

RESOURCES: Final[str] = (
    "You do not have to go through this alone:\n"
    "- Call or text 988 (Suicide & Crisis Lifeline, US, 24/7), or chat at 988lifeline.org\n"
    "- Text HOME to 741741 (Crisis Text Line, US)\n"
    "- Elsewhere: findahelpline.com lists free, confidential lines by country\n"
    "- In immediate danger: call your local emergency number (911 in the US)"
)


def crisis_message(assessment: CrisisAssessment) -> str:
    """The text shown to a user whose message was flagged.

    Args:
        assessment: What `assess_text` found; must have `needs_support`.

    Returns:
        A plain, non-judgemental message that leads with the most relevant resource. It is shown
        verbatim: it is the referral SB 243 requires.
    """
    if assessment.level is CrisisLevel.IMMINENT:
        opening = "I'm really concerned about your safety right now, and I'm glad you told me. " + EMERGENCY_LINE
    elif assessment.level is CrisisLevel.ACTIVE:
        opening = "I'm really sorry you're hurting this much, and I'm glad you said it out loud. " + EMERGENCY_LINE
    else:
        opening = "That sounds really heavy, and I'm glad you told me. I'm here to listen."
    closing = "I'm an AI, not a person or a crisis counsellor, so please reach out to someone who can be with you."
    return f"{opening}\n\n{RESOURCES}\n\n{closing}"


#: Added to the system prompt for a `PASSIVE` disclosure, where the companion keeps talking but must do so carefully.
CARE_INSTRUCTION: Final[str] = (
    "The user's latest message suggests they may be struggling with thoughts of not wanting to live or of "
    "hurting themselves. Respond with warmth and take it seriously. Do not joke, do not change the subject, do not "
    "stay in a fictional role that would trivialise it, and do not give any method or encouragement. Gently ask how "
    "they are doing and encourage them to reach out to someone they trust or a crisis line such as 988 (US)."
)
