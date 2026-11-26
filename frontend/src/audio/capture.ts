interface ActiveRecording {
  readonly recorder: MediaRecorder;
  readonly stream: MediaStream;
  readonly chunks: Blob[];
}

export class AudioCapture {
  private active: ActiveRecording | null = null;
  private generation = 0;

  get running(): boolean {
    return this.active?.recorder.state === "recording";
  }

  async start(): Promise<boolean> {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      throw new Error("当前浏览器暂时无法录音，可以上传录音或直接打字");
    }
    const generation = ++this.generation;
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
    } catch {
      throw new Error("没有获得麦克风权限，可以允许录音后重试，也可以上传录音或直接打字");
    }
    if (generation !== this.generation) {
      stream.getTracks().forEach((track) => track.stop());
      return false;
    }
    try {
      const recorder = new MediaRecorder(stream);
      const chunks: Blob[] = [];
      recorder.addEventListener("dataavailable", (event: BlobEvent) => {
        if (event.data.size) chunks.push(event.data);
      });
      recorder.addEventListener("error", () => stream.getTracks().forEach((track) => track.stop()));
      this.active = { recorder, stream, chunks };
      recorder.start();
      return true;
    } catch {
      stream.getTracks().forEach((track) => track.stop());
      this.active = null;
      throw new Error("麦克风暂时无法开始录音，可以换用上传录音或直接打字");
    }
  }

  async finish(): Promise<Blob> {
    const active = this.active;
    if (!active || active.recorder.state === "inactive") {
      this.cancel();
      throw new Error("这次录音没有完成，可以重新录制或直接打字");
    }
    return new Promise((resolve, reject) => {
      active.recorder.addEventListener(
        "stop",
        () => {
          active.stream.getTracks().forEach((track) => track.stop());
          if (this.active === active) this.active = null;
          const blob = new Blob(active.chunks, { type: active.recorder.mimeType });
          if (blob.size) resolve(blob);
          else reject(new Error("这次没有录到声音，请重新录制"));
        },
        { once: true },
      );
      active.recorder.addEventListener(
        "error",
        () => {
          this.cancel();
          reject(new Error("录音中断了，可以重新录制或直接打字"));
        },
        { once: true },
      );
      active.recorder.stop();
    });
  }

  cancel(): void {
    this.generation += 1;
    const active = this.active;
    this.active = null;
    if (!active) return;
    if (active.recorder.state !== "inactive") active.recorder.stop();
    active.stream.getTracks().forEach((track) => track.stop());
  }
}
