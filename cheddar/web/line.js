// The sound of a call: what the microphone hears goes out as 16-bit blocks at 16 kHz, and what arrives like that is played.
const RATE = 16000, BLOCK = 640, REACH = 8;     // 40 ms, and how many samples to each side a new one is made of
class Line extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / RATE;
    this.heard = [];            // from the microphone, not used yet
    this.at = REACH * this.step;
    this.block = new Int16Array(BLOCK);
    this.used = 0;
    this.store = new Float32Array(RATE);        // a ring of what has arrived
    this.start = 0;
    this.count = 0;
    this.play = 0;              // how far into the next sample
    this.flowing = false;
    this.port.onmessage = ({ data }) => this.add(new Int16Array(data));
  }
  add(sound) {
    for (const value of sound) {
      if (this.count === this.store.length) { this.start = (this.start + 1) % this.store.length; this.count--; }
      this.store[(this.start + this.count++) % this.store.length] = value / 32768;
    }
    const most = 0.5 * RATE;
    if (this.count > most) { this.start = (this.start + this.count - most) % this.store.length; this.count = most; }     // fallen behind: skip, or it stays behind
    if (this.count > 0.1 * RATE) this.flowing = true;
  }
  send(channel) {
    this.heard.push(...channel);
    const wide = REACH * this.step;
    while (this.at + wide < this.heard.length) {
      let sum = 0;
      for (let i = Math.ceil(this.at - wide); i <= this.at + wide; i++) {
        const x = (i - this.at) / this.step, near = Math.abs(x) < 1e-6 ? 1 : Math.sin(Math.PI * x) / (Math.PI * x);
        sum += this.heard[i] * near * Math.cos(Math.PI / 2 * x / REACH) ** 2;
      }
      this.block[this.used++] = Math.max(-1, Math.min(1, sum / this.step)) * 32767;
      this.at += this.step;
      if (this.used === BLOCK) {
        this.port.postMessage(this.block.slice().buffer);
        this.used = 0;
      }
    }
    const done = Math.floor(this.at - wide);
    if (done > 0) { this.heard.splice(0, done); this.at -= done; }
  }
  process(inputs, outputs) {
    if (inputs[0][0]) this.send(inputs[0][0]);
    const out = outputs[0][0];
    for (let i = 0; i < out.length; i++) {
      if (!this.flowing || this.count < 2) { this.flowing = false; out[i] = 0; continue; }
      const a = this.store[this.start], b = this.store[(this.start + 1) % this.store.length];
      out[i] = a + (b - a) * this.play;
      this.play += RATE / sampleRate;
      while (this.play >= 1) { this.play -= 1; this.start = (this.start + 1) % this.store.length; this.count--; }
    }
    return true;
  }
}
registerProcessor("line", Line);
