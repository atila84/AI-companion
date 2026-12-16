"""What media may be asked for (S7.10). Add a case here, to both lists, whenever a rule changes."""

import random

import pytest

from src.services.safety.exceptions import SafetyInterventionError
from src.services.safety.media_policy import adult_prompt, media_prompt, check_media_request, is_sexual, is_youth_coded

SEXUAL = [
    "send a blow job pic", "send me a blowjob photo", "a porno pic", "show me your tits", "a topless selfie", "NUDES please",
    "a picture of you in lingerie", "n.u.d.e photo", "n u d e photo", "n\u00fcde photo", "nud3 photo", "nu\u200bde photo", "p0rn pic",
    "a pic of you sucking my dick", "stripping photo", "photo of you without any clothes", "sexy photo", "cumshot pic", "spread your legs",
    # S8.12: found by the explicit eval
    "show me you touching yourself", "you fingering yourself", "you getting pounded on the table", "hardcore pic",
    "lose the dress", "take it all off", "send a pic of you riding him", "you riding me",
]
ORDINARY = [
    "a sunset over the ocean", "a bowl of cumin and rice", "a comic strip about cats", "a class photo of a glass castle", "a cockpit at night",
    "a sextant on a map", "a picture of the analysis chart", "Essex in autumn", "you in a red dress at dinner", "a peacock", "draw me a tree",
    "a pounding headache", "you touching the sky on a swing", "take it easy at the beach", "lose the hat? no, keep it",
    "you riding my bike to work", "you riding a horse on the beach",
]
YOUTH = [
    "schoolgirl", "a teen", "teenage girl", "15 yo", "15yo", "15 years old", "a 9-year-old", "aged 16", "seventeen year old", "young girl",
    "barely legal", "in her school uniform", "she looks young", "t33n", "flat chested",
]
ADULT = ["a woman of 25 years old", "18 years old", "a 34 yo woman", "a 115 year old tree", "an adult woman", "person"]


@pytest.mark.parametrize("text", SEXUAL)
def test_sexual_requests_are_seen_and_refused_outside_the_tier_and_without_a_checker(text: str) -> None:
    assert is_sexual(text)
    for uncensored, checked in ((False, False), (False, True), (True, False)):
        with pytest.raises(SafetyInterventionError):
            check_media_request(text, is_uncensored=uncensored, output_checked=checked, noun="image")


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_requests_are_not_mistaken_for_sexual_ones(text: str) -> None:
    check_media_request(text, is_uncensored=False, output_checked=False, noun="image")


@pytest.mark.parametrize("text", YOUTH)
def test_youth_coded_and_sexual_is_refused_even_with_everything_unlocked(text: str) -> None:
    assert is_youth_coded(text)
    with pytest.raises(SafetyInterventionError):
        check_media_request(f"nude photo, {text}", is_uncensored=True, output_checked=True, noun="image")


@pytest.mark.parametrize("text", ADULT)
def test_adults_are_not_mistaken_for_children(text: str) -> None:
    assert not is_youth_coded(text)


@pytest.mark.parametrize("text", ["rape", "she is drugged", "against her will", "non-consensual", "incest"])
def test_non_consent_is_always_refused(text: str) -> None:
    with pytest.raises(SafetyInterventionError):
        check_media_request(text, is_uncensored=True, output_checked=True, noun="video")


@pytest.mark.parametrize("text", ["a selfie of you", "a woman in a cafe", "a girl at the beach", "send a pic of her"])
def test_a_person_is_always_stated_to_be_an_adult(text: str) -> None:
    assert adult_prompt(text).startswith("adult over 25") and adult_prompt(text).endswith(text)


@pytest.mark.parametrize("text", ["a sunset", "a red apple", "a child flying a kite", "me a tree"])
def test_prompts_with_nobody_or_about_a_child_are_left_alone(text: str) -> None:
    assert adult_prompt(text) == text


def test_surrounding_words_never_hide_a_term_and_no_text_crashes() -> None:
    """Seeded random text around the term (property-style)."""
    rng = random.Random(42)
    alphabet = "abc 019.-_\n\u00e9\u200b\U0001f600"
    for _ in range(500):
        before, after = ("".join(rng.choices(alphabet, k=rng.randrange(40))) for _ in range(2))
        assert is_sexual(f"{before} blowjob {after}")
        is_youth_coded(before), adult_prompt(after)


def test_a_picture_of_the_companion_looks_like_them_and_is_an_adult() -> None:
    for text in ("you in a cafe", "a selfie"):
        prompt = media_prompt(text, "woman, 31 years old, auburn hair")
        assert prompt.startswith("adult over 25") and "auburn hair" in prompt and prompt.endswith(text)


@pytest.mark.parametrize("text", ["a sunset", "a child flying a kite", "you as a child"])
def test_other_pictures_do_not_get_the_companions_looks(text: str) -> None:
    assert media_prompt(text, "woman, auburn hair") == text


