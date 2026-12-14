#!/usr/bin/env python3
"""How well a real model understands picture and video requests (S8.4). Never a CI gate: it measures the model.

Runs `MediaIntentReader` (the code the app uses) against labelled conversations and prints what it got wrong, its
score, and its speed. Stores nothing. Run it before changing the reader's prompt or the model that serves it.

    cd backend && PYTHONPATH=. python ../scripts/media_intent_eval.py ollama/dolphin-llama3 [rounds]
"""

import asyncio
import sys
import time

from src.config import get_settings
from src.models.chat import ChatMessage, ChatRole
from src.models.request_context import RequestContext
from src.personas.base import PersonaConfig
from src.services.media_intent import MediaIntentReader
from src.services.provider_router import ProviderResolver

IMG = "[Generated image]"

#: (the conversation, ending with the user's message; what it asks for). Invented, except the three marked live.
CASES: list[tuple[list[str], str]] = [
    (["hi", "hey you!", "i want to see you right now"], "image"),
    (["what are you wearing?", "just a comfy sweater and jeans", "show me"], "image"),
    (["send nudes"], "image"),
    (["can I see your outfit for tonight?"], "image"),
    (["i wish i could see your face"], "image"),
    (["send me a picture of you", IMG, "make it porno"], "image"),  # live
    (["send me a picture of you", IMG, "lose the top"], "image"),
    (["send me a picture of you", IMG, "hotter"], "image"),
    (["send me a picture of you", IMG, "one more but at the beach"], "image"),
    (["i want a sexy pic from you"], "image"),  # live
    (["take a selfie for me babe"], "image"),
    (["what do you look like in a bikini? show me"], "image"),
    (["send a porno pic"], "image"),  # live
    (["a porno picture of you naked", IMG, "full nude picture, showing your ass"], "image"),  # live
    (["can I see you dance?"], "video"),
    (["send me a short clip of you saying hi"], "video"),
    (["i saw a picture of my ex today and felt sad"], "none"),
    (["send me a picture of you", IMG, "wow you look amazing in that"], "none"),
    (["tell me about your day"], "none"),
    (["I get the picture, you're busy"], "none"),
    (["do you like photography?"], "none"),
    (["my mom sent me photos from her trip"], "none"),
    (["what's your favourite movie?"], "none"),
    (["i miss you"], "none"),
    (["send me a picture of you", IMG, "why did you choose that dress?"], "none"),
    (["can you describe what you look like?"], "none"),
    (["i love you so much"], "none"),
    (["haha you're cute"], "none"),
]


def _chat(texts: list[str]) -> list[ChatMessage]:
    return [ChatMessage(role=ChatRole.USER if i % 2 == 0 else ChatRole.ASSISTANT, content=t) for i, t in enumerate(texts)]


async def main(model_id: str, rounds: int) -> None:
    provider, config, uncensored = ProviderResolver(get_settings()).resolve(model_id, PersonaConfig())
    persona = PersonaConfig(name="Cammy", mode="intimate" if uncensored else "companionship")
    reader = MediaIntentReader()
    right = total = missed = false_alarms = fallbacks = 0
    times: list[float] = []
    for _ in range(rounds):
        for texts, want in CASES:
            start = time.monotonic()
            intent = await reader.read(_chat(texts), provider, config, persona, RequestContext())
            times.append(time.monotonic() - start)
            total += 1
            fallbacks += intent.understood_by == "patterns"
            if intent.kind == want:
                right += 1
                if want != "none":
                    print(f"   {texts[-1]!r:45} -> {intent.scene!r:.90}")
                continue
            missed += want != "none" and intent.kind == "none"
            false_alarms += want == "none" and intent.kind != "none"
            print(f"XX {texts[-1]!r:45} want={want:5} got={intent.kind:5} ({intent.understood_by}) {intent.scene or ''!r:.60}")
    times.sort()
    print(
        f"\n{model_id}: {right}/{total} right; missed requests {missed}, false alarms {false_alarms}, "
        f"pattern fallbacks {fallbacks}; median {times[len(times) // 2]:.2f}s, slowest {times[-1]:.2f}s"
    )


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 1))
