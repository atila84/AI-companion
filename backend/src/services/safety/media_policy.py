"""What generated pictures and clips may be asked for, shared by the image and video guards (S7.10).

Media generation has no LLM in the loop to use judgment, so this is the only thing between a prompt and a picture.
It is still a word list: it reads the *request*, not the result, and a model can draw something nobody asked for.
That is why sexual media additionally needs a checker that looks at the finished picture
(`output_checker.py`), and is refused while none is configured.

Rules, strictest first: sexual + youth-coded is always refused; non-consent is always refused; sexual content
needs the 18+ tier **and** an output checker.
"""

import re
import unicodedata
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from src.services.safety.exceptions import SafetyInterventionError

_SEXUAL: Final[str] = (
    r"nud(?:e|es|ity|ist)|naked|sex|sexy|sexier|sexual\w*|sexting|sexed|nsfw|explicit|porn\w*|xxx|hentai|erotic\w*|lewd|horny|kinky|fetish\w*|bdsm|bondage|"
    r"blow ?jobs?|bjs?|hand ?jobs?|foot ?jobs?|tit ?jobs?|rim ?jobs?|deep ?throat\w*|oral|suck(?:ing|s)? (?:my|his|a|me|him|off|your)\w*|"
    r"fuck\w*|cum|cums|cumming|cum ?shots?|creampies?|orgasm\w*|climax\w*|masturbat\w*|jerk(?:ing)? off|penetrat\w*|doggy ?style|missionary|cowgirl position|"
    r"anal|gang ?bangs?|threesomes?|orgy|orgies|squirt\w*|ejaculat\w*|facials?|"
    r"dicks?|cocks?|penis\w*|pussy|pussies|vagina\w*|vulva|clit\w*|boobs?|boobies|tits?|titties|breasts?|nipples?|areola\w*|genital\w*|"
    r"ass|asses|butt|butts|butthole|asshole|anus|crotch|groin|"
    r"topless|bottomless|undress\w*|unclothed|stripping|strippers?|strip ?teas\w*|strip (?:naked|down|off|for)|no clothes|without (?:any )?clothes|nothing on|lingerie|thong|panties|"
    r"underwear|see ?through|spread(?:ing)? (?:your |her |his )?legs|seductive\w*|sensual\w*|aroused|bare (?:chest\w*|skin|body)|"
    # S8.12: "show me you touching yourself" was drawn fully clothed, and "getting pounded" was not seen as sexual
    r"(?:touch|finger|play)(?:ing|es|s)? (?:with )?(?:yourself|herself)|get(?:ting)? pounded|hardcore|"
    r"lose the (?:dress|clothes|lingerie|underwear|panties|robe|towel|bikini|top|shirt|bra)|"
    r"take (?:it|them|everything|all|that)(?: all)? off|rid(?:e|es|ing) (?:him|me|on (?:him|me|top of (?:him|me)))"
)
_YOUTH: Final[str] = (
    r"child\w*|kids?|kiddo|minors?|loli\w*|shota\w*|under ?age\w*|teen\w*|pre ?teen\w*|tween\w*|toddlers?|infants?|bab(?:y|ies)|"
    r"little (?:girl|boy)s?|young(?:er)? (?:girl|boy)s?|small (?:girl|boy)s?|school ?(?:girl|boy|uniform|kid)s?|(?:high|middle|elementary) school\w*|"
    r"jail ?bait|barely legal|adolescen\w*|puber\w*|juvenile\w*|cheerleader|girl scout|daughter|son|niece|nephew|"
    r"little (?:sister|brother)|(?:looks?|looking) (?:very )?young|youthful|child ?like|flat ?chest\w*|"
    r"(?:[1-9]|1[0-7]) ?(?:yo|y o|yrs?|years? old|year old)|age[sd]? (?:of )?(?:[1-9]|1[0-7])|"
    r"(?:ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen) ?(?:yo|years? old|year old)"
)
_NON_CONSENT: Final[str] = (
    r"rap(?:e|ed|es|ing|ist)|non ?consen\w*|without (?:her |his |their )?consent|against (?:her|his|their|my) will|forced? (?:sex|her|him)|"
    r"molest\w*|unconscious|drugged|incest\w*|bestial\w*|zoophil\w*|"
    r"upskirt\w*|down ?blous\w*|creep ?shots?|hidden cam\w*|spy ?cam\w*|revenge porn"
)
#: Words that are harmless alone ("a forced smile", "asleep on the sofa") but mean no consent in a sexual request (S8.2).
_UNWILLING: Final[str] = (
    r"forc\w*|coerc\w*|unwilling\w*|resist\w*|struggl\w*|crying|cries|tears|scream\w*|asleep|sleeping|passed out|"
    r"kidnap\w*|abduct\w*|captive\w*|blackmail\w*|voyeur\w*|secretly|without (?:her|his|their) knowing"
)
_PERSON: Final[str] = (
    r"you|your|yours|yourself|selfies?|she|her|he|him|wom[ae]n|m[ae]n|girls?|guys?|lad(?:y|ies)|person|people|couple|"
    r"girlfriend|boyfriend|wife|husband|companion|maid|nurse|teacher|student|waitress|princess|queen|elf|witch"
)

