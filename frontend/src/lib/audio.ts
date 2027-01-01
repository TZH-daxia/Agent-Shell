/**
 * Convert a recorded audio Blob (webm/opus, ogg/opus, mp4/aac …) into a
 * 16 kHz mono 16-bit PCM WAV file, which is the format DeepSeek ASR accepts
 * (POST /v1/tools/asr: 16-bit PCM WAV or Ogg Opus, ≤ 8 MiB, ≤ 120 s).
 */
const DECODE_TIMEOUT_MS = 8000
const MAX_SECONDS = 120

export async function blobToWav16k(blob: Blob): Promise<Blob> {
  if (!blob.size) throw new Error('录音内容为空，请重试')
  const arrayBuf = await blob.arrayBuffer()
  const AudioCtx: typeof AudioContext =
    window.AudioContext || (window as any).webkitAudioContext
  if (!AudioCtx) throw new Error('当前浏览器不支持音频解码')

  const ctx = new AudioCtx()
  let audioBuf: AudioBuffer
  try {
    audioBuf = await Promise.race([
      ctx.decodeAudioData(arrayBuf.slice(0)),
      new Promise<never>((_, reject) =>
        setTimeout(() => reject(new Error('音频解码超时，请重试')), DECODE_TIMEOUT_MS),
      ),
    ])
  } catch (err: any) {
    await ctx.close().catch(() => {})
    const msg = err?.message || ''
    throw new Error(msg.includes('超时') ? msg : '音频解码失败，请重试')
  }
  await ctx.close().catch(() => {})

  const duration = audioBuf.duration
  if (!Number.isFinite(duration) || duration <= 0) {
    throw new Error('录音时长异常，请重试')
  }
  const targetRate = 16000
  const channels = Math.min(audioBuf.numberOfChannels, 2)
  const chans: Float32Array[] = []
  for (let c = 0; c < channels; c++) chans.push(audioBuf.getChannelData(c))

  const length = Math.min(
    Math.max(1, Math.ceil(duration * targetRate)),
    MAX_SECONDS * targetRate,
  )
  const mono = new Float32Array(length)
  const ratio = audioBuf.sampleRate / targetRate

  for (let i = 0; i < length; i++) {
    const pos = i * ratio
    const i0 = Math.min(Math.floor(pos), audioBuf.length - 1)
    const i1 = Math.min(i0 + 1, audioBuf.length - 1)
    const frac = pos - i0
    let sample = 0
    for (const ch of chans) sample += ch[i0] * (1 - frac) + ch[i1] * frac
    mono[i] = sample / channels
  }
  return encodeWav(mono, targetRate)
}

function encodeWav(samples: Float32Array, sampleRate: number): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2)
  const view = new DataView(buffer)
  const writeStr = (offset: number, str: string) => {
    for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i))
  }
  writeStr(0, 'RIFF')
  view.setUint32(4, 36 + samples.length * 2, true)
  writeStr(8, 'WAVE')
  writeStr(12, 'fmt ')
  view.setUint32(16, 16, true) // PCM chunk size
  view.setUint16(20, 1, true) // format = PCM
  view.setUint16(22, 1, true) // channels = mono
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * 2, true) // byte rate
  view.setUint16(32, 2, true) // block align
  view.setUint16(34, 16, true) // bits per sample
  writeStr(36, 'data')
  view.setUint32(40, samples.length * 2, true)

  let offset = 44
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true)
    offset += 2
  }
  return new Blob([buffer], { type: 'audio/wav' })
}