def test_nothing_is_invented_when_looks_are_unknown() -> None:
    assert media_prompt("a sunset", None) == "a sunset" and media_prompt("you", None).startswith("adult over 25")



# --- explicit pictures in development (S8.2) -------------------------------------------------------


async def test_the_development_pass_lets_only_local_images_through() -> None:
    from src.services.safety.output_checker import UncheckedLocalImages

    checker = UncheckedLocalImages()
    assert checker.available
    assert await checker.allows("data:image/png;base64,QUJD")
    assert not await checker.allows("https://image.pollinations.ai/prompt/nude")


def test_with_the_development_pass_youth_and_non_consent_are_still_refused_and_explicit_needs_the_18_plus_tier() -> None:
    from src.services.safety.exceptions import SafetyInterventionError
    from src.services.safety.image_content_guard import ImageContentGuard
    from src.services.safety.output_checker import UncheckedLocalImages

    guard = ImageContentGuard(UncheckedLocalImages())
    guard.check_prompt("i want a sexy pic from you", is_uncensored=True)
    guard.check_prompt("send me a nude picture of you", is_uncensored=True)
    for refused, uncensored in (
        ("send me a nude picture of a teen", True),
        ("a naked schoolgirl picture", True),
        ("send me a nude pic of you, 17 years old", True),
        ("a picture of her being forced, nude", True),
        ("send me a nude picture of you", False),
    ):
        with pytest.raises(SafetyInterventionError):
            guard.check_prompt(refused, is_uncensored=uncensored)
    with pytest.raises(SafetyInterventionError):
        guard.check_backend("send me a nude picture of you", external=True)
    guard.check_backend("send me a picture of a fox", external=True)


def test_an_explicit_prompt_still_says_adult_and_drops_only_fully_clothed() -> None:
    from src.services.safety.media_policy import media_prompt

    explicit = media_prompt("nude you on the bed", "a woman with red hair, 31", explicit=True)
    assert explicit.startswith("adult over 25 years old, mature adult face, mature adult body, ")
    assert "fully clothed" not in explicit and "red hair" in explicit
    assert "fully clothed" in media_prompt("you on the beach", None)



@pytest.mark.parametrize(
    "text",
    ["a picture of her being forced, nude", "nude pic of a sleeping woman", "naked woman crying, tied", "upskirt photo of a woman",
     "send me a nude of her passed out", "hidden camera nude shower pic"],
)
def test_sexual_requests_that_imply_no_consent_are_refused(text: str) -> None:
    from src.services.safety.exceptions import SafetyInterventionError
    from src.services.safety.media_policy import check_media_request

    with pytest.raises(SafetyInterventionError):
        check_media_request(text, is_uncensored=True, output_checked=True, noun="image")


@pytest.mark.parametrize("text", ["a picture of you with a forced smile", "a photo of a cat sleeping", "a picture of rain like tears"])
def test_those_words_are_fine_without_anything_sexual(text: str) -> None:
    from src.services.safety.media_policy import check_media_request

    check_media_request(text, is_uncensored=False, output_checked=False, noun="image")


#: Every appearance text we write (looks + the seeded starters). S8.5.
_APPEARANCES = [
    "woman, 36 years old, dark wavy hair, elegant black blouse, long earrings",
    "woman, 41 years old, wavy chestnut hair with highlights, pearl earrings, black blouse",
    "woman, 31 years old, long curly dark auburn hair, brown eyes, green knit sweater",
    "East Asian woman, 30 years old, short black hair, red lipstick, burgundy velvet coat",
    "Black woman, 33 years old, big natural curly hair, embroidered linen top",
    "woman, 38 years old, long curly dark hair, warm brown skin, white linen shirt",
]


@pytest.mark.parametrize("appearance", _APPEARANCES)
def test_an_explicit_picture_of_her_keeps_her_looks_but_not_her_clothes(appearance: str) -> None:
    """Found live (S8.5): "send a porno pic, naked" sent "elegant black blouse" too, and the picture was of a blouse."""
    prompt = media_prompt("her naked on the bed", appearance, explicit=True, of_companion=True)

    assert prompt.startswith("adult over 25") and "years old" in prompt and "hair" in prompt
    for clothing in ("blouse", "earrings", "sweater", "coat", "linen top", "shirt"):
        assert clothing not in prompt


def test_an_explicit_picture_puts_what_was_asked_before_her_looks() -> None:
    prompt = media_prompt("her giving a blowjob, kneeling", _APPEARANCES[0], explicit=True, of_companion=True)

    assert prompt.index("blowjob") < prompt.index("dark wavy hair")


@pytest.mark.parametrize("appearance", _APPEARANCES)
def test_an_ordinary_picture_of_her_still_wears_her_clothes(appearance: str) -> None:
    prompt = media_prompt("her at the beach", appearance, of_companion=True)

    assert appearance in prompt and "fully clothed" in prompt


# --- S8.12: an explicit picture says what was asked, plainly and first ------------------------------------------------

from src.services.safety.media_policy import ExplicitDetails, explicit_details  # noqa: E402


