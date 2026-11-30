import type { IdentityResponse } from "../account/contracts.ts";
import type { AvatarSelection } from "../avatars/index.ts";
import type { ProfileDraft } from "../onboarding/profile.ts";
import type {
  ArchiveBody,
  Child,
  FieldError,
  ManagementContext,
  PendingOperation,
  UpdateBody,
} from "./contracts.ts";

export interface Notice {
  readonly message: string;
  readonly tone: "info" | "success" | "error";
  readonly requestId?: string | null;
}

export interface Editor {
  readonly original: Child;
  draft: ProfileDraft;
  avatarMode: "original" | "default" | "selected";
  avatar: AvatarSelection | null;
  errors: readonly FieldError[];
  notice: Notice | null;
  currentRevision: number | null;
  conflicted: boolean;
  latest: Child | null;
}

export interface ArchiveDraft {
  readonly child: Child;
  reason: string;
  reasonError: string | null;
  notice: Notice | null;
  conflicted: boolean;
  currentRevision: number | null;
  latest: Child | null;
}

export type Transaction =
  | {
      readonly metadata: PendingOperation & { readonly action: "update" };
      readonly body: UpdateBody;
      readonly file: File | null;
      readonly uploadKey: string;
      assetId: string | null;
    }
  | {
      readonly metadata: PendingOperation & { readonly action: "archive" };
      readonly body: ArchiveBody;
    };

export interface ChildrenState {
  access: "loading" | "ready" | "signedOut" | "forbidden" | "error" | "stale";
  session: IdentityResponse | null;
  context: ManagementContext | null;
  contextError: string | null;
  serverTime: string;
  online: boolean;
  listPhase: "loading" | "ready" | "error";
  children: readonly Child[];
  query: string;
  search: string;
  nextCursor: string | null;
  hasMore: boolean;
  loadingMore: boolean;
  listNotice: Notice | null;
  selectedId: string | null;
  child: Child | null;
  detailPhase: "idle" | "loading" | "ready" | "error";
  detailNotice: Notice | null;
  notice: Notice | null;
  editor: Editor | null;
  archive: ArchiveDraft | null;
  modal: "edit" | "archive" | "discard" | null;
  pending: PendingOperation | null;
  transaction: Transaction | null;
  writePhase: "idle" | "sending" | "querying" | "unknown";
  pendingNotice: Notice | null;
  storageAvailable: boolean;
}

export function initialState(
  selectedId: string | null,
  pending: PendingOperation | null,
): ChildrenState {
  return {
    access: "loading",
    session: null,
    context: null,
    contextError: null,
    serverTime: new Date().toISOString(),
    online: navigator.onLine,
    listPhase: "loading",
    children: [],
    query: "",
    search: "",
    nextCursor: null,
    hasMore: false,
    loadingMore: false,
    listNotice: null,
    selectedId,
    child: null,
    detailPhase: "idle",
    detailNotice: null,
    notice: null,
    editor: null,
    archive: null,
    modal: null,
    pending,
    transaction: null,
    writePhase: pending ? "unknown" : "idle",
    pendingNotice: null,
    storageAvailable: true,
  };
}

export function canEdit(state: ChildrenState): boolean {
  return (
    state.access === "ready" &&
    state.online &&
    !!state.context?.available &&
    !!state.context.rules &&
    state.session?.data.roles.includes("guardian") === true &&
    !state.pending
  );
}

export function busy(state: ChildrenState): boolean {
  return state.writePhase === "sending" || state.writePhase === "querying";
}
