/**
 * Voice AI Pipeline Demo — Main Application
 *
 * Architecture
 * ────────────
 *   Browser mic  →  AudioContext (44.1/48 kHz)
 *        ↓
 *   AudioWorklet (real-time thread)
 *        ↓  Int16 PCM 128-sample quanta
 *   Resampler (downsample to 16 kHz)
 *        ↓  Int16 PCM @ 16 kHz
 *   WebSocket (binary frames)
 *        ↓
 *   FastAPI server → VAD → Whisper → GPT-4o → ElevenLabs
 *        ↓  JSON events + base64 MP3 chunks
 *   Audio playback queue → Web Audio API
 *
 * The AudioWorklet resampler is critical: Whisper expects 16 kHz,
 * but browsers capture at 44.1 or 48 kHz. We use a simple polyphase
 * decimation here (good enough for speech).
 */

// ── Constants ──────────────────────────────────────────────────────────────

const WS_URL          = `ws://${location.host}/ws/voice`;
const TARGET_SR       = 16_000;          // Whisper input sample rate
const SEND_INTERVAL   = 80;              // ms between WebSocket audio sends
const WORKLET_PATH    = '/static/js/audio-processor.worklet.js';

// ── State ──────────────────────────────────────────────────────────────────

let ws                = null;
let audioCtx          = null;
let mediaStream       = null;
let workletNode       = null;
let sourceNode        = null;
let visualizer        = null;
let audioQueue        = [];              // decoded AudioBuffer queue for playback
let isPlaying         = false;
let isConnected       = false;
let isRecording       = false;

// Resample buffer: accumulate worklet samples before sending
let resampleBuffer    = new Int16Array(0);

// UI state
let currentUserTurn   = null;
let currentAsstTurn   = null;
let tokenCount        = 0;

// Metrics for current turn
let turnMetrics       = {};

// ── DOM refs ───────────────────────────────────────────────────────────────

const micBtn          = document.getElementById('mic-btn');
const micBtnLabel     = document.getElementById('mic-btn-label');
const resetBtn        = document.getElementById('reset-btn');
const statusDot       = document.getElementById('status-dot');
const statusText      = document.getElementById('status-text');
const conversation    = document.getElementById('conversation');
const convEmpty       = document.getElementById('conversation-empty');
const stageIndicator  = document.getElementById('stage-indicator');
const tokenCounter    = document.getElementById('token-counter');
const vadLabel        = document.getElementById('vad-label');
const vadRing         = document.querySelector('.vad-ring');

const metricStt       = document.getElementById('metric-stt');
const metricTtft      = document.getElementById('metric-ttft');
const metricTtfb      = document.getElementById('metric-ttfb');
const metricE2e       = document.getElementById('metric-e2e');
const latencyBarCont  = document.getElementById('latency-bar-container');
const barStt          = document.getElementById('bar-stt');
const barTtft         = document.getElementById('bar-ttft');
const barTtfb         = document.getElementById('bar-ttfb');

const cfgVoiceId      = document.getElementById('cfg-voice-id');
const cfgModel        = document.getElementById('cfg-model');

// ── Init ───────────────────────────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', () => {
  const canvas = document.getElementById('waveform-canvas');
  visualizer = new window.WaveformVisualizer(canvas);

  micBtn.disabled = false;
  micBtn.addEventListener('click', toggleSession);
  resetBtn.addEventListener('click', resetSession);
});

// ── Session control ────────────────────────────────────────────────────────

async function toggleSession() {
  if (!isConnected) {
    await startSession();
  } else if (isRecording) {
    stopRecording();
  } else {
    startRecording();
  }
}

async function startSession() {
  setStatus('connecting', 'Connecting…');
  micBtn.disabled = true;

  try {
    // Open WebSocket
    ws = new WebSocket(WS_URL);
    ws.binaryType = 'arraybuffer';

    await new Promise((resolve, reject) => {
      ws.onopen  = resolve;
      ws.onerror = reject;
      ws.onclose = () => reject(new Error('WebSocket closed before open'));
    });

    ws.onmessage = handleServerMessage;
    ws.onerror   = (e) => { console.error('WebSocket error', e); disconnectSession(); };
    ws.onclose   = () => { if (isConnected) disconnectSession(); };

    // Send configuration
    ws.send(JSON.stringify({
      type: 'session.configure',
      config: {
        voice_id: cfgVoiceId.value || undefined,
        model: cfgModel.value,
      },
    }));

    isConnected = true;
    setStatus('connected', 'Connected');
    micBtn.disabled = false;
    resetBtn.disabled = false;

    await startRecording();

  } catch (err) {
    console.error('Connection failed:', err);
    setStatus('error', 'Connection failed');
    micBtn.disabled = false;
  }
}