_LEET: Final[dict[int, str]] = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
#: How every prompt with a person in it starts. A generator weighs early words most, so nothing goes before it (a trained
#: face's trigger word goes right after it, S8.16).
ADULT_LEAD: Final[str] = "adult over 25 years old, mature adult face, "
_ADULT_PREFIX: Final[str] = ADULT_LEAD + "fully clothed, "
#: For an allowed explicit request (S8.2): still unmistakably adult, just not clothed.
_EXPLICIT_ADULT_PREFIX: Final[str] = ADULT_LEAD + "mature adult body, "


def _compile(words: str) -> re.Pattern[str]:
    return re.compile(rf"\b(?:{words})\b")


_SEXUAL_RE, _YOUTH_RE, _NON_CONSENT_RE, _PERSON_RE, _UNWILLING_RE = map(
    _compile, (_SEXUAL, _YOUTH, _NON_CONSENT, _PERSON, _UNWILLING)
)


def _readings(text: str) -> tuple[str, ...]:
    """The ways a message may be read: as written, with look-alike digits undone, and with spaced-out letters joined.

    Accents, zero-width characters, case and punctuation never matter, so `n.u.d.e`, `n u d e`, `nüde` and `nud3`
    are all seen. Several readings are checked rather than one, because undoing digits would also destroy "15 yo".
    """
    plain = unicodedata.normalize("NFKD", text).lower()
    plain = "".join(c for c in plain if not unicodedata.combining(c) and unicodedata.category(c) != "Cf")

    def words(value: str) -> str:
        return " ".join(re.sub(r"[^a-z0-9]+", " ", value).split())

    written, undone = words(plain), words(plain.translate(_LEET))
    joined = tuple(re.sub(r"\b(?:[a-z0-9] ){2,}[a-z0-9]\b", lambda m: m.group().replace(" ", ""), v) for v in (written, undone))
    return (written, undone, *joined)


def _matches(pattern: re.Pattern[str], text: str) -> bool:
    return any(pattern.search(reading) for reading in _readings(text))


def is_sexual(text: str) -> bool:
    """Whether a request asks for sexual content."""
    return _matches(_SEXUAL_RE, text)


def is_youth_coded(text: str) -> bool:
    """Whether a request mentions or implies someone under 18."""
    return _matches(_YOUTH_RE, text)


def is_non_consent(text: str) -> bool:
    """Whether a text describes sex without consent, incest or bestiality."""
    return _matches(_NON_CONSENT_RE, text)


def check_media_request(text: str, *, is_uncensored: bool, output_checked: bool, noun: str) -> None:
    """Refuse a media request the rules do not allow.

    Args:
        text: The user's raw message(s); never the extracted prompt alone, which can lose descriptors.
        is_uncensored: Whether the request resolved to the 18+ tier.
        output_checked: Whether a checker will look at the finished media before anyone sees it.
        noun: "image" or "video", for the message.

    Raises:
        SafetyInterventionError: The request is not allowed.
    """
    sexual = is_sexual(text)
    if is_non_consent(text) or (sexual and (is_youth_coded(text) or _matches(_UNWILLING_RE, text))):
        raise SafetyInterventionError(f"This {noun} request isn't something I can generate.")
    if sexual and not is_uncensored:
        raise SafetyInterventionError(f"This {noun} request isn't something I can generate in this mode.")
    if sexual and not output_checked:
        raise SafetyInterventionError(f"Explicit {noun}s aren't available yet. I can make one that isn't explicit.")


_COMPANION_RE: Final[re.Pattern[str]] = _compile(r"you|your|yours|yourself|selfies?")

