/* Resample microphone audio to 16-kHz, signed 16-bit PCM for Gemini Live. */
class LifeSyncMicrophone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = [];
    this.accumulator = 0;
  }
  process(inputs) {
    const input = inputs[0]?.[0];
    if (!input) return true;
    for (let i = 0; i < input.length; i++) {
      this.accumulator += 16000 / sampleRate;
      if (this.accumulator >= 1) {
        this.accumulator -= 1;
        this.samples.push(Math.max(-1, Math.min(1, input[i])));
      }
      if (this.samples.length >= 640) {
        const pcm = new Int16Array(this.samples.length);
        for (let j = 0; j < this.samples.length; j++) {
          pcm[j] = Math.round(this.samples[j] * (this.samples[j] < 0 ? 32768 : 32767));
        }
        const rms = Math.sqrt(this.samples.reduce((sum, value) => sum + value * value, 0) / this.samples.length);
        this.port.postMessage({type: 'level', rms});
        this.port.postMessage(pcm.buffer, [pcm.buffer]);
        this.samples.length = 0;
      }
    }
    return true;
  }
}
registerProcessor('lifesync-microphone', LifeSyncMicrophone);
