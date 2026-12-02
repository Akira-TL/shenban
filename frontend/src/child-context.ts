import type { InputSource } from "./state.ts";
import { resolveExpressionContext } from "./child-context/resolve.ts";
import type { ChildContextState, ExpressionCapability } from "./child-context/contracts.ts";
import { renderChildContext, retryContext, sourceCapability } from "./child-context/view.ts";
import { parseChildSelection, selectionPath, validChildId } from "./child-context/selection.ts";

export class ChildContext {
  private state: ChildContextState = { kind: "inactive" };
  private bound: string | null = null;
  private sessionId: string | null = null;
  private selection: string | null = null;
  private active = false;
  private generation = 0;
  private request: AbortController | null = null;
  private expires = Number.POSITIVE_INFINITY;
  private expiryTimer: number | undefined;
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
    if (
      !this.active ||
      document.visibilityState === "hidden" ||
      !this.matchesLocation() ||
      performance.now() >= this.expires
    )
      return false;
    return (
      this.state.kind === "research" ||
      (this.state.kind === "ready" && this.state.child.capabilities.includes(capability))
    );
  }

  allowsSource(source: InputSource): boolean {
    return this.allows(sourceCapability(source));
  }

  recordingChild(): string | null {
    return this.state.kind === "ready" &&
      this.state.child.childId === this.bound &&
      this.allows("expression.audio")
      ? this.bound
      : null;
  }

  researchAudio(): boolean {
    return this.state.kind === "research" && this.allows("expression.audio");
  }

  expressionContext(): { childId: string; sessionId: string } | null {
    if (this.state.kind !== "ready" || !this.sessionId || !this.allows("expression.text"))
      return null;
    return { childId: this.state.child.childId, sessionId: this.sessionId };
  }

  path(pathname: string): string {
    return `${pathname}${location.search}${location.hash}`;
  }

  render(mode: "idle" | "recording" | "busy", source: InputSource | null): void {
    const state = this.matchesLocation() ? this.state : { kind: "loading" as const };
    const query = new URLSearchParams(location.search);
    renderChildContext(
      state,
      query.has("childId") || query.has("context") || ["error", "empty"].includes(state.kind),
      (capability) => this.allows(capability),
      mode,
      source,
      this.recordingChild() !== null,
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
    window.clearTimeout(this.expiryTimer);
    this.expires = Number.POSITIVE_INFINITY;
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
    const childrenContext = contexts.length === 1 && contexts[0] === "children";
    if (!ids.length && childrenContext) {
      this.state = { kind: "empty" };
      this.changed();
      return;
    }
    if (
      (ids.length > 0 && (ids.length !== 1 || !validChildId(childId))) ||
      (contexts.length > 0 && !childrenContext)
    ) {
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
      const result = await resolveExpressionContext(childId, controller.signal);
      if (!this.current(generation, controller)) return;
      if (result.boundChildId && !childId) {
        const destination = new URL(location.href);
        destination.searchParams.set("childId", result.boundChildId);
        history.replaceState(
          null,
          "",
          destination.pathname + destination.search + destination.hash,
        );
        this.selection = location.search;
      }
      this.state = result.state;
      this.bound = result.boundChildId;
      this.sessionId = result.sessionId ?? null;
      if (result.remainingMs !== null) {
        this.expires = performance.now() + result.remainingMs;
        this.expiryTimer = window.setTimeout(
          () => void this.load(),
          Math.min(result.remainingMs, 2147483647),
        );
      }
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
