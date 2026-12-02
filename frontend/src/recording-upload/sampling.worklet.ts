declare abstract class AudioWorkletProcessor {
  readonly port: MessagePort;
  abstract process(inputs: Float32Array[][]): boolean;
}

declare function registerProcessor(name: string, processor: typeof AudioWorkletProcessor): void;

class RecordingInput extends AudioWorkletProcessor {
  process(inputs: Float32Array[][]): boolean {
    const channel = inputs[0]?.[0];
    if (channel?.length) {
      const samples = channel.slice();
      this.port.postMessage(samples.buffer, [samples.buffer]);
    }
    return true;
  }
}

registerProcessor("shenban-recording-input", RecordingInput);
export {};
