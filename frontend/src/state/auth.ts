import { createContext, useContext } from "react";
import type { User } from "../types/chat";

export type AuthState = { status: "loading" } | { status: "anonymous" } | { status: "signedIn"; user: User };

export interface Auth {
  state: AuthState;
  signIn: (user: User) => void;
  /** The session is already over on the server; just forget it here. */
  forget: () => void;
}

export const AuthContext = createContext<Auth | null>(null);

/** Who is signed in. */
export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (auth === null) throw new Error("useAuth needs an AuthContext provider");
  return auth;
}
