import type { IdentityResponse } from "../account/contracts.ts";
import type { AvatarSelection } from "../avatars/index.ts";
import type { AdultPort, Experience } from "./destinations.ts";
import type {
  Child,
  FieldError,
  OnboardingContext,
  PreparedConsent,
  PrepareRequest,
} from "./contracts.ts";
import type { ProfileDraft } from "./profile.ts";
import { emptyDraft } from "./profile.ts";

export type Step = 1 | 2 | 3 | 4 | 5;
export type SelectedRole = "child" | "guardian" | "therapist";
export type Modal =
  | { readonly kind: "document"; readonly index: number }
  | { readonly kind: "data-use" }
  | { readonly kind: "experience"; readonly feature: Experience }
  | { readonly kind: "microphone" }
  | { readonly kind: "cancel" };

export interface PendingOperation {
  readonly operationId: string;
  readonly payload: PrepareRequest | null;
  prepared: PreparedConsent | null;
  status: "draft" | "prepared" | "unknown" | "completed" | "expired";
  createDispatched: boolean;
  childId: string | null;
  avatarFile: File | null;
  avatarAssetId: string | null;
}

export interface Notice {
  readonly message: string;
  readonly requestId?: string | null;
  readonly retryAt?: number | null;
}

export interface OnboardingState {
  step: Step;
  role: SelectedRole | null;
  adultPort: AdultPort | null;
  draft: ProfileDraft;
  savedDraft: ProfileDraft;
  avatar: AvatarSelection | null;
  service: boolean;
  modelImprovement: boolean;
  verificationRef: string;
  session: IdentityResponse | null;
  context: OnboardingContext | null;
  serverTime: string | null;
  access: "idle" | "loading" | "ready" | "signedOut" | "error";
  busy: "loading" | "preparing" | "uploadingAvatar" | "creating" | "checking" | "opening" | null;
  notice: Notice | null;
  errors: readonly FieldError[];
  operation: PendingOperation | null;
  child: Child | null;
  modal: Modal | null;
  online: boolean;
  navigating: boolean;
}

export function initialState(): OnboardingState {
  return {
    step: 1,
    role: null,
    adultPort: null,
    draft: emptyDraft(),
    savedDraft: emptyDraft(),
    avatar: null,
    service: false,
    modelImprovement: false,
    verificationRef: "",
    session: null,
    context: null,
    serverTime: null,
    access: "idle",
    busy: null,
    notice: null,
    errors: [],
    operation: null,
    child: null,
    modal: null,
    online: navigator.onLine,
    navigating: false,
  };
}

export function contextReady(state: OnboardingState): boolean {
  const context = state.context;
  return (
    state.access === "ready" &&
    context?.available === true &&
    context.rules !== null &&
    Boolean(context.policyVersion) &&
    context.documents.length > 0 &&
    state.session !== null &&
    Date.parse(state.session.meta.sessionExpiresAt) > Date.now()
  );
}

export function networkReady(state: OnboardingState): boolean {
  return state.online && !(state.notice?.retryAt && state.notice.retryAt > Date.now());
}

export function operationLocked(state: OnboardingState): boolean {
  const operation = state.operation;
  return (
    operation !== null &&
    (operation.status === "unknown" ||
      operation.status === "completed" ||
      operation.createDispatched ||
      (operation.payload === null && operation.status !== "expired"))
  );
}
