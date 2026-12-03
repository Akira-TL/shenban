import { fetchOfflineIllustration } from "../../child-context/offline-illustration.ts";
import type { PracticeItem, ScenarioIllustrationSource } from "../api/catalog.ts";

interface Illustration {
  readonly source: ScenarioIllustrationSource;
  url: string | null;
  loading?: Promise<IllustrationReply>;
}

export interface IllustrationReply {
  readonly status: number | null;
  readonly url: string | null;
}

const unavailable = { status: null, url: null };
export const uncachedIllustration = { status: 0, url: null };

export class ScenarioIllustrations {
  private readonly images = new Map<string, Illustration>();
  private readonly requests = new AbortController();

  constructor(items: readonly PracticeItem[], previous?: ScenarioIllustrations) {
    for (const item of items) {
      if (item.kind !== "scenario" || !item.imageAssetId || !item.illustration) continue;
      const key = item.imageAssetId.toLowerCase();
      if (this.images.has(key)) continue;
      const source = item.illustration;
      const same = previous?.images.get(key);
      let url: string | null = null;
      if (
        same?.url &&
        same.source.url === source.url &&
        same.source.mime === source.mime &&
        same.source.byteSize === source.byteSize
      ) {
        url = same.url;
        same.url = null;
      }
      this.images.set(key, { source, url });
    }
    previous?.dispose();
  }

  url(assetId: string | null): string | null {
    return assetId ? (this.images.get(assetId.toLowerCase())?.url ?? null) : null;
  }

  cover(): string | null {
    for (const image of this.images.values()) if (image.url) return image.url;
    return null;
  }

  async load(
    assetId: string,
    pageSignal: AbortSignal,
    current: () => boolean,
  ): Promise<IllustrationReply> {
    if (pageSignal.aborted || !current()) return unavailable;
    const image = this.images.get(assetId.toLowerCase());
    if (!image) return uncachedIllustration;
    if (image.url) return { status: 200, url: image.url };
    if (image.loading) return image.loading;

    const signal = AbortSignal.any([pageSignal, this.requests.signal]);
    const loading = this.fetch(image, signal, current);
    image.loading = loading;
    try {
      return await loading;
    } finally {
      image.loading = undefined;
    }
  }

  private async fetch(
    image: Illustration,
    signal: AbortSignal,
    current: () => boolean,
  ): Promise<IllustrationReply> {
    try {
      const { status, blob } = await fetchOfflineIllustration(image.source, signal);
      if (signal.aborted || !current()) return unavailable;
      if (!blob) return { status, url: null };

      const preview = new Image();
      const url = URL.createObjectURL(blob);
      const revoke = () => URL.revokeObjectURL(url);
      signal.addEventListener("abort", revoke, { once: true });
      try {
        preview.src = url;
        await preview.decode();
        if (signal.aborted || !current()) return unavailable;
        image.url = url;
        return { status, url };
      } finally {
        signal.removeEventListener("abort", revoke);
        preview.removeAttribute("src");
        if (image.url !== url) revoke();
      }
    } catch {
      return unavailable;
    }
  }

  dispose(): void {
    this.requests.abort();
    for (const image of this.images.values()) if (image.url) URL.revokeObjectURL(image.url);
    this.images.clear();
  }
}
