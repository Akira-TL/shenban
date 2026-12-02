type Point = Pick<PointerEvent, "pointerId" | "clientY">;

export class RecordingHold {
  private contact: { id: number; y: number; sliding: boolean } | null = null;

  get active(): boolean {
    return this.contact !== null;
  }
  get sliding(): boolean {
    return this.contact?.sliding ?? false;
  }

  begin(point: Point, ready: Promise<void>, start: () => void): void {
    if (this.contact) return;
    const contact = { id: point.pointerId, y: point.clientY, sliding: false };
    this.contact = contact;
    void ready.then(() => {
      if (this.contact === contact) start();
    });
  }

  move(point: Point): boolean {
    const contact = this.contact;
    if (!contact || point.pointerId !== contact.id) return false;
    const sliding = contact.y - point.clientY >= 60;
    if (sliding === contact.sliding) return false;
    contact.sliding = sliding;
    return true;
  }

  release(point: Point, cancelled: boolean): "discard" | "finish" | null {
    const contact = this.contact;
    if (!contact || point.pointerId !== contact.id) return null;
    this.clear();
    return cancelled || contact.y - point.clientY >= 60 ? "discard" : "finish";
  }

  clear(): void {
    this.contact = null;
  }
}
