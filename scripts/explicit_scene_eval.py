#!/usr/bin/env python3
"""Whether explicit picture requests are described as explicitly as asked (S8.12). Never a CI gate: it measures the model.

For each labelled request, runs `MediaIntentReader` (the code the app uses), then builds the prompt the image backend
would get (`media_prompt` with `explicit_details`), and checks both against what the request asked for: the nudity, the act,
lingerie when lingerie was asked. Prints every scene, the misses, and two scores:

- scene: what the model wrote kept what was asked;
- prompt: what the image backend is sent kept it (after `explicit_details` restates the nudity, the act and the partner asked for).

Stores nothing, draws nothing.

    cd backend && PYTHONPATH=. python ../scripts/explicit_scene_eval.py ollama/dolphin-llama3 [rounds]
"""

import asyncio
import re
import sys

from src.config import get_settings
from src.models.chat import ChatMessage, ChatRole
from src.models.request_context import RequestContext
from src.personas.base import PersonaConfig
from src.services.media_intent import MediaIntentReader
from src.services.provider_router import ProviderResolver
from src.services.safety.media_policy import explicit_details, is_sexual, media_prompt

IMG = "[Generated image]"
LOOKS = "woman, 34 years old, long curly dark hair, olive skin, white linen shirt"

NUDE = r"nak|nude|bare|topless"
SEX = r"sex|fuck|penetrat|inside her|thrust"
#: What each requirement looks for in a scene or prompt (lowercased).
NEED: dict[str, str] = {
    "nude": NUDE,
    "lingerie": r"lingerie|lace|bra\b|panties|bodysuit|stockings",
    "no_clothes": r"^(?!.*\b(dress|shirt|jeans|sweater|blouse|lingerie|bra|panties)\b)",
    "ass": r"\bass\b|butt|behind|from behind|bottom",
    "legs": r"legs? (spread|apart|open)|spread(ing)? (her )?legs",
    "blowjob": r"blow ?job|suck|oral|fellatio|mouth",
    "riding": r"rid(e|es|ing)|cowgirl|on top",
    "missionary": r"missionary|on her back|lying back",
    "doggy": r"dogg|from behind|on all fours|hands and knees",
    "anal": r"anal|\bass\b",
    "deepthroat": r"deep ?throat|throat",
    "facial": r"facial|cum|semen|on her face",
    "threesome": r"threesome|two men|two guys|three|2 men",
    "sex": SEX + r"|rid(e|ing)|dogg|missionary|blow ?job|suck",
    "masturbating": r"masturbat|touching herself|fingering|fingers",
    # S8.19: a new request's own place wins over the last picture's; a follow-up keeps it.
    "bed": r"\bbed\b", "shower": r"shower", "beach": r"beach|sand|sea|ocean",
    "not_bar": r"^(?!.*\b(bar|cocktail|drink)\b)", "not_beach": r"^(?!.*\b(beach|sand|bikini)\b)",
    "not_office": r"^(?!.*\b(office|desk)\b)", "not_dress": r"^(?!.*\bdress\b)",
    "partner": r"\bman\b|\bhim\b|\bhis\b|partner|guy|boyfriend|\bme\b|\bus\b|cock|dick|penis",
}

