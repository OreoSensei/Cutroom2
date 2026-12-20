"""Map source edits onto the audio clock. Never guess word boundaries from text length."""
import math
import re

import captions as cc


def _draft(meta, sid, plan, a, b, warnings):
    group = []
    previous = 0
    music = plan['style'] == 'music'
    limit = {'music': 6, 'gaming': 3}.get(plan['style'], 4)
    pause = .30 if music else .46
    max_chars = 32 if music else 26
    def finish():
        return dict(start=group[0]['start'], end=group[-1]['end'],
                    text=' '.join(w['text'] for w in group), words=group)
    for i, raw in enumerate(meta['words']):
        key = sid+'-'+str(i)
        text = plan.get('corrections', {}).get(key, raw['text']).strip()
        if not text:
            continue
        times = plan.get('timings', {}).get(key, raw)
        start, end = cc.interval(times)
        if start < previous-cc.EPS:
            raise ValueError(f'Words overlap near {start:.3f}s in the source transcript.')
        previous = end
        if end <= a or start >= b:
            continue
        if start < a-.025 or end > b+.025:
            warnings.append(f'Cut touches “{text}” near {start:.2f}s in the source.')
        flags = raw.get('flags', [])
        if (raw['p'] < .55 or flags) and key not in plan.get('corrections', {}):
            detail = ', '.join(f.replace('_',' ') for f in flags) or 'low confidence'
            warnings.append(f'Check “{text}” at {start:.2f}s · {detail}')
        visible=min(end,b)-max(start,a)
        if visible < .015 or (visible < .08 and visible < (end-start)*.33):
            warnings.append(f'Check the very short token near {start:.3f}s.')
            continue
        # ASR often inserts a comma after every isolated word. Don't turn
        # a short list into a series of near-subliminal one-word flashes.
        # A lyric's next clause can start without an audible gap. Prefer
        # natural breath and phrase boundaries over fixed groups of words.
        clause = (music and len(group) >= 3 and
                  text.casefold() in {'and','but','for','that','when','while','because','until','if'} and
                  group[-1]['text'].casefold() not in {'a','an','the','my','your','our','to','of','in','on'})
        if group and (clause or len(group) >= limit or start-group[-1]['end'] > pause or
                      end-group[0]['start'] > 3.1 or
                      len(text)+sum(len(w['text'])+1 for w in group) > max_chars):
            yield finish()
            group = []
        group.append(dict(start=max(a,start), end=min(b,end), text=cc.clean_text(text)))
        if text.endswith(('.', '?', '!')) or (text.endswith(',') and len(group)>1):
            yield finish()
            group = []
    if group:
        yield finish()


def _place(cue, offset, left, right, authored=False):
    """Clip to this passage. An authored partial phrase must have real word marks."""
    def stamp(t):
        return round(max(left, min(right, t+offset)), 6)
    a, b = stamp(cue['start']), stamp(cue['end'])
    if b <= a:
        return None
    q = dict(cue, start=a, end=b)
    if cue.get('words'):
        words = []
        for word in cue['words']:
            x, y = stamp(word['start']), stamp(word['end'])
            if x >= y:
                continue
            if authored and (abs(x-word['start']-offset) > .025 or abs(y-word['end']-offset) > .025):
                raise ValueError(f'Cut crosses “{word["text"]}” at {word["start"]:.3f}s. Adjust the cut or the time.')
            words.append(dict(word, start=x, end=y))
        if not words:
            return None
        if cue.get('reveal_final') and stamp(cue['words'][-1]['start']) >= b:
            q.pop('reveal_final', None)
        q.update(words=words, text=' '.join(w['text'] for w in words))
    elif authored and (abs(a-cue['start']-offset) > .025 or abs(b-cue['end']-offset) > .025):
        raise ValueError(f'Cut crosses a phrase at {cue["start"]:.3f}s. Add word marks or move the cut.')
    return q


