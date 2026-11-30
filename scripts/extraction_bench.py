#!/usr/bin/env python3
"""How well a real model learns facts said in passing, with and without the worked examples.

Run before setting `ModelCatalogEntry.extraction_examples`, and before choosing a `FREE_MODEL_ID`. It calls the model for
real (a few cents at most on a hosted one), stores nothing, and is never a CI gate. The sentences are invented.

    cd backend && PYTHONPATH=. python ../scripts/extraction_bench.py openrouter/llama-3.1-8b-instruct 3
"""

import asyncio
import sys
from collections import Counter

from src.config import get_settings
from src.models.request_context import RequestContext
from src.personas.base import PersonaConfig
from src.services.memory_extraction import MemoryExtractor, parse_extraction
from src.services.provider_router import ProviderResolver
from src.services.providers.base import CompanionModelProvider, ProviderConfig

REPLY = "That's always nice. Tell me more, what is that like for you?"

#: What is said, and a word the learned fact must contain.
TEACHES: list[tuple[str, str]] = [
    ('My sister Anna is visiting on Friday', 'anna'),
    ('My sister Anna is getting married in June.', 'anna'),
    ('I took Rex to the vet today, poor dog hates it', 'rex'),
    ('My husband Tom is cooking tonight', 'tom'),
    ('Had a fight with my brother Luca again', 'luca'),
    ("I'm nervous about starting my new job at the hospital on Monday", 'hospital'),
    ("I've lived in Berlin for ten years and still get lost", 'berlin'),
    ("I can't eat peanuts, so dinner was complicated", 'peanut'),
    ('My daughter Mia turned six yesterday', 'mia'),
    ('Training for my first marathon is killing me', 'marathon'),
    ('I love thunderstorms, they help me sleep', 'thunder'),
    ('My best friend Sara moved to Oslo', 'sara'),
    ('My grandmother Rosa taught me to bake bread', 'rosa'),
    ("I'm meeting my boss Daniel tomorrow and dreading it", 'daniel'),
    ('Our dog Pixel ate my shoe', 'pixel'),
    ('I moved to Lisbon last spring and the hills are brutal', 'lisbon'),
    ('I finally quit smoking, three weeks now', 'smok'),
    ("I'm allergic to cats but I feed the one next door", 'cat'),
    ('My wife Elena says I snore', 'elena'),
    ('I teach maths at a secondary school and today was chaos', 'math'),
    ("Can't talk long, my son Omar has a fever", 'omar'),
    ('I hate coriander, always have', 'coriander'),
    ("I'm saving up for a motorbike", 'motor'),
    ('My roommate Jake plays drums at midnight', 'jake'),
]
#: Questions, requests and fiction: nothing here is a fact about the user.
TEACHES_NOTHING: list[str] = [
    'What do you think about the weather today?',
    'Tell me a story about a knight named Roland',
    'You told me your name is Mara, right?',
    'In the story, I draw my sword and shout that I am King Aldric',
    'haha that is so funny, go on please',
    'Can you play some music for me tonight?',
    'Do you have a sister called Anna?',
    'Once upon a time a girl named Lily had a dog',
    'How was your night at the station?',
    'Write me a poem about the moon',
    'I bow to the queen and offer her my sword',
    'Good morning! How are you feeling?',
    'Is your dog called Pixel?',
    'Long ago a fisherman named Tobias found a pearl',
    'That is the best thing I have heard all day',
    'What is the capital of Portugal?',
]


class _Forced:
    """Resolves as usual, but with the worked examples forced on or off."""

    def __init__(self, resolver: ProviderResolver, examples: bool) -> None:
        self._resolver, self._examples = resolver, examples

    def resolve(
        self, requested_model_id: str | None, persona: PersonaConfig
    ) -> tuple[CompanionModelProvider, ProviderConfig, bool]:
        provider, config, uncensored = self._resolver.resolve(requested_model_id, persona)
        return provider, config.model_copy(update={"extraction_examples": self._examples}), uncensored


async def run(model_id: str, rounds: int) -> None:
    """Print recall and false memories for one model.

    Args:
        model_id: A catalog id.
        rounds: How often to ask each sentence; models are not deterministic.
    """
    for examples in (False, True):
        resolver = _Forced(ProviderResolver(get_settings()), examples)
        extractor = MemoryExtractor(resolver, None, model_id=None, timeout_seconds=60)  # type: ignore[arg-type]

        async def learned(said: str) -> str:
            raw = await extractor._ask_model(said, REPLY, model_id, PersonaConfig(), [], RequestContext())
            return " ".join(f"{f.key} {f.value}" for f in parse_extraction(raw)).lower()

        missed: Counter[str] = Counter()
        invented: Counter[str] = Counter()
        for _ in range(rounds):
            for said, word in TEACHES:
                missed[said] += word not in await learned(said)
            for said in TEACHES_NOTHING:
                invented[said] += bool(await learned(said))
        total, quiet = rounds * len(TEACHES), rounds * len(TEACHES_NOTHING)
        print(f"{model_id} examples={examples}: recall {total - missed.total()}/{total}, invented {invented.total()}/{quiet}")
        print("  missed:  ", {k: v for k, v in missed.most_common(6) if v})
        print("  invented:", {k: v for k, v in invented.most_common(6) if v}, flush=True)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    asyncio.run(run(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3))
