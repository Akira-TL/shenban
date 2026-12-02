import assert from "node:assert/strict";
import { test, type TestContext } from "node:test";
import { AudioCapture, MAX_LOCAL_CAPTURE_MS, type CaptureFrame } from "../../audio/capture.ts";

class Track extends EventTarget {
  stops = 0;
  readyState = "live";
  stop(): void {
    this.stops++;
    this.readyState = "ended";
  }
}

class SampleNode extends EventTarget {
  disconnected = false;
  connect(): void {}
  disconnect(): void {
    this.disconnected = true;
  }
  deliver(input: Float32Array): void {
    this.dispatchEvent(
      Object.assign(new Event("audioprocess"), {
        inputBuffer: { numberOfChannels: 1, getChannelData: () => input },
        outputBuffer: { getChannelData: () => new Float32Array(input.length) },
      }),
    );
  }
}

function globals(t: TestContext, acquire: (constraints: MediaStreamConstraints) => Promise<Track>) {
  const nodes: SampleNode[] = [];
  const contexts: { closed: boolean }[] = [];
  class Context extends EventTarget {
    readonly sampleRate = 16000;
    readonly destination = new SampleNode();
    state = "suspended";
    closed = false;
    constructor() {
      super();
      contexts.push(this);
    }
    async resume(): Promise<void> {
      this.state = "running";
    }
    async close(): Promise<void> {
      this.closed = true;
      this.state = "closed";
    }
    createMediaStreamSource(): SampleNode {
      return new SampleNode();
    }
    createScriptProcessor(): SampleNode {
      const node = new SampleNode();
      nodes.push(node);
      return node;
    }
  }
  function replace(key: string, value: unknown): void {
    const previous = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, value });
    t.after(() => {
      if (previous) Object.defineProperty(globalThis, key, previous);
      else Reflect.deleteProperty(globalThis, key);
    });
  }
  replace("AudioContext", Context);
  replace("navigator", {
    mediaDevices: {
      getUserMedia: async (constraints: MediaStreamConstraints) => {
        const track = await acquire(constraints);
        return { getAudioTracks: () => [track], getTracks: () => [track] };
      },
    },
  });
  return { nodes, contexts };
}

test("质量检查录音关闭浏览器增益、降噪和回声消除", async (t) => {
  let requested: MediaStreamConstraints | undefined;
  globals(t, async (constraints) => {
    requested = constraints;
    return new Track();
  });
  const capture = new AudioCapture();
  t.after(() => capture.cancel());
  const options = { maximumMs: 1000, preserveLevels: true };
  assert.equal(await capture.start(options), true);
  assert.deepEqual(requested, {
    audio: {
      autoGainControl: { exact: false },
      noiseSuppression: { exact: false },
      echoCancellation: { exact: false },
    },
    video: false,
  });
});

test("家长补采的本机预览按实际帧数在 60 秒释放音轨", async (t) => {
  const track = new Track();
  const { nodes } = globals(t, async () => track);
  const input = new AudioCapture();
  t.after(() => input.cancel());
  let limited = 0;
  assert.equal(
    await input.start({ maximumMs: MAX_LOCAL_CAPTURE_MS, limit: () => limited++ }),
    true,
  );
  assert.ok(nodes[0]);
  nodes[0].deliver(new Float32Array(60 * 16000 + 120).fill(0.1));
  assert.equal(limited, 1);
  assert.equal(track.readyState, "ended");
  const wave = await input.finish();
  assert.equal(wave.size, 44 + 60 * 16000 * 2);
  assert.equal(track.stops, 1);
});

test("实际收到的样本决定毫秒、均方根幅值和PCM字节，结束即释放采样节点、音轨与上下文", async (t) => {
  const track = new Track();
  let permissions = 0;
  const { nodes, contexts } = globals(t, async () => {
    permissions++;
    return track;
  });
  const input = new AudioCapture(),
    reports: CaptureFrame[] = [];
  t.after(() => input.cancel());
  input.prepare();
  assert.equal(permissions, 0);
  await input.start({ frame: (report) => reports.push(report) });
  assert.ok(nodes[0]);
  assert.deepEqual(reports, []);
  nodes[0].deliver(new Float32Array(1600).fill(-0.5));
  nodes[0].deliver(new Float32Array(1600));
  assert.deepEqual(reports, [
    { durationMs: 100, amplitude: 0.5 },
    { durationMs: 200, amplitude: 0 },
  ]);
  const wav = await input.finish();
  const bytes = new DataView(await wav.arrayBuffer());
  assert.equal(bytes.byteLength, 6444);
  assert.equal(bytes.getInt16(44, true), -16384);
  assert.equal(bytes.getInt16(3244, true), 0);
  assert.equal(track.stops, 1);
  assert.equal(nodes[0].disconnected, true);
  assert.equal(contexts[0]?.closed, true);
  assert.equal(input.running, false);
});

test("麦克风授权迟到时只释放旧音轨，随后开始的采样保持独立", async (t) => {
  let allowOld: (track: Track) => void = () => {};
  const pending = new Promise<Track>((resolve) => {
    allowOld = resolve;
  });
  const old = new Track(),
    latest = new Track();
  let requests = 0;
  const { contexts } = globals(t, () => (++requests === 1 ? pending : Promise.resolve(latest)));
  const input = new AudioCapture();
  t.after(() => input.cancel());
  const opening = input.start();
  input.cancel();
  assert.equal(await input.start(), true);
  allowOld(old);
  assert.equal(await opening, false);
  assert.equal(old.stops, 1);
  assert.equal(latest.stops, 0);
  assert.equal(contexts[0]?.closed, true);
  assert.equal(input.running, true);
});

test("无帧时拒绝生成文件，系统音轨中断后迟到的帧不再进入本地片段", async (t) => {
  let track = new Track();
  const { nodes } = globals(t, async () => track);
  const input = new AudioCapture();
  t.after(() => input.cancel());
  await input.start();
  await assert.rejects(input.finish(), /没有收到音频帧/);
  track = new Track();
  let interrupted = "",
    observations = 0;
  await input.start({
    interrupted: (value) => {
      interrupted = value;
    },
    frame: () => {
      observations++;
    },
  });
  track.dispatchEvent(new Event("ended"));
  nodes[1]?.deliver(new Float32Array(1600).fill(0.125));
  assert.match(interrupted, /中断/);
  assert.equal(observations, 0);
  assert.equal(track.stops, 1);
  await assert.rejects(input.finish(), /没有可提交/);
});

test("帧数达到上限立即停麦并保留准确长度，末块只取允许的帧", async (t) => {
  const track = new Track();
  const { nodes } = globals(t, async () => track);
  const input = new AudioCapture();
  let limits = 0;
  await input.start({
    maximumMs: 100,
    limit: () => {
      limits++;
    },
  });
  nodes[0]?.deliver(new Float32Array(2048).fill(1));
  nodes[0]?.deliver(new Float32Array(1024).fill(1));
  assert.equal(limits, 1);
  assert.equal(track.stops, 1);
  assert.equal((await input.finish()).size, 3244);
});