def _caption_ranges(seq):
    """A visual reframe under uninterrupted sound must not split or repeat a word."""
    current = None
    for seg in seq:
        if (current and seg.get('join_audio') == 'continuous'
                and current['source_id'] == seg['source_id']
                and abs(current['end']-seg['start']) < 1e-7):
            current.update(end=seg['end'], output_end=seg['output_end'],
                           audio_end=seg.get('audio_end',seg['output_end']))
        else:
            if current is not None:
                yield current
            current = dict(seg)
    if current is not None:
        yield current


def assemble(plan, seq, signals, rate=30):
    if plan['style'] == 'off':
        return [], []
    marks = plan.get('word_timing') or []
    if not isinstance(marks, list):
        raise ValueError('Expected one output timing group per caption.')
    shift = float(plan.get('caption_shift_ms',0) or 0)/1000
    if not math.isfinite(shift) or abs(shift) > 1.5:
        raise ValueError('Use a subtitle adjustment within ±1500 ms.')
    imported, result, warnings = {}, [], []
    count = 0
    for seg in _caption_ranges(seq):
        sid, a, b = seg['source_id'], seg['start'], seg['end']
        t = seg.get('audio_start', seg['output_start'])
        end = min(seg.get('audio_end', seg['output_end']), seq[-1]['output_end'])
        track = plan.get('tracks', {}).get(sid)
        if track:
            if sid not in imported:
                imported[sid] = cc.parse_timed_text(track)
            cues = imported[sid]
        else:
            cues = _draft(signals(sid), sid, plan, a, b, warnings)
        for cue in cues:
            if cue['end'] <= a or cue['start'] >= b:
                continue
            q = _place(cue, t-a, t, end, authored=bool(track))
            if q is None:
                continue
            if marks:
                if count >= len(marks) or q.get('words') or not marks[count]:
                    raise ValueError('Conflicting or stale word timings. Convert to a single timed source track.')
                try:
                    q = cc.checked_cues([dict(q, words=marks[count])])[0]
                except (KeyError, ValueError, TypeError) as exc:
                    raise ValueError(f'Check saved word timings against cue {count+1} after editing.') from exc
            count += 1
            if shift:
                original = q
                q = _place(q, shift, t, end)
                if not q or q['text'] != original['text']:
                    raise ValueError('That shift would drop a word at a cut. Reduce it or edit individual times.')
                if abs(q['start']-original['start']-shift)>.001 or abs(q['end']-original['end']-shift)>.001:
                    warnings.append(f'Caption shift clipped to the passage near {q["start"]:.2f}s.')
            first = lambda sec: math.ceil(round(sec*100)*rate/100 - 1e-7)
            if first(q['start']) >= first(q['end']):
                raise ValueError(f'No display frame for a subtitle at {q["start"]:.3f}s. Review timing.')
            if any(first(w['start']) >= first(w['end']) for w in q.get('words', [])):
                warnings.append(f'Word shorter than a display frame near {q["start"]:.2f}s. Review timing.')
            if len(q['text'])/(q['end']-q['start']) > 25:
                warnings.append(f'Check reading speed at {q["start"]:.2f}s.')
            result.append(q)
    if marks and count != len(marks):
        raise ValueError('Saved word groups no longer match this timeline. Update or convert the times.')
    if not result:
        raise ValueError('No caption cues here. Supply a timed track or choose No captions for silent footage.')
    if any(not q.get('words') for q in result) and cc.settings(plan)['motion']!='static':
        warnings.insert(0,'Phrase-only cues stay static. Add measured word times to animate them.')
    seen = set()
    for q in result:
        key = ' '.join(re.findall(r'\w+', q['text'].casefold()))
        if key in seen and len(key.split()) >= 3:
            warnings.insert(0, f'Repeated line near {q["start"]:.2f}s. Confirm it is intentional in the source.')
        seen.add(key)
    return cc.checked_cues(result), warnings
