/**
 * AudioWorklet processor — runs in the dedicated audio thread.
 *
 * Responsibilities:
 *   1. Receive Float32 audio samples from the microphone (any sample rate).
 *   2. Convert Float32 → Int16 PCM.
 *   3. Transfer the Int16 buffer to the main thread via port.postMessage.
 *
 * Why AudioWorklet (not ScriptProcessorNode)?
 *   ScriptProcessorNode runs on the main thread → GC pauses cause glitches.
 *   AudioWorklet runs in the real-time audio rendering thread → zero glitches,
 *   lower latency, and is the modern W3C standard (ScriptProcessorNode deprecated).
 */

class AudioCaptureProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super(options);
    this._buffer = new Int16Array(0);
  }

  /**
   * Called for every 128-sample render quantum by the Web Audio engine.
   * Must return true to keep the processor alive.
   */
  process(inputs /*, outputs, parameters */) {
    const input = inputs[0];
    if (!input || input.length === 0) return true;

    const channelData = input[0]; // mono — we only capture channel 0

    // Convert Float32 [-1.0, 1.0] → Int16 [-32768, 32767]
    const int16 = new Int16Array(channelData.length);
    for (let i = 0; i < channelData.length; i++) {
      const s = Math.max(-1.0, Math.min(1.0, channelData[i]));
      int16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }

    // Transfer ownership of the underlying ArrayBuffer to avoid a copy
    this.port.postMessage(int16.buffer, [int16.buffer]);
    return true;
  }
}

registerProcessor('audio-capture-processor', AudioCaptureProcessor);
