type VoiceProperties = Pick<SpeechSynthesisVoice, "lang" | "localService">;

export function selectLocalVoice<T extends VoiceProperties>(voices: readonly T[]): T | undefined {
  return voices.find((voice) => voice.localService && /^zh(?:-|_|$)/i.test(voice.lang));
}

async function availableVoices(synth: SpeechSynthesis): Promise<SpeechSynthesisVoice[]> {
  const voices = synth.getVoices();
  if (voices.length) return voices;
  return new Promise((resolve) => {
    const finish = (): void => {
      window.clearTimeout(timer);
      synth.removeEventListener("voiceschanged", finish);
      resolve(synth.getVoices());
    };
    const timer = window.setTimeout(finish, 1200);
    synth.addEventListener("voiceschanged", finish, { once: true });
  });
}

export class StandardSpeech {
  private generation = 0;

  stop(): void {
    this.generation += 1;
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  }

  async play(
    text: string,
    ended: () => void,
    failed: (message: string) => void,
    started?: () => void,
  ): Promise<void> {
    if (!("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window)) {
      throw new Error("当前设备暂时不能播放标准语音，仍可以把大字给对方看");
    }
    this.stop();
    const generation = this.generation;
    const voice = selectLocalVoice(await availableVoices(window.speechSynthesis));
    if (generation !== this.generation) return;
    if (!voice) throw new Error("这台设备暂无可用的本地中文音色，仍可以把大字给对方看");
    const utterance = new window.SpeechSynthesisUtterance(text);
    utterance.voice = voice;
    utterance.lang = voice.lang;
    utterance.rate = 0.9;
    utterance.onstart = () => {
      if (generation === this.generation) started?.();
    };
    utterance.onend = () => {
      if (generation === this.generation) ended();
    };
    utterance.onerror = () => {
      if (generation === this.generation) failed("这次语音没有播放成功，可以重试或直接展示文字");
    };
    window.speechSynthesis.speak(utterance);
  }
}
