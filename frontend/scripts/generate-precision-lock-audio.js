/**
 * Generate the deterministic Precision Lock arrival cue as PCM WAV.
 *
 * The cue intentionally keeps the approved mock's simple A-major identity:
 * A4 → C#5 → E5, followed by an E2/E4 lock impact. No external samples are
 * used, so the resulting asset is original and carries no third-party license.
 *
 * Usage:
 *   node scripts/generate-precision-lock-audio.js /tmp/precision_lock.wav
 *   ffmpeg -y -i /tmp/precision_lock.wav -codec:a libmp3lame -q:a 2 \
 *     assets/audio/eura/onboarding/precision_lock.mp3
 */

const fs = require("fs");

const outputPath = process.argv[2];
if (!outputPath) throw new Error("Pass an output WAV path");

const sampleRate = 44_100;
const durationSeconds = 3.3;
const sampleCount = Math.ceil(sampleRate * durationSeconds);
const samples = new Float64Array(sampleCount);

function envelope(time, start, duration, attack = 0.025, release = 0.12) {
  const local = time - start;
  if (local < 0 || local > duration) return 0;
  const attackGain = Math.min(1, local / attack);
  const releaseGain = Math.min(1, (duration - local) / release);
  return Math.max(0, Math.min(attackGain, releaseGain));
}

function addSine({ frequency, start, duration, gain, endFrequency = frequency }) {
  let phase = 0;
  const first = Math.max(0, Math.floor(start * sampleRate));
  const last = Math.min(sampleCount, Math.ceil((start + duration) * sampleRate));
  for (let index = first; index < last; index += 1) {
    const time = index / sampleRate;
    const progress = (time - start) / duration;
    const instantaneousFrequency = frequency * Math.pow(endFrequency / frequency, progress);
    phase += (2 * Math.PI * instantaneousFrequency) / sampleRate;
    samples[index] += Math.sin(phase) * gain * envelope(time, start, duration);
  }
}

function addTriangle({ frequency, start, duration, gain }) {
  const first = Math.max(0, Math.floor(start * sampleRate));
  const last = Math.min(sampleCount, Math.ceil((start + duration) * sampleRate));
  for (let index = first; index < last; index += 1) {
    const time = index / sampleRate;
    const phase = 2 * Math.PI * frequency * (time - start);
    const triangle = (2 / Math.PI) * Math.asin(Math.sin(phase));
    samples[index] += triangle * gain * envelope(time, start, duration, 0.02, 0.22);
  }
}

// The three orbital alignment notes from the approved Precision Lock mock.
addSine({ frequency: 440, start: 0.35, duration: 0.18, gain: 0.3 });
addSine({ frequency: 554.37, start: 0.8, duration: 0.18, gain: 0.34 });
addSine({ frequency: 659.25, start: 1.25, duration: 0.2, gain: 0.38 });

// The final lock: grounded E2 plus an E4 glint.
addSine({ frequency: 82.41, start: 2.05, duration: 0.82, gain: 0.62, endFrequency: 52 });
addTriangle({ frequency: 329.63, start: 2.08, duration: 1.15, gain: 0.2 });

let peak = 0;
for (const value of samples) peak = Math.max(peak, Math.abs(value));
const normalization = peak > 0 ? 0.72 / peak : 1;

const dataBytes = sampleCount * 2;
const wav = Buffer.alloc(44 + dataBytes);
wav.write("RIFF", 0);
wav.writeUInt32LE(36 + dataBytes, 4);
wav.write("WAVE", 8);
wav.write("fmt ", 12);
wav.writeUInt32LE(16, 16);
wav.writeUInt16LE(1, 20);
wav.writeUInt16LE(1, 22);
wav.writeUInt32LE(sampleRate, 24);
wav.writeUInt32LE(sampleRate * 2, 28);
wav.writeUInt16LE(2, 32);
wav.writeUInt16LE(16, 34);
wav.write("data", 36);
wav.writeUInt32LE(dataBytes, 40);
for (let index = 0; index < sampleCount; index += 1) {
  const value = Math.max(-1, Math.min(1, samples[index] * normalization));
  wav.writeInt16LE(Math.round(value * 32767), 44 + index * 2);
}

fs.writeFileSync(outputPath, wav);