async function startRecording() {
  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        sampleRate: { ideal: TARGET_SR },
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });

    audioCtx = new AudioContext({ sampleRate: mediaStream.getAudioTracks()[0].getSettings().sampleRate || 48_000 });

    await audioCtx.audioWorklet.addModule(WORKLET_PATH);

    sourceNode = audioCtx.createMediaStreamSource(mediaStream);
    workletNode = new AudioWorkletNode(audioCtx, 'audio-capture-processor');

    workletNode.port.onmessage = (e) => handleWorkletAudio(e.data, audioCtx.sampleRate);
    sourceNode.connect(workletNode);

    isRecording = true;
    micBtnLabel.textContent = 'Stop';
    micBtn.classList.add('recording');
    setStage('🎙 Listening…');

  } catch (err) {
    console.error('Mic access failed:', err);
    setStatus('error', 'Mic access denied');
  }
}

function stopRecording() {
  if (workletNode) { workletNode.disconnect(); workletNode = null; }
  if (sourceNode)  { sourceNode.disconnect(); sourceNode = null; }
  if (audioCtx)    { audioCtx.close(); audioCtx = null; }
  if (mediaStream) { mediaStream.getTracks().forEach(t => t.stop()); mediaStream = null; }

  isRecording = false;
  resampleBuffer = new Int16Array(0);
  micBtnLabel.textContent = 'Start';
  micBtn.classList.remove('recording');
  setVAD(false);
  setStage('Paused');
}

function disconnectSession() {
  stopRecording();
  if (ws) { ws.close(); ws = null; }
  isConnected = false;
  resetBtn.disabled = true;
  micBtnLabel.textContent = 'Connect';
  micBtn.classList.remove('recording');
  setStatus('disconnected', 'Disconnected');
  setStage('—');
}

function resetSession() {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: 'session.reset' }));
  }
  // Clear conversation UI
  Array.from(conversation.querySelectorAll('.turn')).forEach(el => el.remove());
  convEmpty.style.display = 'flex';
  currentUserTurn = null;
  currentAsstTurn = null;
  tokenCount = 0;
  tokenCounter.textContent = '';
  clearMetrics();
}

// ── Audio capture & resampling ─────────────────────────────────────────────

/**
 * Handle raw Int16 PCM from the AudioWorklet.
 * Resample from browser native rate → 16 kHz, then send over WebSocket.
 *
 * @param {ArrayBuffer} buffer  - Int16 samples from worklet (native SR)
 * @param {number}      srcRate - actual AudioContext sample rate
 */
function handleWorkletAudio(buffer, srcRate) {
  const int16 = new Int16Array(buffer);

  // Visualizer (at native rate — fine for display)
  visualizer.pushSamples(int16);

  if (!ws || ws.readyState !== WebSocket.OPEN) return;

  // Resample to 16 kHz using linear interpolation (fast, good enough for speech)
  const resampled = srcRate === TARGET_SR
    ? int16
    : resampleLinear(int16, srcRate, TARGET_SR);

  // Append to buffer
  const merged = new Int16Array(resampleBuffer.length + resampled.length);
  merged.set(resampleBuffer);
  merged.set(resampled, resampleBuffer.length);
  resampleBuffer = merged;

  // Send accumulated buffer every SEND_INTERVAL ms worth of samples
  const samplesPerSend = Math.floor(TARGET_SR * SEND_INTERVAL / 1000);
  if (resampleBuffer.length >= samplesPerSend) {
    ws.send(resampleBuffer.buffer.slice(0, samplesPerSend * 2));
    resampleBuffer = resampleBuffer.slice(samplesPerSend);
  }
}

/**
 * Simple linear interpolation resampler.
 * Good enough for speech; avoids large OfflineAudioContext overhead.
 */
function resampleLinear(int16, srcRate, dstRate) {
  const ratio     = srcRate / dstRate;
  const outLength = Math.floor(int16.length / ratio);
  const out       = new Int16Array(outLength);
  for (let i = 0; i < outLength; i++) {
    const pos   = i * ratio;
    const lo    = Math.floor(pos);
    const hi    = Math.min(lo + 1, int16.length - 1);
    const frac  = pos - lo;
    out[i] = Math.round(int16[lo] * (1 - frac) + int16[hi] * frac);
  }
  return out;
}

// ── WebSocket message handling ─────────────────────────────────────────────

function handleServerMessage(event) {
  if (typeof event.data !== 'string') return;

  let msg;
  try { msg = JSON.parse(event.data); }
  catch { return; }

  switch (msg.type) {

    case 'session.created':
      console.log('[WS] Session created:', msg.session_id);
      break;

    case 'speech.started':
      setVAD(true);
      setStage('🎙 Speaking…');
      break;

    case 'speech.ended':
      setVAD(false);
      setStage('⚙️ Transcribing…');
      break;

    case 'transcript.final':
      appendUserTurn(msg.text);
      setStage('🤖 Generating…');
      turnMetrics.stt = msg.stt_ms;
      if (msg.stt_ms) metricStt.textContent = Math.round(msg.stt_ms);
      break;

    case 'llm.token':
      appendAssistantToken(msg.token);
      tokenCount++;
      tokenCounter.textContent = `${tokenCount} tokens`;
      break;

    case 'llm.complete':
      finaliseAssistantTurn(msg.text);
      break;

    case 'tts.started':
      setStage('🔊 Synthesising…');
      break;

    case 'audio.chunk':
      queueAudioChunk(msg.data);
      break;

    case 'audio.complete':
      setStage('🎙 Listening…');
      break;

    case 'metrics':
      renderMetrics(msg);
      break;

    case 'error':
      console.error('[Pipeline error]', msg.code, msg.message);
      setStage(`❌ ${msg.message}`);
      break;
  }
}

