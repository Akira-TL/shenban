interface IllustrationSource {
  readonly url: string;
  readonly mime: string;
  readonly byteSize: number;
}

interface IllustrationResult {
  readonly status: number;
  readonly blob: Blob | null;
}

const maxIllustrationBytes = 2 * 1024 * 1024;
const approvedMimeTypes = ["image/jpeg", "image/png", "image/webp"];

export async function fetchOfflineIllustration(
  source: IllustrationSource,
  signal: AbortSignal,
): Promise<IllustrationResult> {
  if (
    !Number.isSafeInteger(source.byteSize) ||
    source.byteSize < 1 ||
    source.byteSize > maxIllustrationBytes ||
    !approvedMimeTypes.includes(source.mime)
  )
    return { status: 0, blob: null };
  const response = await fetch(source.url, {
    mode: "same-origin",
    credentials: "same-origin",
    redirect: "error",
    cache: "no-store",
    signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]),
  });
  if (response.status !== 200 || response.headers.get("Content-Type") !== source.mime)
    return { status: response.status, blob: null };
  const blob = await response.blob();
  return { status: response.status, blob: blob.size === source.byteSize ? blob : null };
}
