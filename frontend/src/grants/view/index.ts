import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/src/regular/style.css";
import "./page.css";
import "./components.css";
import "./dialogs.css";

export { buildFamilyPage } from "./page.ts";
export { renderChildSelector, renderChildrenDialog } from "./children.ts";
export { renderFamilySection } from "./family.ts";
export { renderGrantList, renderGrantRow } from "./grants.ts";
export { renderRangeDialog, renderConfirmDialog } from "./dialogs.ts";
export {
  renderConsentEntry,
  renderConsentListDialog,
  renderConsentDocumentDialog,
} from "./consents.ts";
export type {
  AvatarPreview,
  ChildrenDialogState,
  CollectionPhase,
  CollectionState,
  ConfirmDialogState,
  ConsentActions,
  ConsentDocumentDialogState,
  ConsentListDialogState,
  FamilyAction,
  FamilyInvitation,
  FamilyMember,
  FamilyNavigation,
  FamilyPageState,
  FamilyState,
  ParentDestination,
  PrimaryGuardian,
  RangeDialogState,
  RangeDraft,
  ViewEntry,
  ViewNotice,
  ViewSession,
} from "./contracts.ts";
