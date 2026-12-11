/* Convert Web Audio microphone Float32 into 16 kHz, signed 16-bit mono PCM.
   Level reports are based on actual samples; a running worklet can produce silence. */
class LifeSyncMicrophone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = new Float32Array(640);
    this.count = 0;
    this.position = 0;
    this.emptyBlocks = 0;
  }
  process(inputs) {
    const input = inputs[0] && inputs[0][0];
    if (!input || !input.length) {
      if (++this.emptyBlocks % 400 === 0) this.port.postMessage({type:'input_missing'});
      return true;
    }
    this.emptyBlocks = 0;
    for (let i = 0; i < input.length; i++) {
      this.position += 16000 / sampleRate;
      if (this.position < 1) continue;
      this.position -= 1;
      const sample = Number.isFinite(input[i]) ? Math.max(-1, Math.min(1, input[i])) : 0;
      this.samples[this.count++] = sample;
      if (this.count === 640) {
        let power = 0, peak = 0;
        const pcm = new Int16Array(640);
        for (let j = 0; j < 640; j++) {
          const x = this.samples[j];
          power += x*x;
          peak = Math.max(peak, Math.abs(x));
          pcm[j] = Math.round(x * (x < 0 ? 32768 : 32767));
        }
        this.port.postMessage({type:'level',rms:Math.sqrt(power/640),peak,sampleRate,frames:640});
        this.port.postMessage(pcm.buffer,[pcm.buffer]);
        this.count=0;
      }
    }
    return true;
  }
}
registerProcessor('lifesync-microphone', LifeSyncMicrophone);
