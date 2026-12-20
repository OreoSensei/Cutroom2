"""Local draft timing and uncertainty checks for Cutroom's English worker.

Keep original model evidence when adjusting timing. A second decode can suggest
a word for review but is never treated as a verified transcript.
"""
import math
import re
import numpy as np

RATE = 16000
STEP = RATE // 100   # 10 ms analysis hop
VERSION = 2


def audio_blocks(stream, seconds=240):
    """Keep source time in samples. Prefer a quiet break near the memory limit.

    Boundaries are multiples of 250 ms to keep the existing energy grid aligned.
    Read one frame ahead of a full block so an exact-length file stays intact.
    """
    offset = 0
    block = seconds * RATE
    quarter = RATE // 4
    extra = b''
    while True:
        raw = extra + stream.read((block + 1) * 4 - len(extra))
        if not raw:
            return
        data = np.frombuffer(raw, dtype='<f4')
        if len(data) <= block:
            yield offset / RATE, data
            return
        split = block
        # Avoid splitting at an isolated zero crossing inside a syllable.
        for pos in range(block - quarter, max(0, block - 6 * RATE), -quarter):
            neighborhood = data[pos - RATE // 10:pos + RATE // 10]
            if np.mean(neighborhood ** 2) < 1e-5:
                split = pos
                break
        yield offset / RATE, data[:split]
        offset += split
        extra = raw[split * 4:]


def mark(word, flag):
    flags = word.setdefault('flags', [])
    if flag not in flags:
        flags.append(flag)


def draft(model, audio, warnings):
    """Keep the model's confidence separate from editorial review flags."""
    parts, _ = model.transcribe(audio, language='en', word_timestamps=True,
                                beam_size=5, condition_on_previous_text=False,
                                temperature=0.0)
    words = []
    limit = len(audio) / RATE
    for seg in parts:
        for item in seg.words or ():
            start, stop, prob = float(item.start), float(item.end), float(item.probability)
            if not all(math.isfinite(x) for x in (start, stop, prob)):
                warnings.append('Invalid ASR token dropped.')
                continue
            start = round(max(words[-1]['end'] if words else 0, start), 3)
            stop = round(min(limit, stop), 3)
            text = ' '.join(item.word.split()).replace('{','(').replace('}',')').replace('\\','/')
            if stop <= start or not text:
                warnings.append(f'Check token at {start:.2f}s')
                continue
            # Do not caption model output that falls wholly in digital silence.
            region = audio[round(start * RATE):round(stop * RATE)]
            if not len(region) or np.max(np.abs(region)) < .0001:
                warnings.append(f'No audible samples at {start:.2f}s. Omitted ASR token.')
                continue
            word = dict(text=text, start=start, end=stop, p=round(prob, 3))
            if prob < .55:
                mark(word, 'low_confidence')
            if stop-start < .055 or stop-start > 1.5:
                mark(word, 'timing_review')
            if seg.avg_logprob < -1 or (seg.no_speech_prob >= .6 and seg.avg_logprob < -.55):
                mark(word, 'weak_segment')
            if seg.compression_ratio > 2.4:
                mark(word, 'repetition_review')
            words.append(word)
    return words


def _levels(audio):
    """40 ms energy and high frequency energy on one shared source clock."""
    frames = np.lib.stride_tricks.sliding_window_view(audio, 4 * STEP)[::STEP]
    def db(x):
        return 10 * np.log10(np.mean(x * x, axis=1) + 1e-10)
    return np.stack((db(frames), db(np.diff(frames, axis=1))), axis=1)


def acoustic_start(samples, performance):
    """Look for an attack after leading quiet or a stretched lyric boundary.

    Check both bands and require energy to persist for 100 ms. A single drum
    transient or word length in isolation is insufficient evidence. These are
    conservative editing heuristics, not a phoneme recognizer.
    """
    if len(samples) < RATE * .30:
        return
    levels = _levels(samples)
    # For clean dialogue, discard leading near-silence but keep consonant lead.
    active = np.flatnonzero(levels[:, 0] > -56)
    if not len(active):
        return
    first = int(active[0])
    if first >= 12 and np.median(levels[first:first+10, 0]) > -48:
        return (first - 3) / 100
    if not performance or len(samples) < .63 * RATE:
        return
    # Default whisper words can inherit the tail of the previous sung note.
    # Search only inside the stretched word and reserve its final 120 ms.
    best = (0, 0)
    for i in range(18, len(levels) - 10):
        prior = levels[i-7:i-1].mean(0)
        rise = levels[i+1:i+7].mean(0) - prior
        strength = .45 * rise[0] + .55 * rise[1]
        if min(rise) <= 4 or strength < 6:
            continue
        sustained = levels[i+1:i+11].mean(0) - prior
        if min(sustained) > 2 and (strength >= 7 or min(sustained) > 5):
            best = max(best, (float(strength), i))
    if best[0]:
        return (best[1] - 2) / 100


def sustained_vowel(audio, end, span):
    """Look for a resonant note through a consonant's high-frequency decay.

    Require a near-match at the boundary before following a gradual spectral
    change. Silence, an attack, or a different chord terminates the hold.
    """
    window = np.hanning(8 * STEP)
    def spectrum(t):
        center = round(t * RATE)
        x = audio[center-4*STEP:center+4*STEP]
        # 100–1400 Hz, 12.5 Hz per bin, for the low harmonics of a held note.
        return np.abs(np.fft.rfft(x * window))[8:112]
    origin = spectrum(end - .05)
    norm = np.linalg.norm(origin)
    if norm < .01:
        return 0
    held = 0
    for t in np.arange(.02, min(span, .45) - .04, .04):
        current = spectrum(end + t)
        size = np.linalg.norm(current)
        if not .5 * norm < size < 2 * norm:
            break
        similarity = (origin @ current) / (norm * size)
        if similarity < (.85 if t < .09 else .70):
            break
        held = round(float(t + .04), 2)
    return held


def extend_note(word, audio, next_word):
    """Allow a sustained sound to decay across a gap left by the aligner.

    Never fill a silent pause. Stop at a new attack, a level change in either
    band, or before the next word. The mixed track may include instrumentation,
    so these changed ends are always marked for review.
    """
    end = word['end']
    if next_word['start'] - end < .16 or end - word['start'] < .30:
        return
    # Bound the adjustment, particularly for short syllables.
    span = min(.60, (end-word['start']) * .60, next_word['start'] - end - .03)
    start = round((end - .16) * RATE)
    frames = _levels(audio[start:round((end + span) * RATE)])
    reference = np.median(frames[:13], axis=0)
    if reference[0] < -46:
        return
    shift = 0
    for i in range(14, len(frames)-4, 4):
        current = np.median(frames[i:i+5], axis=0)
        if min(current-reference) < -5 or max(current-reference) > 5:
            break
        shift += .04
    if shift < .12 and 'model_start' in next_word:
        shift = sustained_vowel(audio, end, next_word['start'] - end - .03)
    if shift >= .12:
        word['model_end'] = end
        word['end'] = round(end + shift, 3)
        mark(word, 'timing_review')


def refine(words, audio, performance):
    for word in words:
        a, b = word['start'], word['end']
        # Avoid chasing later syllables in longer words.
        short = len(_key(word)) <= 6 and b-a <= 1.6
        shift = acoustic_start(audio[round(a*RATE):round(b*RATE)],
                               performance and short)
        if shift is not None and b-a-shift >= .12:
            word['model_start'] = a
            word['start'] = round(a + shift, 3)
            mark(word, 'timing_review')
    if performance:
        for word, following in zip(words, words[1:]):
            if ('model_start' in following or word['end']-word['start'] >= .8):
                extend_note(word, audio, following)


def _key(word):
    return re.sub(r"[\W_]", "", word['text'].casefold())


def _compare(main, other, offset):
    """Only suggest one-to-one substitutions bounded by two matching words."""
    for alt in other:
        alt['start'] += offset
        alt['end'] += offset
    for i in range(1, len(main)-1):
        word = main[i]
        if word['p'] >= .55:
            continue
        candidates = [other[j] for j in range(1, len(other)-1)
                      if abs(other[j]['end'] - word['end']) < .32
                      and _key(main[i-1]) == _key(other[j-1])
                      and _key(main[i+1]) == _key(other[j+1])
                      and _key(other[j]) and _key(other[j]) != _key(word)]
        if len(candidates) == 1 and candidates[0]['p'] >= .65:
            mark(word, 'context_disagreement')
            word['alternative'] = candidates[0]['text']


def recheck(model, audio, words):
    """Limit CPU overhead to a few short second looks around the weakest words."""
    length = len(audio)/RATE
    if length < 6:
        return
    checked = []
    budget = min(6, math.ceil(length / 40))
    for word in sorted(words, key=lambda w:w['p']):
        if len(checked) >= budget or word['p'] >= .35:
            break
        center = (word['start'] + word['end']) / 2
        if any(abs(center-mid) < 8 for mid in checked):
            continue
        a = max(0, round(center) - 7)
        b = min(length, round(center) + 7)
        if a == 0 and b == length:
            break
        checked.append(center)
        other = draft(model, audio[round(a*RATE):round(b*RATE)], [])
        local = [w for w in words if w['end'] > a and w['start'] < b]
        _compare(local, other, a)


def decode(model, audio, at, profile, warnings):
    local_warnings = []
    words = draft(model, audio, local_warnings)
    recheck(model, audio, words)
    refine(words, audio, profile == 'Performance')
    for word in words:
        for name in ('start','end','model_start','model_end'):
            if name in word:
                word[name] = round(word[name] + at, 3)
    for w in local_warnings:
        warnings.append(f'Block {at:.2f}s + {w}' if at else w)
    return words


def summarize(words, mode, profile, warnings):
    if mode != 'english':
        return {'version': VERSION, 'mode': mode}
    n = sum(bool(w.get('flags')) for w in words)
    if n:
        warnings.append(f'Review {n} flagged draft words against the original audio.')
    if profile == 'Performance' and words:
        warnings.append('Lyrics are draft only. Check every line against the performance.')
    return dict(version=VERSION, mode=mode, profile=profile, verified=False,
                flagged=n, adjusted=sum('model_start' in w or 'model_end' in w for w in words),
                alternatives=sum('alternative' in w for w in words))
