/**
 * Waveform visualizer using Canvas API.
 * Draws a real-time audio waveform with the pipeline's accent colour.
 */

class WaveformVisualizer {
  /**
   * @param {HTMLCanvasElement} canvas
   */
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this._samples = new Float32Array(256).fill(0);
    this._animFrame = null;
    this._speaking = false;
    this._resize();
    window.addEventListener('resize', () => this._resize());
    this._draw();
  }

  _resize() {
    const dpr = window.devicePixelRatio || 1;
    const rect = this.canvas.getBoundingClientRect();
    this.canvas.width  = rect.width  * dpr;
    this.canvas.height = rect.height * dpr;
    this.ctx.scale(dpr, dpr);
    this._w = rect.width;
    this._h = rect.height;
  }

  /**
   * Push new Int16Array audio samples for visualisation.
   * @param {Int16Array} int16
   */
  pushSamples(int16) {
    // Downsample to _samples length
    const step = Math.floor(int16.length / this._samples.length) || 1;
    for (let i = 0; i < this._samples.length; i++) {
      this._samples[i] = (int16[i * step] || 0) / 32768;
    }
  }

  setSpeaking(speaking) {
    this._speaking = speaking;
  }

  _draw() {
    this._animFrame = requestAnimationFrame(() => this._draw());
    const { ctx, _w: w, _h: h } = this;

    // Clear
    ctx.clearRect(0, 0, w, h);

    // Background gradient
    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, 'rgba(0,212,255,0.04)');
    grad.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, w, h);

    // Waveform
    const colour = this._speaking ? '#00ffa3' : '#00d4ff';
    ctx.strokeStyle = colour;
    ctx.lineWidth   = 1.5;
    ctx.shadowColor = colour;
    ctx.shadowBlur  = this._speaking ? 8 : 4;

    ctx.beginPath();
    const sliceW = w / this._samples.length;
    for (let i = 0; i < this._samples.length; i++) {
      const x = i * sliceW;
      const y = (1 - (this._samples[i] * 0.8 + 0.5)) * h;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();

    // Fade old samples back toward zero (decay)
    for (let i = 0; i < this._samples.length; i++) {
      this._samples[i] *= 0.88;
    }
  }

  destroy() {
    if (this._animFrame) cancelAnimationFrame(this._animFrame);
  }
}

// Expose globally (loaded via <script> before module)
window.WaveformVisualizer = WaveformVisualizer;
