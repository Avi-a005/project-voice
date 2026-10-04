// Microphone capture: converts the (already resampled) float signal of a 16 kHz
// AudioContext into 16-bit PCM packets of 20 ms and posts them to the page.
// Also reports a smoothed input level for the microphone meter.
class CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samplesPerPacket = Math.round(sampleRate * 0.02);
    this.buffer = new Int16Array(this.samplesPerPacket);
    this.filled = 0;
    this.level = 0;
    this.sinceLevel = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    let peak = 0;
    for (let i = 0; i < channel.length; i++) {
      const s = Math.max(-1, Math.min(1, channel[i]));
      peak = Math.max(peak, Math.abs(s));
      this.buffer[this.filled++] = s < 0 ? s * 0x8000 : s * 0x7fff;
      if (this.filled === this.samplesPerPacket) {
        const packet = this.buffer.buffer.slice(0);
        this.port.postMessage({ type: "audio", packet }, [packet]);
        this.filled = 0;
      }
    }
    this.level = Math.max(peak, this.level * 0.85);
    this.sinceLevel += channel.length;
    if (this.sinceLevel >= sampleRate / 20) {
      this.port.postMessage({ type: "level", level: this.level });
      this.sinceLevel = 0;
    }
    return true;
  }
}

registerProcessor("pv-capture", CaptureProcessor);
