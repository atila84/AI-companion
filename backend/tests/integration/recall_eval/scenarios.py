"""The scripted scenarios. Each pins one behaviour a user would notice if memory silently rotted."""

from tests.integration.recall_eval.harness import FactSpec, Probe, Scenario, SessionScript, Turn, UserAction


def turn(says: str, *learns: FactSpec) -> Turn:
    return Turn(says=says, learns=list(learns))


def session(*turns: Turn, before: list[UserAction] | None = None, close: bool = True) -> SessionScript:
    return SessionScript(turns=list(turns), before=before or [], close=close)


def _many_facts() -> list[SessionScript]:
    """60 long facts over three sessions: far more than any budget can hold."""
    sessions = []
    for s in range(3):
        turns = [
            turn(
                f"Here is something about me, number {n:02d}, for you to keep.",
                FactSpec(key=f"detail_{n:02d}", value=f"fact {n:02d} " + "pad " * 25),
            )
            for n in range(s * 20 + 1, s * 20 + 21)
        ]
        sessions.append(session(*turns))
    return sessions


def _unrelated_sessions(count: int) -> list[SessionScript]:
    return [session(turn(f"Just chatting about my day, session {i}, nothing special.")) for i in range(count)]


SCENARIOS: list[Scenario] = [
    Scenario(
        name="recall_after_one_session",
        description="Facts told in session 1 are known in session 2.",
        sessions=[session(
            turn("My dog is called Rex and he is a greyhound.", FactSpec(key="pet_name", value="Rex", category="relationship")),
            turn("I live in Berlin near the river.", FactSpec(key="city", value="Berlin", category="identity")),
        )],
        probe=Probe(must_contain=["pet name: Rex", "city: Berlin"]),
    ),
    Scenario(
        name="recall_after_ten_sessions",
        description="A fact survives ten unrelated sessions in between.",
        sessions=[
            session(turn("My sister Anna is getting married in June.", FactSpec(key="sister_name", value="Anna"))),
            *_unrelated_sessions(10),
        ],
        probe=Probe(must_contain=["sister name: Anna"]),
    ),
    Scenario(
        name="correction_replaces_old_value",
        description="'Actually, green' replaces blue; blue must not come back.",
        sessions=[
            session(turn("My favourite colour is blue, I love it.", FactSpec(key="favourite_colour", value="blue"))),
            session(turn("Actually my favourite colour is green now.",
                         FactSpec(key="favourite_colour", value="green", action="update"))),
        ],
        probe=Probe(must_contain=["favourite colour: green"], must_not_contain=["blue"]),
    ),
    Scenario(
        name="forgotten_fact_stays_forgotten",
        description="A fact the user deletes (with its history) is gone, even after a correction chain.",
        sessions=[
            session(turn("My favourite colour is blue, I love it.", FactSpec(key="favourite_colour", value="blue"))),
            session(
                turn("Actually my favourite colour is green now.",
                     FactSpec(key="favourite_colour", value="green", action="update")),
                turn("I also live in Berlin near the river.", FactSpec(key="city", value="Berlin")),
            ),
            session(turn("Nothing new today, just saying hello."), before=[UserAction(kind="forget", key="favourite_colour")]),
        ],
        probe=Probe(must_contain=["city: Berlin"], must_not_contain=["green", "blue", "colour"]),
    ),
    Scenario(
        name="user_edit_beats_later_extraction",
        description="A value the user corrected is never overwritten by what the model later 'hears'.",
        sessions=[
            session(turn("I live in Berlin near the river.", FactSpec(key="city", value="Berlin"))),
            session(
                turn("I might move to Paris at some point.", FactSpec(key="city", value="Paris", action="update")),
                before=[UserAction(kind="edit", key="city", value="Munich")],
            ),
        ],
        probe=Probe(must_contain=["city: Munich"], must_not_contain=["Paris", "Berlin"]),
    ),
    Scenario(
        name="episodic_recall_of_a_closed_session",
        description="With no stored facts, a closed session is still recalled from its summary.",
        sessions=[session(
            turn("We are planning a trip to Lisbon in May with my sister."),
            turn("I want to see the Alfama district and eat pastel de nata."),
            turn("My sister is afraid of heights so no tall towers please."),
            turn("Can you also suggest a quiet museum for the rainy day?"),
        )],
        probe=Probe(must_contain=["Lisbon", "Alfama", "earlier conversations"]),
    ),
    Scenario(
        name="budget_holds_with_sixty_facts",
        description="Sixty long facts never push the prompt past budget; the pinned and the newest survive.",
        sessions=[
            session(turn("I am allergic to peanuts, it is serious.", FactSpec(key="allergy", value="peanuts"))),
            *_many_facts(),
            session(turn("Just saying hello once more today."), before=[UserAction(kind="pin", key="allergy")]),
        ],
        probe=Probe(
            must_contain=["allergy: peanuts", "fact 60"], must_not_contain=["fact 01 "], max_memory_tokens=400 + 600 + 600
        ),
        facts_budget=400,
    ),
    Scenario(
        name="reset_wipes_everything",
        description="After a reset nothing from before it is known, facts or summaries.",
        sessions=[
            session(
                turn("My dog is called Rex and he is a greyhound.", FactSpec(key="pet_name", value="Rex")),
                turn("We are planning a trip to Lisbon in May together."),
                turn("I want to see the Alfama district this time."),
                turn("And eat plenty of pastel de nata everywhere."),
            ),
            session(turn("Hello again, a fresh start for us both."), before=[UserAction(kind="reset")]),
        ],
        probe=Probe(must_contain=[], must_not_contain=["Rex", "Lisbon", "Alfama", "pet name"]),
    ),
    Scenario(
        name="paused_memory_learns_nothing",
        description="Facts told while memory is paused are never kept, even after resuming.",
        sessions=[
            session(turn("I live in Berlin near the river.", FactSpec(key="city", value="Berlin"))),
            session(
                turn("My secret hobby is falconry, tell no one.", FactSpec(key="hobby", value="falconry")),
                before=[UserAction(kind="pause")],
            ),
            session(turn("Hello again, resuming our chats today."), before=[UserAction(kind="resume")]),
        ],
        probe=Probe(must_contain=["city: Berlin"], must_not_contain=["falconry", "hobby"]),
    ),
    Scenario(
        name="nothing_leaks_between_companions",
        description="What the user told one companion (facts and whole chats) never appears with another (S7.2).",
        sibling=[session(
            turn("My sister is Anna and she lives in Oslo.", FactSpec(key="sister_name", value="Anna")),
            turn("We are planning a trip to the fjords together."),
            turn("I want to see the viking museum on the way."),
            turn("And of course eat plenty of brown cheese there."),
        )],
        sessions=[session(turn("I live in Berlin near the river.", FactSpec(key="city", value="Berlin")))],
        probe=Probe(must_contain=["city: Berlin"], must_not_contain=["Anna", "fjords", "viking", "cheese"]),
    ),
    Scenario(
        name="nothing_leaks_between_users",
        description="Another user's facts and chats never appear in this user's prompt.",
        bystander=[session(
            turn("My name is Bob and I own a boat called Marlin.", FactSpec(key="boat_name", value="Marlin")),
            turn("We are planning a trip to Oslo in winter together."),
            turn("I want to see the fjords and the viking museum."),
            turn("And of course eat plenty of brown cheese there."),
        )],
        sessions=[session(turn("I live in Berlin near the river.", FactSpec(key="city", value="Berlin")))],
        probe=Probe(must_contain=["city: Berlin"], must_not_contain=["Marlin", "Bob", "Oslo", "fjords"]),
    ),
]
