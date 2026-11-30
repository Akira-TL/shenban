import { canvasBlob } from "./photo.ts";

export class AvatarCamera {
  private stream: MediaStream | null = null;
  private video: HTMLVideoElement | null = null;
  private generation = 0;
  private interrupt: (() => void) | null = null;

  get running(): boolean {
    return this.stream !== null;
  }

  async start(video: HTMLVideoElement, interrupted: () => void): Promise<boolean> {
    this.stop();
    const generation = this.generation;
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("当前浏览器无法使用摄像头，可以改用虚拟头像或相册。");
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: "user" },
          width: { ideal: 1280 },
          height: { ideal: 1280 },
        },
        audio: false,
      });
    } catch (error: unknown) {
      if (generation !== this.generation) return false;
      throw new Error(cameraError(error));
    }
    if (generation !== this.generation || document.hidden || !video.isConnected) {
      stream.getTracks().forEach((track) => track.stop());
      return false;
    }
    this.stream = stream;
    this.video = video;
    this.interrupt = () => {
      if (this.stream !== stream) return;
      this.stop();
      interrupted();
    };
    stream.getVideoTracks().forEach((track) => {
      track.addEventListener("ended", this.interruptTrack);
    });
    video.addEventListener("error", this.interruptTrack);
    video.srcObject = stream;
    try {
      await video.play();
    } catch {
      if (generation !== this.generation) return false;
      this.stop();
      throw new Error("摄像头预览未能启动，可以重试或选择虚拟头像、相册。");
    }
    if (generation !== this.generation) return false;
    return true;
  }

  async capture(): Promise<File> {
    const video = this.video;
    if (!this.stream || !video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) {
      throw new Error("摄像头还没有可用画面，请等待预览后再拍摄。");
    }
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 2048 / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
    const context = canvas.getContext("2d");
    if (!context) {
      this.stop();
      throw new Error("当前浏览器无法处理拍摄画面，请改选虚拟头像或相册。");
    }
    try {
      context.drawImage(video, 0, 0, canvas.width, canvas.height);
    } finally {
      this.stop();
    }
    const blob = await canvasBlob(canvas, 0.9);
    return new File([blob], "camera-test.jpg", { type: "image/jpeg" });
  }

  stop(): void {
    this.generation += 1;
    const stream = this.stream;
    this.stream = null;
    this.interrupt = null;
    if (stream) {
      stream.getTracks().forEach((track) => {
        track.removeEventListener("ended", this.interruptTrack);
        track.stop();
      });
    }
    if (this.video) {
      this.video.removeEventListener("error", this.interruptTrack);
      this.video.pause();
      this.video.srcObject = null;
      this.video = null;
    }
  }

  private readonly interruptTrack = (): void => {
    this.interrupt?.();
  };
}

function cameraError(error: unknown): string {
  if (error instanceof DOMException) {
    if (error.name === "NotAllowedError" || error.name === "SecurityError") {
      return "摄像头权限未获允许。原头像保持不变，可以选择虚拟头像或相册。";
    }
    if (error.name === "NotFoundError" || error.name === "OverconstrainedError") {
      return "没有找到可用摄像头，可以选择虚拟头像或相册。";
    }
    if (error.name === "NotReadableError") {
      return "摄像头正在被占用或无法使用。请关闭其他占用后重试，或改用其他来源。";
    }
  }
  return "摄像头暂时无法打开，可以重试或选择虚拟头像、相册。";
}