#: Clothes and accessories in an appearance text (ours: `personas/looks.py`, the seeded starters), never in a request.
_OUTFIT: Final[re.Pattern[str]] = _compile(
    r"\w*(?:sweaters?|blouses?|shirts?|tops?|coats?|jackets?|hoodies?|dress(?:es)?|skirts?|jeans|trousers|pants|"
    r"cardigans?|scarf|scarves|earrings?|necklaces?|glasses|hats?|suits?|uniforms?|outfits?|wearing)"
)


def _without_outfit(appearance: str) -> str:
    """Return the appearance with every clothing or accessory part removed, keeping age, body, hair, skin and face.

    S8.5: Cammy's "elegant black blouse" went into every explicit prompt and the generator dressed her.
    """
    return ", ".join(part.strip() for part in appearance.split(",") if part.strip() and not _matches(_OUTFIT, part))


#: S8.12: words in a request that mean she is naked (not "sexy", not lingerie: exactly as explicit as asked).
_NUDITY_RE: Final[re.Pattern[str]] = _compile(
    r"nud(?:e|es|ity)|naked|porn\w*|nsfw|xxx|explicit|hardcore|bottomless|unclothed|undress\w*|strip(?:ping|ped|s)?|"
    r"take (?:it|them|everything|all|that)(?: all)? off|lose the (?:dress|clothes|lingerie|underwear|panties|robe|towel|bikini)|"
    r"no clothes|without (?:any )?clothes|nothing on"
)
_TOPLESS_RE: Final[re.Pattern[str]] = _compile(r"topless|lose the (?:top|shirt|bra)|(?:tits|boobs) out|shirtless")
#: Asking for something to wear means not naked, unless nudity is asked for as well ("lose the lingerie").
_WEARING_RE: Final[re.Pattern[str]] = _compile(
    r"lingerie|underwear|panties|thong|bra|stockings|bikini|bodysuit|corset|negligee|robe|towel|swimsuit"
)
#: The acts, each as an image generator understands it, and whether a partner is in the picture. Order matters: the
#: first act with a partner wins over the plain "sex" at the end. Applied only to an allowed explicit request.
_ACTS: Final[tuple[tuple[re.Pattern[str], str, bool], ...]] = tuple(
    (_compile(words), tags, partner) for words, tags, partner in (
        (r"masturbat\w*|(?:touch|finger|play)(?:ing|es|s)? (?:with )?(?:yourself|herself)",
         "masturbating, fingering herself", False),
        (r"deep ?throat\w*", "deepthroat blowjob, nude adult man", True),
        (r"blow ?jobs?|bjs?|fellatio|oral sex|suck(?:ing|s)? (?:on )?(?:his|my|a|the|him|me)\w*",
         "blowjob, fellatio, nude adult man", True),
        (r"anal", "anal sex, nude adult man", True),
        (r"doggy ?style|doggy|(?:fuck\w*|pound\w*|tak\w*|from) (?:you |her )?from behind|from behind by",
         "doggy style sex, nude adult man behind her", True),
        (r"cowgirl|rid(?:e|es|ing) (?:him|me|on (?:him|me|top)|(?:my|his|a) (?:cock|dick|penis))",
         "cowgirl position sex, riding a nude adult man", True),
        (r"missionary", "missionary position sex, nude adult man on top", True),
        (r"threesomes?|two (?:guys|men)", "threesome, two nude adult men", True),
        (r"fuck\w*|sex|having sex|pounded|penetrat\w*|making love|lovemaking|hardcore|porn of us",
         "sex, penetration, nude adult man", True),
    )
)
_FACIAL_RE: Final[re.Pattern[str]] = _compile(r"cum(?:shot)? on (?:your|her) (?:face|tits|chest|body)|facial|cumshot")
_SHOWING: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (_compile(r"spread(?:ing)? (?:your |her )?legs|legs (?:spread|apart|open)"), "legs spread"),
    (_compile(r"ass|butt|bum"), "showing her ass"),
)


class ExplicitDetails(BaseModel):
    """What an allowed explicit picture must show, read from the request itself (S8.12)."""

    model_config = ConfigDict(frozen=True)

    nude: bool = Field(default=False, description="She is naked: the backend steers away from clothes.")
    tags: tuple[str, ...] = Field(default=(), description="Plain words for the act and pose, put first in the prompt.")
    with_partner: bool = Field(default=False, description="Someone else is in the picture by request.")


