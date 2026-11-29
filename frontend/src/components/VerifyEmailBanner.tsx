import { useState } from "react";
import { resendVerification } from "../api/authClient";

/** Reminds a signed-in user to confirm their address, and lets them ask for the link again. */
export function VerifyEmailBanner({ email }: { email: string }): React.JSX.Element {
  const [state, setState] = useState<"idle" | "sent" | "failed">("idle");

  async function resend(): Promise<void> {
    try {
      await resendVerification();
      setState("sent");
    } catch {
      setState("failed");
    }
  }

  return (
    <div className="chat-error" role="status">
      Please confirm your email address ({email}) using the link we sent. Until you do, subscribing is switched off.{" "}
      {state === "sent" ? (
        <strong>Check your inbox.</strong>
      ) : (
        <button className="link-button" onClick={() => void resend()}>
          Send it again
        </button>
      )}
      {state === "failed" && <div>Could not send it. Please try again.</div>}
    </div>
  );
}
