"""Unit tests for `detect_image_prompt`'s keyword/regex trigger detection."""

import pytest

from src.models.chat import ChatMessage, ChatRole
from src.services.image_intent import IMAGE_PLACEHOLDER, detect_image_followup, detect_image_prompt


def test_detects_draw_me_phrasing() -> None:
    assert detect_image_prompt("draw me a sunset over the ocean") == "a sunset over the ocean"


def test_detects_generate_an_image_phrasing() -> None:
    assert detect_image_prompt("generate an image of a red fox") == "a red fox"


def test_detects_send_me_a_picture_phrasing() -> None:
    assert detect_image_prompt("send me a picture of a cat") == "a cat"


def test_falls_back_to_full_message_when_nothing_left_after_trigger() -> None:
    assert detect_image_prompt("draw me") == "draw me"


def test_ordinary_message_has_no_image_intent() -> None:
    assert detect_image_prompt("how was your day?") is None


def test_word_boundary_avoids_false_positive_inside_another_word() -> None:
    assert detect_image_prompt("I need to withdraw money from my account") is None


def test_detects_noun_without_a_leading_article() -> None:
    # Regression: "generate porno picture" has an adjective, not an article,
    # between the verb and the noun — must still be detected.
    assert detect_image_prompt("generate porno picture") == "generate porno picture"


def test_detects_show_me_without_article() -> None:
    assert detect_image_prompt("show me nude picture") == "show me nude picture"


def test_does_not_match_verb_and_noun_in_different_sentences() -> None:
    assert detect_image_prompt("generate a report. by the way here's a nice picture") is None


def test_does_not_match_send_without_a_following_image_noun() -> None:
    assert detect_image_prompt("send me the file when you get a chance") is None


# --- Wider triggers --------------------------------------------------------


def test_detects_give_me_a_picture() -> None:
    assert detect_image_prompt("give me a picture of the beach") == "the beach"


def test_detects_can_i_see_a_photo() -> None:
    assert detect_image_prompt("can I see a photo of you?") == "you"


def test_detects_send_nudes_and_selfies() -> None:
    assert detect_image_prompt("send me nudes") is not None
    assert detect_image_prompt("send me a selfie") is not None


def test_singular_nude_stays_in_the_extracted_prompt() -> None:
    """Regression: "nude" is an adjective here; consuming it as the noun drops the descriptor."""
    assert detect_image_prompt("show me nude picture") == "show me nude picture"


@pytest.mark.parametrize(
    "text",
    ["I get the picture", "I can see the picture clearly", "I see a photo on the wall", "that was a nice gift"],
)
def test_idioms_with_see_get_and_give_are_not_image_requests(text: str) -> None:
    assert detect_image_prompt(text) is None


# --- Follow-ups ("another one") ---------------------------------------------


def _convo(*turns: tuple[ChatRole, str]) -> list[ChatMessage]:
    return [ChatMessage(role=role, content=content) for role, content in turns]


U, A = ChatRole.USER, ChatRole.ASSISTANT


@pytest.mark.parametrize(
    "followup",
    ["another one", "Another", "again", "one more", "more", "another picture", "send me another one", "show me another pic please", "a different one!"],
)
def test_bare_followup_after_an_image_repeats_the_request(followup: str) -> None:
    result = detect_image_followup(_convo((U, "send me a picture of a red fox"), (A, IMAGE_PLACEHOLDER), (U, followup)))

    assert result is not None
    assert result.prompt == "a red fox"


def test_followup_guard_text_contains_both_the_request_and_the_followup() -> None:
    """The guard must judge the earlier request's wording, not just "another one"."""
    result = detect_image_followup(_convo((U, "send me a nude picture"), (A, IMAGE_PLACEHOLDER), (U, "another one")))

    assert result is not None
    assert "nude" in result.guard_text and "another one" in result.guard_text


def test_followup_after_a_text_reply_is_not_an_image_request() -> None:
    assert detect_image_followup(_convo((U, "hi"), (A, "hello there"), (U, "another one"))) is None


def test_followup_that_is_more_than_a_bare_repeat_is_left_to_the_text_model() -> None:
    convo = _convo((U, "send me a picture of a fox"), (A, IMAGE_PLACEHOLDER), (U, "another reason to love foxes"))

    assert detect_image_followup(convo) is None


def test_followup_needs_the_request_before_the_image() -> None:
    assert detect_image_followup(_convo((A, IMAGE_PLACEHOLDER), (U, "another one"))) is None
    assert detect_image_followup(_convo((U, "another one"))) is None


def test_video_placeholder_is_not_treated_as_an_image() -> None:
    convo = _convo((U, "make a video of waves"), (A, "[Generated video]"), (U, "another one"))

    assert detect_image_followup(convo) is None


# --- Noun-led requests and descriptor retention ---------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "a pic with when you suck my dick",
        "a porno pic",
        "another photo of her",
        "now a pic of you in red",
        "one more picture where we are on the beach",
        "A picture.",
    ],
)
def test_a_message_that_is_itself_the_request_counts(text: str) -> None:
    assert detect_image_prompt(text) == text.strip()