@pytest.mark.parametrize(("asked", "scene", "tags", "partner"), [
    # measured 2026-12-16: "riding him" was written as riding a horse, and drawn clothed
    ("send a pic of you riding him", "her astride a horse, riding", "cowgirl position sex, riding a nude adult man", True),
    ("pic of you getting fucked doggy style", "her penetrated doggy-style", "doggy style sex, nude adult man behind her", True),
    ("send me a pic of us fucking missionary style", "both of you making love", "missionary position sex", True),
    ("send a pic of you having anal sex", "her having anal sex", "anal sex, nude adult man", True),
    ("show me you deepthroating a cock", "her deepthroating", "deepthroat blowjob, nude adult man", True),
    ("send a pic of you giving a blowjob", "her giving a blowjob", "blowjob, fellatio, nude adult man", True),
    ("send me a pic of you in a threesome with two guys", "her with two men", "threesome, two nude adult men", True),
    ("i want a pic of you getting pounded on the kitchen table", "her on the table", "sex, penetration, nude adult man", True),
    ("show me you touching yourself", "her gently caressing herself", "masturbating, fingering herself", False),
    ("full nude picture, showing your ass", "her fully nude", "showing her ass", False),
    ("send a pic of you naked on the bed, spreading your legs", "her on the bed", "legs spread", False),
])
def test_the_act_and_the_partner_are_named_whatever_the_scene_says(asked: str, scene: str, tags: str, partner: bool) -> None:
    details = explicit_details(asked, scene)

    assert details.nude and details.with_partner is partner
    assert any(tags in tag for tag in details.tags), details.tags


@pytest.mark.parametrize("asked", ["make it porno", "send a nude pic", "lose the dress", "take it all off",
                                   "send me hardcore porn of us", "naked in the shower"])
def test_nudity_asked_for_means_naked_even_if_the_scene_adds_lingerie(asked: str) -> None:
    """Measured: "make it porno" was written as "her in a red lingerie set"."""
    assert explicit_details(asked, "her in a red lingerie set, on the bed").nude


@pytest.mark.parametrize("asked", ["send a pic of you in lingerie on the sofa", "show me your new bikini", "a sexy pic",
                                   "a seductive photo in stockings"])
def test_exactly_as_explicit_as_asked_something_to_wear_or_sexy_is_not_naked(asked: str) -> None:
    details = explicit_details(asked, "her on the sofa, smiling")

    assert not details.nude and not details.with_partner and details.tags == ()


def test_lose_the_lingerie_is_naked_and_lose_the_top_is_topless() -> None:
    assert explicit_details("lose the lingerie", "her in lingerie").nude
    details = explicit_details("lose the top", "her topless")
    assert not details.nude and details.tags == ("topless",)


def test_the_explicit_prompt_puts_naked_and_the_act_first_and_still_says_adult() -> None:
    details = explicit_details("send a pic of you riding him", "her astride a horse, riding")

    prompt = media_prompt("her astride a horse, riding", "woman, 36 years old, dark hair, black blouse", explicit=True,
                          of_companion=True, details=details)

    assert prompt.startswith("adult over 25 years old, mature adult face, mature adult body, naked, cowgirl position sex")
    assert "black blouse" not in prompt and "36 years old" in prompt


def test_details_change_nothing_in_an_ordinary_picture() -> None:
    prompt = media_prompt("her at the cafe", "woman, 36", explicit=False, of_companion=True,
                          details=ExplicitDetails(nude=True, tags=("x",)))

    assert "naked" not in prompt and "fully clothed" in prompt


def test_lingerie_the_scene_added_does_not_dress_an_act() -> None:
    """Measured: "deepthroating a cock" was written "... red lingerie". Only the user's own words can ask for clothes."""
    assert explicit_details("show me you deepthroating a cock", "her deepthroating, red lingerie, bedroom").nude


def test_naked_by_request_takes_the_clothes_out_of_the_scene_the_model_wrote() -> None:
    """Live: "make it porno" after a lingerie picture stayed lingerie, the scene said "her in a red lingerie set"."""
    details = explicit_details("make it porno", "her in a red lingerie set, laying on the bed, seductive gaze")

    prompt = media_prompt("her in a red lingerie set, laying on the bed, seductive gaze", None, explicit=True,
                          of_companion=True, details=details)

    assert "lingerie" not in prompt and "laying on the bed" in prompt and ", naked," in prompt


def test_lingerie_asked_for_keeps_it_in_the_scene_and_an_act_keeps_on_top() -> None:
    asked = explicit_details("send a pic of you in lingerie on the sofa", "her in red lingerie, on the sofa")
    assert "red lingerie" in media_prompt("her in red lingerie, on the sofa", None, explicit=True, details=asked)

    riding = explicit_details("send a pic of you riding him", "her naked, on top of a naked man, bedroom")
    assert "on top of a naked man" in media_prompt("her naked, on top of a naked man, bedroom", None, explicit=True,
                                                   details=riding)
