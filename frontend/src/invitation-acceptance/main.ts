import "@fontsource-variable/noto-sans-sc";
import "./styles.css";
import { watchOfflineInvalidation } from "../child-context/offline-access.ts";
import { InvitationAcceptancePage } from "./page.ts";
import { renderAcceptance } from "./view.ts";

function mount(root: HTMLElement): void {
  const page = new InvitationAcceptancePage((state, focus) => renderAcceptance(root, state, focus));

  function input(event: Event): void {
    const field = event.target;
    if (!(field instanceof HTMLInputElement)) return;
    if (field.id === "ia-invitation-id") page.edit({ invitationId: field.value });
    if (field.id === "ia-token") page.edit({ token: field.value });
    if (field.id === "ia-proof") page.edit({ proof: field.value });
    if (field.id === "ia-confirm") page.edit({ confirmed: field.checked });
  }

  root.addEventListener("input", input);
  root.addEventListener("change", input);
  root.addEventListener("submit", (event) => {
    if (!(event.target instanceof HTMLFormElement) || event.target.id !== "ia-form") return;
    event.preventDefault();
    void page.submit();
  });
  root.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target.closest("[data-action]") : null;
    if (!(target instanceof HTMLElement)) return;
    const action = target.dataset.action;
    if (action === "account") page.suspend();
    if (action === "refresh" && !page.busy()) void page.refresh();
    if (action === "retry") void page.submit(true);
    if (action === "stop") page.stop();
    if (action === "cancel") page.cancel();
  });

  window.addEventListener("pagehide", () => page.suspend());
  window.addEventListener("hashchange", () => page.fragment());
  window.addEventListener("pageshow", (event) => {
    if (event.persisted && !document.hidden) void page.refresh();
  });
  window.addEventListener("focus", () => {
    if (!page.busy() && !document.hidden) void page.refresh();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) page.suspend();
    else void page.refresh();
  });
  watchOfflineInvalidation((childId) => {
    if (childId !== null) return;
    page.suspend();
    if (!document.hidden) void page.refresh();
  });
  if (document.hidden) page.suspend();
  else void page.refresh();
}

const root = document.getElementById("invitation-acceptance-app");
if (root instanceof HTMLElement) mount(root);
