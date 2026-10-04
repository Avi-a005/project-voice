"use client";

/** Server events of the voice protocol (see apps/api/app/voice/protocol.py). */
export type VoiceEvent =
  | { type: "ready"; conversation_id: string; services: Record<string, string>; recording: boolean }
  | { type: "user_started_speaking" | "user_stopped_speaking" }
  | { type: "bot_started_speaking" | "bot_stopped_speaking" | "interrupt" }
  | { type: "transcript"; role: "user"; text: string }
  | { type: "bot_text"; text: string }
  | { type: "tool_call"; name: string; arguments: Record<string, unknown> }
  | { type: "tool_result"; name: string; status: string; duration_ms: number; execution_id: string | null }
  | { type: "turn_metrics"; [key: string]: unknown }
  | {
      type: "workflow";
      ok: boolean;
      entered: { node_id: string; name: string; type: string }[];
      node: { id: string; name: string } | null;
      ended: boolean;
    }
  | { type: "sources"; sources: { title: string; heading: string | null }[]; duration_ms: number }
  | { type: "ended"; reason: string }
  | { type: "error"; message: string };

export type CallState = "connecting" | "live" | "ended" | "error";

export interface CallHandlers {
  onEvent: (event: VoiceEvent) => void;
  onState: (state: CallState, detail?: string) => void;
  onLevel?: (level: number) => void;
}

const CLOSE_REASONS: Record<number, string> = {
  4401: "The call link expired. Start the call again.",
  4403: "This page is not allowed to open voice calls.",
  4422: "The agent voice setup is incomplete.",
  4429: "Too many calls are running in this workspace. Try again shortly.",
};

/** WebSocket URL for a voice session. Development talks to the API directly,
 * because the Next.js dev proxy does not forward WebSockets. */
export function voiceSocketUrl(
  path: string,
  token: string,
  location: Pick<Location, "protocol" | "host" | "port"> = window.location,
): string {
  const configured = process.env.NEXT_PUBLIC_VOICE_WS_ORIGIN;
  let base: string;
  if (configured) base = configured.replace(/\/$/, "");
  else if (location.port === "3000") base = "ws://127.0.0.1:8000";
  else base = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/api";
  return base + path + "?token=" + encodeURIComponent(token);
}

export function closeReason(code: number): string | undefined {
  return CLOSE_REASONS[code];
}

export class VoiceCall {
  private ws: WebSocket | null = null;
  private stream: MediaStream | null = null;
  private captureCtx: AudioContext | null = null;
  private playbackCtx: AudioContext | null = null;
  private playbackNode: AudioWorkletNode | null = null;
  private audioEl: HTMLAudioElement | null = null;
  private ended = false;

  constructor(private readonly handlers: CallHandlers) {}

  async connect(url: string, outputSampleRate: number, inputSampleRate: number): Promise<void> {
    this.handlers.onState("connecting");
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
    } catch {
      this.fail("Microphone access was blocked. Allow it in the browser and try again.");
      return;
    }

    this.playbackCtx = new AudioContext({ sampleRate: outputSampleRate });
    await this.playbackCtx.audioWorklet.addModule("/audio/playback-worklet.js");
    this.playbackNode = new AudioWorkletNode(this.playbackCtx, "pv-playback");
    // Route agent audio through a media element so browser echo cancellation
    // can use it as the reference signal.
    const destination = this.playbackCtx.createMediaStreamDestination();
    this.playbackNode.connect(destination);
    this.audioEl = new Audio();
    this.audioEl.srcObject = destination.stream;
    await this.audioEl.play().catch(() => undefined);

    this.captureCtx = new AudioContext({ sampleRate: inputSampleRate });
    await this.captureCtx.audioWorklet.addModule("/audio/capture-worklet.js");
    const capture = new AudioWorkletNode(this.captureCtx, "pv-capture");
    this.captureCtx.createMediaStreamSource(this.stream).connect(capture);

    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    capture.port.onmessage = (event: MessageEvent<{ type: string; packet?: ArrayBuffer; level?: number }>) => {
      if (event.data.type === "audio" && event.data.packet && ws.readyState === WebSocket.OPEN) {
        ws.send(event.data.packet);
      } else if (event.data.type === "level" && typeof event.data.level === "number") {
        this.handlers.onLevel?.(event.data.level);
      }
    };
    ws.onmessage = (message: MessageEvent<ArrayBuffer | string>) => {
      if (typeof message.data !== "string") {
        this.playbackNode?.port.postMessage({ type: "audio", packet: message.data }, [message.data]);
        return;
      }
      const event = JSON.parse(message.data) as VoiceEvent;
      if (event.type === "interrupt") this.playbackNode?.port.postMessage({ type: "flush" });
      if (event.type === "ready") this.handlers.onState("live");
      this.handlers.onEvent(event);
    };
    ws.onclose = (event: CloseEvent) => {
      if (this.ended) return;
      const reason = closeReason(event.code);
      if (reason) this.fail(reason);
      else this.finish();
    };
    ws.onerror = () => {
      if (!this.ended) this.fail("Could not connect to the voice service.");
    };
  }

  hangUp(): void {
    this.finish();
  }

  private fail(message: string): void {
    this.cleanup();
    this.handlers.onState("error", message);
  }

  private finish(): void {
    this.cleanup();
    this.handlers.onState("ended");
  }

  private cleanup(): void {
    if (this.ended) return;
    this.ended = true;
    this.ws?.close();
    this.stream?.getTracks().forEach((track) => track.stop());
    void this.captureCtx?.close();
    void this.playbackCtx?.close();
    if (this.audioEl) this.audioEl.srcObject = null;
  }
}
