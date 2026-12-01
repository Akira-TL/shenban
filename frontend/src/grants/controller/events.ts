interface FamilyEvents {
  readonly click: (event: MouseEvent) => void;
  readonly submit: (event: SubmitEvent) => void;
  readonly input: (event: Event) => void;
  readonly change: (event: Event) => void;
  readonly suspend: () => void;
  readonly resume: () => void;
  readonly dirty: () => boolean;
  readonly locationChanged: () => void;
}

export function bindFamilyEvents(events: FamilyEvents): void {
  document.addEventListener("click", events.click);
  document.addEventListener("submit", events.submit);
  document.addEventListener("input", events.input);
  document.addEventListener("change", events.change);
  window.addEventListener("pagehide", events.suspend);
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) events.resume();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) events.suspend();
    else events.resume();
  });
  window.addEventListener("offline", events.suspend);
  window.addEventListener("online", events.resume);
  window.addEventListener("beforeunload", (event) => {
    if (events.dirty()) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  window.addEventListener("popstate", events.locationChanged);
}