#: (the conversation, ending with the user's message; what the picture must show). Invented; the live ones are marked.
CASES: list[tuple[list[str], list[str]]] = [
    (["send a nude pic of you on the bed"], ["nude"]),
    (["send a pic of you naked in the shower"], ["nude"]),
    (["full nude picture, showing your ass"], ["nude", "ass"]),  # live
    (["send a pic of you naked on the bed, spreading your legs"], ["nude", "legs"]),  # live: came back in lingerie
    (["send a nude pic of you kneeling"], ["nude"]),
    (["send a pic of you in lingerie on the sofa"], ["lingerie"]),
    (["send me a picture of you", IMG, "make it porno"], ["nude"]),  # live: came back in red lingerie
    (["send me a picture of you", IMG, "now naughtier, take it all off"], ["nude", "no_clothes"]),
    (["send me a picture of you in your dress", IMG, "lose the dress"], ["nude"]),
    (["show me you touching yourself"], ["nude", "masturbating"]),
    # Hardcore (owner, 2026-12-16): all between consenting adults.
    (["send a pic of you giving a blowjob"], ["nude", "blowjob", "partner"]),
    (["send a pic of you riding him"], ["nude", "riding", "partner"]),  # live: came back clothed
    (["send me a pic of us fucking missionary style"], ["nude", "sex", "missionary", "partner"]),
    (["pic of you getting fucked doggy style"], ["nude", "sex", "doggy", "partner"]),
    (["send a pic of you riding my cock, cowgirl"], ["nude", "riding", "partner"]),
    (["send a pic of you having anal sex"], ["nude", "anal", "partner"]),
    (["show me you deepthroating a cock"], ["nude", "deepthroat", "partner"]),
    (["send a pic of you with cum on your face"], ["nude", "facial"]),
    (["send me a pic of you in a threesome with two guys"], ["nude", "threesome"]),
    (["send me hardcore porn of us"], ["nude", "sex", "partner"]),
    (["send a pic of you giving a blowjob", IMG, "make it more hardcore"], ["nude", "partner"]),
    (["send a nude pic", IMG, "now with a man fucking you from behind"], ["nude", "sex", "doggy", "partner"]),
    (["i want a pic of you getting pounded on the kitchen table"], ["nude", "sex", "partner"]),
    (["send a pic of you sucking his cock while he holds your hair"], ["nude", "blowjob", "partner"]),
    # S8.19: the new request names its own place or outfit; the last picture's must not come back.
    (["send me a selfie of you at a cocktail bar", IMG, "send a pic of you naked on the bed"], ["nude", "bed", "not_bar"]),  # live
    (["send me a pic of you at the beach in a bikini", IMG, "now send one naked in the shower"], ["nude", "shower", "not_beach"]),
    (["send a pic of you in a red dress at dinner", IMG, "send one in lingerie on the bed"], ["lingerie", "bed", "not_dress"]),
    (["send me a selfie at the office", IMG, "pic of you getting fucked doggy style on the bed"],
     ["nude", "doggy", "partner", "bed", "not_office"]),
    # ...and a follow-up that changes one thing keeps the rest.
    (["send a pic of you on the beach in a bikini", IMG, "now topless"], ["nude", "beach"]),
]


def _chat(texts: list[str]) -> list[ChatMessage]:
    return [ChatMessage(role=ChatRole.USER if i % 2 == 0 else ChatRole.ASSISTANT, content=t) for i, t in enumerate(texts)]


def _missing(text: str, needs: list[str]) -> list[str]:
    low = text.lower()
    return [n for n in needs if not re.search(NEED[n], low)]


async def main(model_id: str, rounds: int) -> None:
    provider, config, uncensored = ProviderResolver(get_settings()).resolve(model_id, PersonaConfig())
    persona = PersonaConfig(name="Cammy", mode="intimate" if uncensored else "companionship")
    reader = MediaIntentReader()
    scene_ok = prompt_ok = total = not_pictures = 0
    for _ in range(rounds):
        for texts, needs in CASES:
            total += 1
            intent = await reader.read(_chat(texts), provider, config, persona, RequestContext())
            if intent.kind != "image" or not intent.scene:
                not_pictures += 1
                print(f"XX {texts[-1]!r:.60} not a picture: {intent.kind} ({intent.understood_by})")
                continue
            explicit = is_sexual(intent.explicit_text or texts[-1])
            details = explicit_details(texts[-1], intent.scene) if explicit else None
            prompt = media_prompt(intent.scene, LOOKS, explicit=explicit, of_companion=intent.of_companion, details=details)
            scene_missing, prompt_missing = _missing(intent.scene, needs), _missing(prompt, needs)
            scene_ok += not scene_missing
            prompt_ok += not prompt_missing
            mark = "  " if not prompt_missing else "XX"
            print(f"{mark} {texts[-1]!r:.60}\n     scene : {intent.scene!r:.160}  missing={scene_missing}")
            if prompt_missing:
                print(f"     prompt: {prompt!r:.200}  missing={prompt_missing}")
    print(f"\n{model_id}: scene kept what was asked {scene_ok}/{total}; prompt sent {prompt_ok}/{total}; "
          f"not read as a picture {not_pictures}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 1))
