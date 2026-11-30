export function stopPageMedia(): void {
  window.speechSynthesis?.cancel();
  for (const media of document.querySelectorAll<HTMLMediaElement>("audio, video")) {
    media.pause();
    if (media.srcObject instanceof MediaStream) {
      for (const track of media.srcObject.getTracks()) track.stop();
      media.srcObject = null;
    }
  }
}
