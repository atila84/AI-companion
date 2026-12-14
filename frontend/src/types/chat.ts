// Mirrors of backend Pydantic models in backend/src/models/chat.py.
// Keep these two in sync by hand for now — no shared schema/codegen in this increment.

export enum ChatRole {
  User = "user",
  Assistant = "assistant",
}

export interface ChatMessage {
  role: ChatRole;
  content: string;
  /** Frontend-only display field for an auto-generated image reply; never sent to the backend. */
  imageUrl?: string;
  /** Frontend-only display field for an auto-generated video reply; never sent to the backend. */
  videoUrl?: string;
  /** Frontend-only: made just now, at the user's request, so an external file may load without asking. */
  fresh?: boolean;
  /** Frontend-only: crisis resources shown above this reply. Saved chats reload them as ordinary text. */
  crisis?: string;
}

export interface ChatRequest {
  messages: ChatMessage[];
  model_id?: string;
  image_model_id?: string;
  video_model_id?: string;
  /** A saved chat to continue; when set, `messages` holds only the new user message. */
  session_id?: string;
  /** A character being tried without an account; unsaved chats only. */
  persona_slug?: string;
  /** A shared character being tried without an account (S5.5); never with `persona_slug`. */
  share_token?: string;
}

export enum StreamChunkType {
  Token = "token",
  Image = "image",
  Video = "video",
  Done = "done",
  Error = "error",
  /** Crisis resources for a user whose message suggested suicidal thoughts or self-harm (SB 243). */
  Crisis = "crisis",
}

export interface StreamChunk {
  type: StreamChunkType;
  content: string | null;
}

// Mirrors backend/src/config.py::ModelCatalogEntry / ImageCatalogEntry /
// VideoCatalogEntry. The backend keeps those as three distinct Pydantic models
// because each carries a different `provider_id` enum; on the wire `provider_id`
// is just a string, so one shape covers all three here.
export interface CatalogEntry {
  id: string;
  provider_id: string;
  model: string;
  display_name: string;
  cost_tier: "free" | "paid";
  uncensored: boolean;
  /** The request text is sent to someone else's server (images only; absent means no). */
  external?: boolean;
  enabled: boolean;
}

export type ModelCatalogEntry = CatalogEntry;
export type ImageCatalogEntry = CatalogEntry;
export type VideoCatalogEntry = CatalogEntry;

/** What "Default" means for this person (S8.3). Mirrors backend `ModelDefaults`. */
export interface ModelDefaults {
  model_id: string;
  image_model_id: string;
  video_model_id: string;
  /** Whether 18+ (uncensored) chat models are open to them now. */
  adult: boolean;
}

/** Which backend each modality should use for one request; omit to take the backend default. */
export interface ModelSelection {
  modelId?: string;
  imageModelId?: string;
  videoModelId?: string;
}

/** The signed-in user. Mirrors backend `UserPublic`: no credentials of any kind. */
export interface User {
  id: string;
  email: string;
  tier: string;
  created_at: string;
  /** `false` for a Google-only account, which confirms sensitive actions by retyping its email. */
  has_password: boolean;
  /** Whether the person has proved they own the address (needed to subscribe). */
  email_verified: boolean;
}

/** A named chat thread. Mirrors backend `ChatSessionPublic`. */
export interface ChatSession {
  id: string;
  companion_id: string;
  title: string;
  last_message_at: string;
  created_at: string;
}

/** A saved message as the backend returns it. Mirrors backend `MessagePublic`. */
export interface StoredMessage {
  id: string;
  role: ChatRole;
  content: string;
  media_url: string | null;
  media_type: "image" | "video" | null;
  created_at: string;
}

/** The chat a remembered fact was learned in. Mirrors backend `SourceSession`. */
export interface SourceSession {
  id: string;
  title: string;
}

export type MemoryCategory = "identity" | "preference" | "relationship" | "event" | "goal" | "other";

/** One thing the companion remembers. Mirrors backend `MemoryFactPublic`. */
export interface MemoryFact {
  id: string;
  category: MemoryCategory;
  key: string;
  value: string;
  pinned: boolean;
  user_edited: boolean;
  source: SourceSession | null;
  updated_at: string;
}

export type CompanionMode = "companionship" | "roleplay" | "intimate";

/** A character a companion can play. Mirrors backend `PersonaPublic`. */
export interface Persona {
  id: string;
  slug: string | null;
  name: string;
  backstory: string;
  personality: string;
  tone: string;
  system_text: string;
  default_mode: CompanionMode;
  /** Presentation; empty for custom characters and the plain starters. */
  tagline?: string;
  vibe?: string;
  greeting?: string;
  avatar_key?: string;
  age?: number | null;
  /** The link it is shared under (`/shared/<token>`); set only on your own character while it is shared. */
  share_token?: string | null;
}

/** A shared character as anyone with the link sees it: exactly what a copy contains. Mirrors `SharedPersonaPublic`. */
export interface SharedPersona {
  name: string;
  backstory: string;
  personality: string;
  tone: string;
  system_text: string;
  default_mode: CompanionMode;
  avatar_key: string;
}

/** The user's relationship with a persona. Mirrors backend `CompanionPublic`. */
export interface Companion {
  id: string;
  name: string;
  mode: CompanionMode;
  persona: Persona;
  created_at: string;
}
