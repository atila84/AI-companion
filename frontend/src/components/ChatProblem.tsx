import { Link } from "react-router-dom";

interface ChatProblemProps {
  /** The server's stable code for what stood in the way. */
  code: string | null;
  signedIn: boolean;
  companionId?: string;
  characterSlug?: string | null;
  /** Where "Create free account" goes, when it is not a starter's invitation (a shared character's). */
  joinUrl?: string;
}

/** The one useful next step for something that could not be done, offered where it happened. */
export function ChatProblem({ code, signedIn, companionId, characterSlug, joinUrl }: ChatProblemProps): React.JSX.Element | null {
  const join = joinUrl ?? (characterSlug ? `/join?with=${characterSlug}` : "/join");
  if (code === "upgrade_required") {
    return (
      <div className="invite">
        <p>Your free chats and messages stay as they are.</p>
        <Link className="button button--primary" to={signedIn ? "/billing" : join}>
          {signedIn ? "See plans" : "Create free account"}
        </Link>
      </div>
    );
  }
  if (code === "age_verification_required") {
    return (
      <div className="invite">
        <p>This part is for verified adults. One check, and only the result is kept.</p>
        <Link className="button button--primary" to={signedIn && companionId ? `/companion/${companionId}` : join}>
          {signedIn ? "Verify my age" : "Create free account"}
        </Link>
      </div>
    );
  }
  if (code === "usage_limit_reached" || code === "free_capacity_reached") {
    return (
      <div className="invite">
        <Link className="button" to={signedIn ? "/billing" : join}>
          {signedIn ? "See plans" : "Create free account"}
        </Link>
      </div>
    );
  }
  return null;
}
