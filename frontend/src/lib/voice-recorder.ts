/* Fase 25: captura de microfono para el canal de voz.

   Graba PCM con AudioWorklet (no MediaRecorder: su WebM/Opus no lo decodifica el modelo local de voz
   a texto), mide el nivel en vivo para el medidor y entrega un WAV mono 16 kHz en base64. */

const TARGET_RATE = 16000;

const WORKLET_SOURCE = `
class CaptureProcessor extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel) this.port.postMessage(channel.slice(0));
    return true;
  }
}
registerProcessor("voice-capture", CaptureProcessor);
`;

export type RecordedAudio = { base64: string; mimeType: "audio/wav"; seconds: number };

export class VoiceRecorder {
  private context: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private chunks: Float32Array[] = [];
  private onLevel: (level: number) => void;

  constructor(onLevel: (level: number) => void) {
    this.onLevel = onLevel;
  }

  static supported(): boolean {
    return typeof window !== "undefined" && !!navigator.mediaDevices?.getUserMedia && typeof AudioWorkletNode !== "undefined";
  }

  async start(): Promise<void> {
    this.chunks = [];
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    this.context = new AudioContext();
    const moduleUrl = URL.createObjectURL(new Blob([WORKLET_SOURCE], { type: "application/javascript" }));
    try {
      await this.context.audioWorklet.addModule(moduleUrl);
    } finally {
      URL.revokeObjectURL(moduleUrl);
    }
    this.source = this.context.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.context, "voice-capture");
    this.node.port.onmessage = (event: MessageEvent<Float32Array>) => {
      const frame = event.data;
      this.chunks.push(frame);
      let sum = 0;
      for (let i = 0; i < frame.length; i += 1) sum += frame[i] * frame[i];
      // RMS -> 0..1 con curva suave para que la voz normal llene ~60% del medidor.
      this.onLevel(Math.min(1, Math.sqrt(sum / frame.length) * 6));
    };
    this.source.connect(this.node);
  }

  async stop(): Promise<RecordedAudio | null> {
    const rate = this.context?.sampleRate ?? 48000;
    this.source?.disconnect();
    this.node?.port.close();
    this.node?.disconnect();
    this.stream?.getTracks().forEach((track) => track.stop());
    await this.context?.close().catch(() => undefined);
    this.context = null;
    this.stream = null;
    this.node = null;
    this.source = null;
    this.onLevel(0);
    const total = this.chunks.reduce((acc, chunk) => acc + chunk.length, 0);
    if (total === 0) {
      return null;
    }
    const merged = new Float32Array(total);
    let offset = 0;
    for (const chunk of this.chunks) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }
    this.chunks = [];
    const samples = downsample(merged, rate, TARGET_RATE);
    return { base64: bytesToBase64(encodeWav(samples, TARGET_RATE)), mimeType: "audio/wav", seconds: samples.length / TARGET_RATE };
  }

  cancel(): void {
    void this.stop();
  }
}

function downsample(input: Float32Array, fromRate: number, toRate: number): Float32Array {
  if (fromRate === toRate) return input;
  const ratio = fromRate / toRate;
  const output = new Float32Array(Math.floor(input.length / ratio));
  for (let i = 0; i < output.length; i += 1) {
    // Promedio de la ventana: filtro paso bajo simple que evita aliasing audible.
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j += 1) sum += input[j];
    output[i] = sum / Math.max(1, end - start);
  }
  return output;
}

function encodeWav(samples: Float32Array, rate: number): Uint8Array {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const write = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i));
  };
  write(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  write(8, "WAVE");
  write(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  write(36, "data");
  view.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i += 1) {
    const value = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(44 + i * 2, value < 0 ? value * 0x8000 : value * 0x7fff, true);
  }
  return new Uint8Array(buffer);
}

function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    binary += String.fromCharCode(...bytes.subarray(i, i + step));
  }
  return btoa(binary);
}

export function playBase64Audio(base64: string, mimeType: string): HTMLAudioElement {
  const audio = new Audio(`data:${mimeType};base64,${base64}`);
  void audio.play().catch(() => undefined);
  return audio;
}
