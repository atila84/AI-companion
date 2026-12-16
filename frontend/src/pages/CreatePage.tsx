import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { createCompanion, createPersona, listMyPersonas } from "../api/companionClient";
import { ApiError } from "../api/http";
import { Portrait } from "../components/Portrait";
import { openChatWith } from "../state/startChat";

const FEELINGS = ["Warm", "Calm", "Playful", "Adventurous"];
const TRAITS = ["Curious", "Protective", "Mischievous", "Thoughtful"];
const VOICES = ["Gentle", "Witty", "Direct", "Poetic"];
/** Must match `backend/src/personas/looks.py`: none for now (S8.15), so written characters have no fixed face. */
export const LOOKS: string[] = [];

const QUESTIONS = [
  "What should it feel like to talk to them?",
  "Who are they underneath?",
  "How do they speak?",
  "Where do they come from?",
  ...(LOOKS.length ? ["How do you picture them?"] : []),
  "What are they called?",
];
const LAST = QUESTIONS.length - 1;

interface ChoiceProps {
  label: string;
  options: string[];
  value: string;
  onPick: (value: string) => void;
}

function Choice({ label, options, value, onPick }: ChoiceProps): React.JSX.Element {
  return (
    <div className="row" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o} type="button" className="chip" aria-pressed={o === value} onClick={() => onPick(o)}>
          {o}
        </button>
      ))}
    </div>
  );
}

/** Write your own character in six short steps, then start talking to them. */
export function CreatePage(): React.JSX.Element {
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const [feeling, setFeeling] = useState(FEELINGS[0]);
  const [trait, setTrait] = useState(TRAITS[0]);
  const [voice, setVoice] = useState(VOICES[0]);
  const [story, setStory] = useState("");
  const [look, setLook] = useState(LOOKS[0] ?? "");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<{ text: string; upgrade: boolean } | null>(null);
  // Set once the character is saved, so trying again after a later failure does not write them twice.
  const [personaId, setPersonaId] = useState<string | null>(null);

  const finish = async (): Promise<void> => {
    setBusy(true);
    setProblem(null);
    try {
      let id = personaId;
      if (id === null) {
        id = (
          await createPersona({
            name: name.trim(),
            backstory: story.trim(),
            personality: `${feeling} and ${trait.toLowerCase()}.`,
            tone: `${voice}.`,
            system_text: "",
            avatar_key: look,
          })
        ).id;
        setPersonaId(id);
      }
      const companion = await createCompanion(id);
      navigate(`/chat/${await openChatWith(companion.id)}`, { replace: true });
    } catch (err) {
      const upgrade = err instanceof ApiError && err.code === "upgrade_required";
      const mine = upgrade ? await listMyPersonas().catch(() => []) : [];
      setProblem({
        upgrade,
        text: upgrade
          ? `Your first character is free${mine[0] ? `, and you already wrote ${mine[0].name}` : ""}. More come with the Companion plan.`
          : err instanceof Error ? err.message : "Something went wrong.",
      });
      setBusy(false);
    }
  };

  const submit = (event: React.FormEvent): void => {
    event.preventDefault();
    if (step < LAST) setStep(step + 1);
    else if (name.trim()) void finish();
  };

  return (
    <div className="page">
      <form className="create" onSubmit={submit}>
        <div className="stack">
          <p className="muted">Step {step + 1} of {QUESTIONS.length}</p>
          <h1>{QUESTIONS[step]}</h1>
          {step === 0 && <Choice label="Feeling" options={FEELINGS} value={feeling} onPick={setFeeling} />}
          {step === 1 && <Choice label="Character" options={TRAITS} value={trait} onPick={setTrait} />}
          {step === 2 && <Choice label="Voice" options={VOICES} value={voice} onPick={setVoice} />}
          {step === 3 && (
            <textarea aria-label="Backstory" rows={5} maxLength={4000} value={story} onChange={(e) => setStory(e.target.value)}
              placeholder="A lighthouse keeper who collects lost letters. (Optional)" />
          )}
          {LOOKS.length > 0 && step === 4 && (
            <div className="looks" role="group" aria-label="Face">
              {LOOKS.map((key, i) => (
                <button key={key} type="button" aria-pressed={key === look} aria-label={`Face ${i + 1}`} onClick={() => setLook(key)}>
                  <Portrait name={key} avatarKey={key} />
                </button>
              ))}
            </div>
          )}
          {step === LAST && (
            <input aria-label="Name" maxLength={80} value={name} autoFocus onChange={(e) => setName(e.target.value)} placeholder="Name" />
          )}
          {problem && (
            <div className="invite" role="alert">
              <p>{problem.text}</p>
              {problem.upgrade && <Link className="button button--primary" to="/billing">See plans</Link>}
            </div>
          )}
          <div className="row">
            {step > 0 && <button type="button" className="button" disabled={busy} onClick={() => setStep(step - 1)}>Back</button>}
            <button type="submit" className="button button--primary" disabled={busy || (step === LAST && !name.trim())}>
              {step < LAST ? "Continue" : `Meet ${name.trim() || "them"}`}
            </button>
          </div>
        </div>
        <div className="stack create-preview" aria-label="Preview">
          <Portrait name={name || "?"} avatarKey={look} />
          <h2>{name.trim() || "Your companion"}</h2>
          <p className="muted">{feeling}, {trait.toLowerCase()}, {voice.toLowerCase()}. A fictional adult.</p>
          {story.trim() && <p className="small">{story.trim()}</p>}
        </div>
      </form>
    </div>
  );
}