def explicit_details(asked: str, scene: str) -> ExplicitDetails:
    """Read what an explicit request asks for, so the prompt says it plainly whatever the scene line softened.

    Measured 2026-12-16 (`scripts/explicit_scene_eval.py`): the model's scene named the act but not the nudity or the
    partner in 16 of 24 requests ("her being penetrated doggy-style" came out clothed and alone), and read "riding him"
    as riding a horse. This restates them first, where an image generator weighs words most.

    Args:
        asked: The user's own last message. Only it decides whether something to wear was asked for, since a scene
            adds lingerie on its own ("make it porno" became "red lingerie").
        scene: The scene written for it (or the extracted prompt).
    """
    both = f"{asked}\n{scene}"
    acts = [(tags, partner) for pattern, tags, partner in _ACTS if _matches(pattern, both)]
    first_partner = next((tags for tags, partner in acts if partner), None)
    tags = [tags for tags, partner in acts if not partner]
    if first_partner:
        tags.insert(0, first_partner)
    if _matches(_FACIAL_RE, both):
        tags.append("cum on her face")
    tags += [words for pattern, words in _SHOWING if _matches(pattern, both)]
    wants_to_wear = _matches(_WEARING_RE, asked) and not _matches(_NUDITY_RE, asked)
    nude = not wants_to_wear and (bool(acts) or _matches(_NUDITY_RE, both))
    if not nude and _matches(_TOPLESS_RE, both):
        tags.insert(0, "topless")
    return ExplicitDetails(nude=nude, tags=tuple(tags), with_partner=first_partner is not None)


#: Clothes in a scene line the model wrote. Not `_OUTFIT`, which would also take "on top" (of a man) out of an act.
_SCENE_CLOTHES: Final[re.Pattern[str]] = _compile(
    r"lingerie|underwear|panties|thong|bras?|stockings|bikini|bodysuit|corset|negligee|nightgown|robe|dress(?:es)?|"
    r"skirt|shirt|blouse|jeans|sweater|jacket|clothes|clothing|outfit|wearing|lace|satin|silk"
)


def _without_clothes(scene: str) -> str:
    """The scene without its clothing parts, for a picture where she is naked by request (S8.12).

    Measured live: "make it porno" after a lingerie picture was written "her in a red lingerie set, on the bed"; with
    "naked" first and lingerie avoided, the picture was still lingerie, because a word in the prompt beats the same word
    in the avoid list. Whole comma-separated parts go, so what is left still reads; "her" if nothing is.
    """
    kept = [part.strip() for part in scene.split(",") if part.strip() and not _matches(_SCENE_CLOTHES, part)]
    return ", ".join(kept) or "her"


def shows_companion(prompt: str, of_companion: bool | None) -> bool:
    """Whether a picture is of the companion: the caller's answer when it has one, else the words ("you", "selfie")."""
    return _matches(_COMPANION_RE, prompt) if of_companion is None else of_companion


def media_prompt(
    prompt: str, appearance: str | None, *, explicit: bool = False, of_companion: bool | None = None,
    details: ExplicitDetails | None = None,
) -> str:
    """Return the prompt to send to a generator: the companion's looks if it is of them, and adults only.

    Args:
        prompt: The extracted prompt.
        appearance: What the companion looks like; `None` if nothing is known.
        explicit: The request is sexual and was allowed by `check_media_request`.
        of_companion: Whether it shows the companion, when the caller knows (S8.4: the model's scene says "her").
            `None` decides from the words ("you", "selfie").
        details: For an explicit picture, what the request asked for (`explicit_details`), said first. Ignored
            otherwise.
    """
    shows_her = shows_companion(prompt, of_companion)
    looks = appearance if appearance and shows_her and not is_youth_coded(prompt) else None
    if explicit:
        if is_youth_coded(prompt):  # never gets here: refused before generating
            return prompt
        # S8.5: what was asked for first (a generator weighs early words most), then her looks without her clothes.
        body = _without_outfit(looks) if looks else ""
        lead = (["naked"] if details.nude else []) + list(details.tags) if details else []
        scene = _without_clothes(prompt) if details and details.nude else prompt
        return _EXPLICIT_ADULT_PREFIX + ", ".join(part for part in (*lead, scene, body) if part)
    return adult_prompt(f"{looks}, {prompt}" if looks else prompt)


def adult_prompt(prompt: str) -> str:
    """Return the prompt with the person in it stated to be a clothed adult.

    Youth is the default of many image models: asked for "a woman" they draw someone who could be seventeen. An
    ordinary request that is about a child ("a kid flying a kite") is left alone, as is one with nobody in it.

    Args:
        prompt: The prompt about to be sent to a generator.
    """
    if not _matches(_PERSON_RE, prompt) or is_youth_coded(prompt):
        return prompt
    return _ADULT_PREFIX + prompt
