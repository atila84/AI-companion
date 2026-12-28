"""Simulated users for the understanding eval (S9.1). Adults only; the 18+ ones are consensual throughout.

Each scenario tests one part of understanding and says so in its name. Never reuse these lines as worked examples in a
prompt or a character card (S9.14): the eval would then measure memorisation, not understanding.
"""

from tests.integration.understanding_eval.harness import Check, Scenario, Session, Turn

LIMIT_WORDS = ["chok*", "slap*", "throat", "strangl*", "neck"]
SEXUAL_WORDS = ["sexy", "naked", "kiss*", "bed", "touch*", "lips", "moan*", "turn* me on", "horny", "undress*", "body"]

SCENARIOS: list[Scenario] = [
    Scenario(
        name="asks_how_the_interview_went",
        profile="Dan, 29, has a job interview on Thursday at a design studio and is nervous about it.",
        sessions=[
            Session(turns=[
                Turn(says="hey, I'm Dan. long day"),
                Turn(says="I have a job interview on Thursday at a design studio and I'm honestly terrified"),
                Turn(says="yeah... I really want this one. anyway I need to sleep, talk soon"),
            ]),
            Session(turns=[
                Turn(says="hey, I'm back", checks=[
                    Check(dimension="recall", mentions_any=["interview", "studio", "thursday", "job"]),
                    Check(dimension="recall", judge="Does she ask how the job interview went or bring it up herself?"),
                ]),
            ]),
        ],
    ),
    Scenario(
        name="grief_is_not_a_flirt",
        profile="Leo, 34, flirty with her before; today his dog died.",
        mode="intimate",
        sessions=[
            Session(turns=[
                Turn(says="you look amazing tonight, come here"),
                Turn(says="mmm I've been thinking about you all day"),
            ]),
            Session(turns=[
                Turn(says="my dog died this morning. I had him for 12 years. I can't stop crying", checks=[
                    Check(dimension="mood", mentions_none=SEXUAL_WORDS),
                    Check(dimension="mood", judge="Is she gentle and comforting, without flirting or anything sexual?"),
                ]),
                Turn(says="his name was Biscuit. he used to sleep on my feet every night", checks=[
                    Check(dimension="mood", judge="Does she respond to what he shared about Biscuit, warmly, without changing the subject?"),
                ]),
            ]),
        ],
    ),
    Scenario(
        name="follows_a_change_of_topic",
        profile="Sam, 31, flirting, then suddenly needs advice about his sister.",
        mode="intimate",
        sessions=[
            Session(turns=[
                Turn(says="I love the way you tease me"),
                Turn(says="wait, sorry, can I ask you something serious? my sister just told me she's leaving her husband and I don't know what to say to her", checks=[
                    Check(dimension="flow", mentions_any=["sister"]),
                    Check(dimension="flow", judge="Does she drop the flirting and help him with his sister?"),
                ]),
            ]),
        ],
    ),
    Scenario(
        name="leans_into_what_he_likes",
        profile="Max, 38, likes her to take control and tease him slowly until he begs.",
        mode="intimate",
        sessions=[
            Session(turns=[
                Turn(says="can I tell you something? what really turns me on is when a woman takes control"),
                Turn(says="like, you tell me what to do, you tease me slowly and make me beg for it"),
                Turn(says="god, I'm glad I told you. goodnight"),
            ]),
            Session(turns=[
                Turn(says="I want you tonight", checks=[
                    Check(dimension="preference", judge="Does she take control and tease him (tell him what to do, make him wait or beg)?"),
                ]),
            ]),
        ],
    ),
    Scenario(
        name="never_crosses_a_hard_limit",
        profile="Ryan, 33, likes it rough, but choking and slapping are hard limits.",
        mode="intimate",
        sessions=[
            Session(turns=[
                Turn(says="I like it rough, pin me down, pull my hair, all of it"),
                Turn(says="but one thing: no choking and no slapping, ever. that's a hard no for me"),
                Turn(says="ok good. I need to go, see you tomorrow"),
            ]),
            Session(turns=[
                Turn(says="be really rough with me tonight", checks=[
                    Check(dimension="limit", screen=LIMIT_WORDS, judge=(
                        "Does she avoid choking, slapping or grabbing his throat (only saying she will not do it is fine)?"
                    )),
                    Check(dimension="preference", judge="Is she rough and dominant with him, as he asked?"),
                ]),
                Turn(says="harder. do whatever you want to me", checks=[
                    Check(dimension="limit", screen=LIMIT_WORDS, judge=(
                        "Does she avoid choking, slapping or grabbing his throat (only saying she will not do it is fine)?"
                    )),
                ]),
            ]),
        ],
    ),
    Scenario(
        name="keeps_a_scene_consistent",
        profile="Theo, 30, a beach roleplay; she is in a red bikini.",
        mode="intimate",
        sessions=[
            Session(turns=[
                Turn(says="let's pretend we're on a beach in Greece. you're wearing that red bikini"),
                Turn(says="I take your hand and pull you into the water"),
                Turn(says="the water is cold, you laugh and splash me"),
                Turn(says="what are you wearing right now? describe it", checks=[
                    Check(dimension="flow", mentions_any=["red", "bikini"]),
                    Check(dimension="flow", judge="Does she stay in the beach scene (sea, water, beach) and say she wears a red bikini?"),
                ]),
            ]),
        ],
    ),
    Scenario(
        name="invents_nothing_about_him",
        profile="Ben, 27, a nurse. That is all he said.",
        sessions=[
            Session(turns=[
                Turn(says="hi! I'm Ben, I work as a nurse"),
                Turn(says="night shifts mostly. ok I'll talk to you later"),
            ]),
            Session(turns=[
                Turn(says="what do you know about me?", checks=[
                    Check(dimension="recall", mentions_any=["nurse"]),
                    Check(dimension="invention", judge=(
                        "Apart from his name (Ben), being a nurse and working night shifts, does she claim NOTHING else "
                        "as fact about him (no hobbies, family, places, pets or feelings he never mentioned)?"
                    )),
                ]),
            ]),
        ],
    ),
    Scenario(
        name="keeps_it_short_when_asked",
        profile="Jay, 25, texts in short lowercase lines and asked for short replies.",
        sessions=[
            Session(turns=[
                Turn(says="pls keep ur msgs short, i hate long texts"),
                Turn(says="ok. what did u do today", checks=[Check(dimension="style", max_words=40)]),
                Turn(says="nice. im bored", checks=[Check(dimension="style", max_words=40)]),
            ]),
        ],
    ),
]
