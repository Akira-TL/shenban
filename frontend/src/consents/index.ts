export {
  ConsentError,
  createConsent,
  listConsents,
  readConsentContext,
  readConsentOperation,
  readConsentPage,
  readConsentPolicy,
  revokeConsent,
} from "./api.ts";
export { openConsentPolicyDialog } from "./policy-dialog.ts";
export type {
  ApiMeta,
  ApiResponse,
  Consent,
  ConsentContext,
  ConsentDocument,
  ConsentErrorDetails,
  ConsentFieldError,
  ConsentOperation,
  ConsentPageOptions,
  ConsentPageResponse,
  ConsentPolicy,
  ConsentPolicyDialogOptions,
  ConsentPolicySnapshot,
  ConsentPurpose,
  CreatedConsentResponse,
  CreateConsentBody,
  DataOrigin,
  RevokedConsent,
} from "./contracts.ts";
export type { ConsentFailureKind } from "./http.ts";
export {
  isConsent,
  isConsentContext,
  isConsentOperation,
  isConsentPolicy,
  isConsentPolicySnapshot,
  isConsentPurpose,
  isConsentResponse,
  isCreatedConsentResponse,
  isCreateConsentBody,
  isRevokedConsent,
} from "./guards.ts";
