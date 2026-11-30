import type { InputSource } from "./state.ts";
import { fetchChild } from "./child-context/contracts.ts";
import type { ChildContextState, ExpressionCapability } from "./child-context/contracts.ts";
import { renderChildContext, retryContext, sourceCapability } from "./child-context/view.ts";
import { parseChildSelection, selectionPath, validChildId } from "./child-context/selection.ts";

export class ChildContext {
  private state: ChildContextState = { kind: "inactive" };
  private selection: string | null = null;
  private active = false;
  private generation = 0;
  private request: AbortController | null = null;
  private readonly channel: BroadcastChannel | null;

  constructor(private readonly changed: () => void) {
    retryContext.addEventListener("click", () => void this.load());
    try {
      this.channel =
        typeof BroadcastChannel === "undefined"
          ? null
          : new BroadcastChannel("shenban.child-context");
    } catch {
      this.channel = null;
    }
    this.channel?.addEventListener("message", (event: MessageEvent<unknown>) => {
      if (event.origin !== location.origin) return;
      const selection = parseChildSelection(event.data);
      if (!selection) return;
      history.replaceState(null, "", selectionPath(selection.childId));
      if (document.visibilityState === "hidden") this.suspend();
      else void this.load();
    });
    window.addEventListener("pagehide", (event: PageTransitionEvent) => {
      if (!event.persisted) this.channel?.close();
    });
  }

  private matchesLocation(): boolean {
    return location.search === this.selection;
  }

  allows(capability: ExpressionCapability): boolean {
    if (!this.active || document.visibilityState === "hidden" || !this.matchesLocation())
      return false;
    return (
      this.state.kind === "research" ||
      (this.state.kind === "ready" && this.state.child.capabilities.includes(capability))
    );
  }

  allowsSource(source: InputSource): boolean {
    return this.allows(sourceCapability(source));
  }

  path(pathname: string): string {
    return `${pathname}${location.search}${location.hash}`;
  }

  render(mode: "idle" | "recording" | "busy", source: InputSource | null): void {
    const state = this.matchesLocation() ? this.state : { kind: "loading" as const };
    const query = new URLSearchParams(location.search);
    renderChildContext(
      state,
      query.has("childId") || query.has("context"),
      (capability) => this.allows(capability),
      mode,
      source,
    );
  }

  resume(): boolean {
    if (this.active && this.matchesLocation()) return false;
    void this.load();
    return true;
  }

  suspend(): void {
    this.active = false;
    this.state = { kind: "inactive" };
    this.changed();
    this.cancel();
  }

  private cancel(): void {
    this.generation += 1;
    this.request?.abort();
    this.request = null;
  }

  private current(generation: number, controller: AbortController): boolean {
    return (
      this.active &&
      document.visibilityState !== "hidden" &&
      generation === this.generation &&
      !controller.signal.aborted &&
      this.matchesLocation()
    );
  }

  private async load(): Promise<void> {
    this.active = false;
    this.state = { kind: "loading" };
    this.changed();
    this.cancel();
    if (document.visibilityState === "hidden") {
      this.state = { kind: "inactive" };
      this.changed();
      return;
    }
    this.active = true;
    this.selection = location.search;
    const query = new URLSearchParams(this.selection);
    const ids = query.getAll("childId");
    const contexts = query.getAll("context");
    const childId = ids[0];
    if (!ids.length && !contexts.length) {
      this.state = { kind: "research" };
      this.changed();
      return;
    }
    const childrenContext = contexts.length === 1 && contexts[0] === "children";
    if (!ids.length && childrenContext) {
      this.state = { kind: "empty" };
      this.changed();
      return;
    }
    if (ids.length !== 1 || !validChildId(childId) || (contexts.length > 0 && !childrenContext)) {
      this.state = { kind: "error", message: "儿童链接无效，请由监护人重新打开对应儿童。" };
      this.changed();
      return;
    }
    const generation = this.generation;
    const controller = new AbortController();
    this.request = controller;
    const timeout = window.setTimeout(() => {
      if (!this.current(generation, controller)) return;
      this.cancel();
      this.state = { kind: "error", message: "核验等待时间较长，请检查网络后重新核验。" };
      this.changed();
    }, 15_000);
    try {
      const child = await fetchChild(childId, controller.signal);
      if (!this.current(generation, controller)) return;
      this.state = { kind: "ready", child };
      this.changed();
    } catch (error) {
      if (!this.current(generation, controller)) return;
      this.state = {
        kind: "error",
        message: error instanceof Error ? error.message : "儿童资料暂时无法加载，请重新核验。",
      };
      this.changed();
    } finally {
      window.clearTimeout(timeout);
      if (this.request === controller) this.request = null;
    }
  }
}
