"""Conservative drug spelling review for Egyptian Arabic lecture transcripts.

Names are sourced from the EDA endocrine formulary (2024). Arabic aliases are
transliteration aids, not clinical terms or product-equivalence rules.
"""
from difflib import SequenceMatcher
import re

EDA = ('https://www.edaegypt.gov.eg/media/qz2p4h00/'
       'guide-lineegyptian-drug-formulary_endocrine-system-medi.pdf')
ALIASES = {
    'Metformin': ['ميتفورمين', 'متفورمين', 'ميتفورمن'],
    'Gliclazide': ['جليكلازيد', 'غليكلازيد', 'جلي كلازيد'],
    'Sitagliptin': ['سيتاجليبتين', 'سيتاغليبتين', 'سيتا جليبتين'],
    'Vildagliptin': ['فيلداجليبتين', 'فيلداغليبتين'],
    'Linagliptin': ['ليناجليبتين', 'ليناغليبتين'],
    'Saxagliptin': ['ساكساجليبتين', 'ساكساغليبتين'],
    'Glimepiride': ['جليميبيريد', 'غليميبيريد'],
    'Glibenclamide': ['جليبينكلاميد', 'غليبينكلاميد'],
    'Empagliflozin': ['إمباجليفلوزين', 'إمباغليفلوزين'],
    'Dapagliflozin': ['داباجليفلوزين', 'داباغليفلوزين'],
    'Canagliflozin': ['كاناجليفلوزين', 'كاناغليفلوزين'],
    'Pioglitazone': ['بيوجليتازون', 'بيوغليتازون'],
}
WORD = r'[A-Za-z\u0621-\u063a\u0641-\u064a]+'
TOKENS = re.compile(WORD)
TABLE = str.maketrans('أإآىيگڤپ', 'اااييكفب')
FLAG = '[الاسم محتاج مراجعة]'
HEADER = 'أسماء الأدوية اتقارنت بقايمة مرجعية محدودة. راجع الأسماء مع التسجيل؛ ده مش مرجع للجرعات.'


def norm(s):
    return ''.join(TOKENS.findall(s.casefold().translate(TABLE)))


def index():
    out = {}
    for name, aliases in ALIASES.items():
        for alias in [name, *aliases]:
            out.setdefault(norm(alias), set()).add(name)
    return out


def druglike(s):
    return s.endswith(('فورمين', 'فورمن', 'كلازيد', 'جليبتين', 'غليبتين', 'فلوزين', 'بيريد', 'كلاميد', 'ليتازون',
                       'formin', 'clazide', 'gliptin', 'flozin', 'piride', 'clamide', 'litazone'))


def original_and_prefix(text):
    if re.fullmatch(r'[A-Za-z]+', text.strip()):
        return text, ''
    for p in ('والـ', 'وال', 'بالـ', 'بال', 'الـ', 'ال', 'و', 'ب', 'ل'):
        if text.startswith(p) and len(text)-len(p) >= 5:
            return text[len(p):], p
    return text, ''


def review(text):
    """Keep the source, add Latin only for known, unambiguous aliases.

    Fuzzy scoring only offers review hints, never replaces a name. A
    fully unrelated unknown name is not always detectable without human review.
    """
    idx = index()
    hits = list(TOKENS.finditer(text)); out=[]; cursor=i=0; records=[]
    while i < len(hits):
        a=hits[i].start(); m=None
        for count in (2,1):
            if i+count>len(hits): continue
            b=hits[i+count-1].end(); original=text[a:b]
            if count==2 and not re.fullmatch(WORD+r'[ \t]+'+WORD,original): continue
            near=norm(original)
            if count==1 and len(near)<5: continue
            body, prefix=original_and_prefix(original)
            exact=idx.get(near) or idx.get(norm(body))
            if exact:
                status='reference' if len(exact)==1 else 'review'
                m=(count,b,original,next(iter(exact)) if status=='reference' else None,status)
                break
            if count == 2 and any(norm(w) in idx for w in original.split()): continue
            contextual = count == 1 and bool(re.search(r'(?:استمرار|استخدام|اسم الدوا)\s*$', text[:a]))
            if len(norm(body)) < 6:
                if contextual and len(norm(body)) >= 5:
                    m=(count,b,original,None,'review')
                continue
            scores = {}
            for alias, names in idx.items():
                ratio = SequenceMatcher(None, norm(body), alias, autojunk=False).ratio()
                for name in names:
                    scores[name] = max(scores.get(name, 0), ratio)
            ranked = sorted(((score, name) for name, score in scores.items()), reverse=True)
            best, candidate = ranked[0]
            gap = best - ranked[1][0]
            # A fuzzy suggestion is not a correction. Don't show a suggested name
            # if the nearest two options are close or the fragment is too short.
            if best >= .75 and gap >= .15 and len(norm(body)) >= 7:
                m=(count,b,original,candidate,'suggestion')
                break
            if count == 1 and (druglike(near) or best >= .64 or contextual):
                m=(count,b,original,None,'review')
        if not m:
            i+=1; continue
        count,b,original,name,status=m
        if status=='reference' and original.casefold()==name.casefold():
            replacement=original
            status='already_latin'
        elif status=='reference':
            replacement=f'{original} ({name})'
        elif status=='suggestion':
            replacement=f'{original} [ممكن يكون {name}، راجع التسجيل]'
        else:
            replacement=f'{original} {FLAG}'
        out.extend((text[cursor:a],replacement)); cursor=b
        records.append({'heard':original,'reference':name,'status':status})
        i+=count
    out.append(text[cursor:]); return ''.join(out),records


def annotate(data):
    cleaned=[]; records=[]
    for segment in data.get('segments',[]):
        text, changes=review(segment['text']); cleaned.append({**segment, 'text':text})
        records.extend({**x,'start':segment['start']} for x in changes)
    return {**data,'segments':cleaned},records


# This preview is an index of topics to replay, not a clinical summary.
TOPICS = (
    ('وظائف الكلى', r'وظائف الكل|معدل الترشيح'),
    ('نوع القرص', r'نوع القرص|ممتد المفعول'),
    ('الجرعة ووقت الدوا بالنسبة للأكل', r'الأكل|الاكل|الجرعة'),
    ('أعراض المعدة والجفاف', r'الغثيان|المغص|الجفاف|جفاف|الإسهال'),
    ('الصبغة أو الجراحة', r'الصبغة|صبغة|الجراحة'),
    ('متابعة فيتامين بي ١٢', r'فيتامين'),
    ('الفرق بين الأدوية المذكورة', r'متخلطوش|مجموعة مختلفة'),
)


def study_index(data, records):
    from bot.arabic_pdf import stamp
    lines = ['خريطة للمذاكرة من التسجيل. الجرعات وتعليمات الوقف مش منقولة هنا؛ اسمع الجزء الأصلي وراجع مرجع الدوا.']
    for label, pattern in TOPICS:
        match = next((s for s in data.get('segments', []) if re.search(pattern, s['text'])), None)
        if match:
            lines.append(f'• {label}: {stamp(match["start"])}')
    if records:
        lines += ['', HEADER]
    seen = set()
    for record in records:
        heard, guess, status = record['heard'], record['reference'], record['status']
        key = (norm(heard), guess, status)
        if key in seen:
            continue
        seen.add(key)
        if status == 'suggestion':
            label = f'ممكن يكون {guess}، راجع التسجيل'
        elif status == 'review':
            label = 'الاسم محتاج مراجعة'
        else:
            label = f'تهجئة القايمة: {guess}'
        lines.append(f'• {stamp(record["start"])}: «{heard}» ({label})')
    return '\n'.join(lines)
