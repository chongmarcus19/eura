/**
 * Generate the deterministic Warm Bloom cue used by the Precision Lock arrival.
 *
 * One continuous A-major bloom replaces the old sequence of four pronounced
 * notes. The A5 reveal starts at exactly 2.05s: the same authored lock timestamp
 * as EuraArrival.tsx. Playback start is the animation's zero point, so the final
 * note and the reveal remain aligned on-device.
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
const channels = [new Float64Array(sampleCount), new Float64Array(sampleCount)];

function envelope(local, duration, attack, release) {
  if (local < 0 || local > duration) return 0;
  const attackGain = Math.min(1, local / attack);
  const releaseGain = Math.min(1, (duration - local) / release);
  return Math.max(0, Math.min(attackGain, releaseGain));
}

function panGains(pan) {
  return [Math.sqrt((1 - pan) / 2), Math.sqrt((1 + pan) / 2)];
}

function addTone({
  frequency,
  start,
  duration,
  gain,
  attack = 0.03,
  release = 0.35,
  pan = 0,
  harmonics = [1],
}) {
  const first = Math.max(0, Math.floor(start * sampleRate));
  const last = Math.min(sampleCount, Math.ceil((start + duration) * sampleRate));
  const [leftGain, rightGain] = panGains(pan);
  for (let index = first; index < last; index += 1) {
    const local = index / sampleRate - start;
    let value = 0;
    for (let harmonic = 0; harmonic < harmonics.length; harmonic += 1) {
      value += Math.sin(2 * Math.PI * frequency * (harmonic + 1) * local) * harmonics[harmonic];
    }
    value *= gain * envelope(local, duration, attack, release);
    channels[0][index] += value * leftGain;
    channels[1][index] += value * rightGain;
  }
}

function addSweep({ from, to, start, duration, gain, attack, release, pan = 0 }) {
  const first = Math.max(0, Math.floor(start * sampleRate));
  const last = Math.min(sampleCount, Math.ceil((start + duration) * sampleRate));
  const [leftGain, rightGain] = panGains(pan);
  let phase = 0;
  for (let index = first; index < last; index += 1) {
    const local = index / sampleRate - start;
    const progress = local / duration;
    const frequency = from * Math.pow(to / from, progress);
    phase += (2 * Math.PI * frequency) / sampleRate;
    const value = Math.sin(phase) * gain * envelope(local, duration, attack, release);
    channels[0][index] += value * leftGain;
    channels[1][index] += value * rightGain;
  }
}

// A grounded lift, then the major third and fifth gently emerge.
addSweep({
  from: 55,
  to: 110,
  start: 0.15,
  duration: 2.5,
  gain: 0.2,
  attack: 0.5,
  release: 0.65,
});
addTone({
  frequency: 220,
  start: 0.45,
  duration: 2.5,
  gain: 0.18,
  attack: 0.9,
  release: 0.65,
  harmonics: [1, 0.22],
});
addTone({
  frequency: 277.18,
  start: 0.8,
  duration: 2.15,
  gain: 0.11,
  attack: 0.8,
  release: 0.65,
  pan: -0.2,
});
addTone({
  frequency: 329.63,
  start: 1.1,
  duration: 1.9,
  gain: 0.11,
  attack: 0.65,
  release: 0.7,
  pan: 0.2,
});

// The reveal note. Keep this timestamp paired with AUDIO_HIT.lock in EuraArrival.
addTone({
  frequency: 880,
  start: 2.05,
  duration: 1.1,
  gain: 0.18,
  attack: 0.01,
  release: 0.9,
  harmonics: [1, 0.25],
});

// A short, cross-channel room tail makes the bloom spacious without adding
// another musical event.
const dry = channels.map((channel) => channel.slice());
for (const [delay, gain] of [
  [0.105, 0.24],
  [0.19, 0.16],
  [0.31, 0.1],
]) {
  const offset = Math.floor(delay * sampleRate);
  for (let index = offset; index < sampleCount; index += 1) {
    channels[0][index] += dry[1][index - offset] * gain;
    channels[1][index] += dry[0][index - offset] * gain;
  }
}

let peak = 0;
for (let index = 0; index < sampleCount; index += 1) {
  peak = Math.max(peak, Math.abs(channels[0][index]), Math.abs(channels[1][index]));
}
const normalization = peak > 0 ? 0.7 / peak : 1;

const dataBytes = sampleCount * 4;
const wav = Buffer.alloc(44 + dataBytes);
wav.write("RIFF", 0);
wav.writeUInt32LE(36 + dataBytes, 4);
wav.write("WAVE", 8);
wav.write("fmt ", 12);
wav.writeUInt32LE(16, 16);
wav.writeUInt16LE(1, 20);
wav.writeUInt16LE(2, 22);
wav.writeUInt32LE(sampleRate, 24);
wav.writeUInt32LE(sampleRate * 4, 28);
wav.writeUInt16LE(4, 32);
wav.writeUInt16LE(16, 34);
wav.write("data", 36);
wav.writeUInt32LE(dataBytes, 40);
for (let index = 0; index < sampleCount; index += 1) {
  const left = Math.max(-1, Math.min(1, channels[0][index] * normalization));
  const right = Math.max(-1, Math.min(1, channels[1][index] * normalization));
  wav.writeInt16LE(Math.round(left * 32767), 44 + index * 4);
  wav.writeInt16LE(Math.round(right * 32767), 46 + index * 4);
}

fs.writeFileSync(outputPath, wav);
