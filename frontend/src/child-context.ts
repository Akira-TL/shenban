import type { InputSource } from "./state.ts";
import { fetchChild } from "./child-context/contracts.ts";
import type { ChildContextState, ExpressionCapability } from "./child-context/contracts.ts";
import { renderChildContext, retryContext, sourceCapability } from "./child-context/view.ts";

export class ChildContext {
  private state: ChildContextState = { kind: "inactive" };
  private selection: readonly string[] = [];
  private active = false;
  private generation = 0;
  private request: AbortController | null = null;

  constructor(private readonly changed: () => void) {
    retryContext.addEventListener("click", () => void this.load());
  }

  private matchesLocation(): boolean {
    const ids = new URLSearchParams(location.search).getAll("childId");
    return ids.length === this.selection.length && ids.every((id, i) => id === this.selection[i]);
  }

  allows(capability: ExpressionCapability): boolean {
    if (!this.active || !this.matchesLocation()) return false;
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
    renderChildContext(
      state,
      new URLSearchParams(location.search).has("childId"),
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
    this.cancel();
    this.state = { kind: "inactive" };
    this.changed();
  }

  private cancel(): void {
    this.generation += 1;
    this.request?.abort();
    this.request = null;
  }

  private current(generation: number, controller: AbortController): boolean {
    return (
      this.active &&
      generation === this.generation &&
      !controller.signal.aborted &&
      this.matchesLocation()
    );
  }

  private async load(): Promise<void> {
    this.cancel();
    this.active = true;
    this.selection = new URLSearchParams(location.search).getAll("childId");
    const childId = this.selection[0];
    if (!this.selection.length) {
      this.state = { kind: "research" };
      this.changed();
      return;
    }
    if (this.selection.length !== 1 || !childId?.trim()) {
      this.state = { kind: "error", message: "儿童链接无效，请由监护人重新打开对应儿童。" };
      this.changed();
      return;
    }
    const generation = this.generation;
    const controller = new AbortController();
    this.request = controller;
    this.state = { kind: "loading" };
    this.changed();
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