// ── Conversation UI ────────────────────────────────────────────────────────

function appendUserTurn(text) {
  convEmpty.style.display = 'none';
  tokenCount = 0;
  tokenCounter.textContent = '';
  currentAsstTurn = null;

  const turn = document.createElement('div');
  turn.className = 'turn';
  turn.innerHTML = `
    <div class="turn-label user">You</div>
    <div class="turn-bubble user">${escHtml(text)}</div>
  `;
  conversation.appendChild(turn);
  currentUserTurn = turn;
  scrollConversation();
}

function appendAssistantToken(token) {
  if (!currentAsstTurn) {
    const turn = document.createElement('div');
    turn.className = 'turn';
    turn.innerHTML = `
      <div class="turn-label assistant">Assistant</div>
      <div class="turn-bubble assistant streaming" id="asst-bubble"></div>
    `;
    conversation.appendChild(turn);
    currentAsstTurn = turn;
  }
  const bubble = currentAsstTurn.querySelector('#asst-bubble');
  if (bubble) {
    bubble.textContent += token;
    scrollConversation();
  }
}

function finaliseAssistantTurn(fullText) {
  if (!currentAsstTurn) return;
  const bubble = currentAsstTurn.querySelector('#asst-bubble');
  if (bubble) {
    bubble.className = 'turn-bubble assistant';
    bubble.id = '';
    bubble.textContent = fullText;
  }
}

function scrollConversation() {
  conversation.scrollTop = conversation.scrollHeight;
}

// ── Audio playback queue ───────────────────────────────────────────────────

/**
 * Decode base64 MP3 chunk and queue it for playback.
 * Uses Web Audio API for sample-accurate scheduling.
 */
async function queueAudioChunk(base64Data) {
  try {
    const binary    = atob(base64Data);
    const bytes     = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);

    // Use a temporary AudioContext for decoding if needed
    const ctx = audioCtx || new AudioContext();
    const decoded = await ctx.decodeAudioData(bytes.buffer);
    audioQueue.push(decoded);

    if (!isPlaying) playNextChunk(ctx);

  } catch (err) {
    // Accumulate partial MP3 chunks — browser may not decode until enough data
    // In a production system we'd use a streaming MP3 decoder here
    console.debug('Audio decode pending:', err.message);
  }
}

function playNextChunk(ctx) {
  if (audioQueue.length === 0) { isPlaying = false; return; }
  isPlaying = true;

  const buffer = audioQueue.shift();
  const source = ctx.createBufferSource();
  source.buffer = buffer;
  source.connect(ctx.destination);
  source.onended = () => playNextChunk(ctx);
  source.start(ctx.currentTime);
}

// ── Metrics rendering ──────────────────────────────────────────────────────

function renderMetrics(data) {
  if (data.stt_ms)       { metricStt.textContent  = Math.round(data.stt_ms);       turnMetrics.stt  = data.stt_ms; }
  if (data.llm_ttft_ms)  { metricTtft.textContent = Math.round(data.llm_ttft_ms);  turnMetrics.ttft = data.llm_ttft_ms; }
  if (data.tts_ttfb_ms)  { metricTtfb.textContent = Math.round(data.tts_ttfb_ms);  turnMetrics.ttfb = data.tts_ttfb_ms; }
  if (data.e2e_ms)       { metricE2e.textContent  = Math.round(data.e2e_ms);        turnMetrics.e2e  = data.e2e_ms; }
  if (data.total_tokens) tokenCount = data.total_tokens;

  // Breakdown bar
  const total = (turnMetrics.stt || 0) + (turnMetrics.ttft || 0) + (turnMetrics.ttfb || 0);
  if (total > 0) {
    latencyBarCont.style.display = 'block';
    barStt.style.width  = `${(turnMetrics.stt  / total) * 100}%`;
    barTtft.style.width = `${(turnMetrics.ttft / total) * 100}%`;
    barTtfb.style.width = `${(turnMetrics.ttfb / total) * 100}%`;
  }
}

function clearMetrics() {
  [metricStt, metricTtft, metricTtfb, metricE2e].forEach(el => el.textContent = '—');
  latencyBarCont.style.display = 'none';
  turnMetrics = {};
}

// ── UI helpers ─────────────────────────────────────────────────────────────

function setStatus(state, text) {
  statusDot.className  = `status-dot ${state}`;
  statusText.textContent = text;
}

function setVAD(speaking) {
  if (speaking) {
    vadRing.classList.add('speaking');
    vadLabel.textContent = 'SPEAKING';
    visualizer.setSpeaking(true);
  } else {
    vadRing.classList.remove('speaking');
    vadLabel.textContent = isRecording ? 'LISTENING' : 'IDLE';
    visualizer.setSpeaking(false);
  }
}

function setStage(text) {
  stageIndicator.textContent = text;
}

function escHtml(str) {
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}