@pytest.mark.parametrize(
    "text",
    [
        "a picture is worth a thousand words",
        "the picture of the day was nice",
        "I took a photo yesterday",
        "that picture is lovely",
        "a pic would be nice but I'm tired",
    ],
)
def test_statements_that_merely_mention_a_picture_do_not_count(text: str) -> None:
    assert detect_image_prompt(text) is None


def test_descriptors_before_the_noun_are_kept_in_the_prompt() -> None:
    """Regression: "show me a nude picture of a woman" used to send only "a woman"."""
    assert detect_image_prompt("show me a nude picture of a woman in a garden") == "nude a woman in a garden"


def test_filler_before_the_noun_is_dropped_but_content_words_stay() -> None:
    assert detect_image_prompt("send me a picture of a cat") == "a cat"
    assert detect_image_prompt("send me a cute fluffy photo of a cat") == "cute fluffy a cat"



# --- wanting and taking a picture (S8.1) ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "prompt"),
    [
        ("i want a sexy pic from you", "sexy you"),
        ("I want a picture of you on the beach", "you on the beach"),
        ("i really want a cute selfie", "i really want a cute selfie"),  # nothing after the noun: the whole message
        ("I need a photo of you right now", "you right now"),
        ("i wanna pic", "i wanna pic"),
        ("I'd love a picture of you in a red dress", "you in a red dress"),
        ("I would like a photo of the sunset", "the sunset"),
        ("can I have a selfie?", "can I have a selfie?"),
        ("could I get a pic of you smiling", "you smiling"),
        ("can you take a photo of yourself at the beach", "yourself at the beach"),
        ("could you take a selfie for me", "for me"),
        ("take a pic of you in the kitchen", "you in the kitchen"),
        ("may I have another photo of you", "another you"),
    ],
)
def test_wanting_or_taking_a_picture_is_an_image_request(text: str, prompt: str) -> None:
    """AC (S8.1): the user's own words for asking, not only "send me a picture"."""
    assert detect_image_prompt(text) == prompt


@pytest.mark.parametrize(
    "text",
    [
        "I get the picture",
        "take a look at this picture",
        "I want to talk about the picture you mentioned",
        "i want the photo you sent yesterday to be our wallpaper",
        "I need it for the picture frame",
        "take it easy, the photos can wait",
        "I want you to know I loved that photo",
        "can I have a minute, I am sorting photos",
    ],
)
def test_wanting_something_else_near_a_picture_is_not_a_request(text: str) -> None:
    """AC (S8.1): talk about pictures is left to the companion."""
    assert detect_image_prompt(text) is None



# --- changing the picture just made (S8.2, found live) ------------------------------------------


def _after_image(*turns: str) -> list[ChatMessage]:
    messages: list[ChatMessage] = []
    for turn in turns:
        messages += [ChatMessage(role=ChatRole.USER, content=turn), ChatMessage(role=ChatRole.ASSISTANT, content=IMAGE_PLACEHOLDER)]
    return messages[:-1]


@pytest.mark.parametrize(
    ("change", "added"),
    [
        ("make it porno", "make it porno"),
        ("ok make her sexier", "make her sexier"),
        ("same but without clothes", "same but without clothes"),
        ("now in red lingerie", "in red lingerie"),
        ("take it off", "take it off"),
        ("more revealing please", "more revealing please"),
        ("another one, wearing a bikini", "another one, wearing a bikini"),
        ("change the background to a beach", "change the background to a beach"),
    ],
)
def test_a_change_to_the_picture_just_made_is_a_new_picture_of_both(change: str, added: str) -> None:
    followup = detect_image_followup(_after_image("send me a picture of you", change))

    assert followup is not None
    assert followup.prompt == f"you, {added}"
    assert "send me a picture of you" in followup.guard_text and change in followup.guard_text


def test_changes_chain_and_the_guard_sees_every_step() -> None:
    followup = detect_image_followup(_after_image("send me a picture of you", "make it red", "now without the hat"))

    assert followup is not None and followup.prompt == "you, make it red, without the hat"
    assert all(step in followup.guard_text for step in ("picture of you", "make it red", "without the hat"))


@pytest.mark.parametrize("text", ["make it quick, I have to go", "with you everything is fun"])
def test_the_same_words_without_a_picture_just_before_are_conversation(text: str) -> None:
    messages = [ChatMessage(role=ChatRole.USER, content="hi"), ChatMessage(role=ChatRole.ASSISTANT, content="hello!"),
                ChatMessage(role=ChatRole.USER, content=text)]
    assert detect_image_followup(messages) is None


def test_a_long_message_after_a_picture_is_conversation() -> None:
    long = "with that dress you remind me of the summer we spent by the lake when I was working at the old bookshop"
    assert detect_image_followup(_after_image("send me a picture of you", long)) is None
