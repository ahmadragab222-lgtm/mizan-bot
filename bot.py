#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""بوت ميزان يومك على تليجرام - يعمل على ويندوز أو لينكس، من غير أي مكتبات خارجية."""
import json, os, re, sys, time, sqlite3, threading, urllib.request, urllib.parse, datetime, traceback, html as htmllib, subprocess, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
DB   = os.environ.get('MIZAN_DB') or os.path.join(BASE, 'mizan.db')
API_BASE = os.environ.get('TELEGRAM_API_BASE', 'https://api.telegram.org')

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

# ---------------------------------------------------------------- data
def load(name):
    with open(os.path.join(DATA, name), encoding='utf-8') as f:
        return json.load(f)

AZKAR    = load('azkar.json')
SURAHS   = load('surahs.json')
RECITERS = load('reciters.json')
LESSONS  = load('lessons.json')
VIDEOS   = load('videos.json')

try:
    FQ = json.load(open(os.path.join(DATA, 'faqieh.json'), encoding='utf-8'))
except Exception:
    FQ = []
FQ_BY_NAME = {x['name']: x for x in FQ}
SHEIKHS = [x['name'] for x in FQ] if FQ else []
for _n in LESSONS.keys():
    if _n not in SHEIKHS:
        SHEIKHS.append(_n)
MAX_URL_AUDIO = 20 * 1024 * 1024      # تليجرام بيسحب من لينك لحد 20 ميجا
MAX_UPLOAD    = 50 * 1024 * 1024      # أقصى ملف يبعته البوت نفسه
ALLOW_UPLOAD  = os.environ.get('MIZAN_UPLOAD_BIG', '1') == '1'

WIRD_ITEMS = [
    ('morning', 'أذكار الصباح'),
    ('evening', 'أذكار المساء'),
    ('quran',   '١٠ صفحات قرآن'),
    ('tasbih',  '٥٠٠٠ تسبيحة'),
    ('lesson',  'درسان صوتيان'),
]
REM_KINDS = [('morning', 'أذكار الصباح'), ('evening', 'أذكار المساء'), ('wird', 'ورد اليوم'), ('lesson', 'درس اليوم')]
REM_DEFAULT = {'morning': '05:30', 'evening': '18:00', 'wird': '21:00', 'lesson': '20:00'}
TASBIH_GOAL = 5000


# ---------------------------------------------------------------- token
def dlog(msg):
    """سجل بسيط يتقرأ من الريبو عشان نعرف البوت شاف إيه."""
    try:
        with open(os.path.join(BASE, 'debug.log'), 'a', encoding='utf-8') as f:
            f.write('%s %s\n' % (datetime.datetime.now().strftime('%H:%M:%S'), msg))
    except Exception:
        pass


def read_token():
    t = os.environ.get('TELEGRAM_BOT_TOKEN', '').strip()
    if t:
        return t
    p = os.path.join(BASE, 'token.txt')
    if os.path.exists(p):
        t = open(p, encoding='utf-8').read().strip()
        if t and not t.startswith('#'):
            return t
    if not sys.stdin or not sys.stdin.isatty():
        return ''
    print('محتاج توكن البوت من BotFather.\nالصقه هنا واضغط Enter:')
    try:
        t = input().strip()
    except Exception:
        t = ''
    if t:
        open(p, 'w', encoding='utf-8').write(t)
    return t


TOKEN = read_token()
if not TOKEN:
    print('مفيش توكن. حط التوكن في ملف token.txt جنب البرنامج وشغله تاني.')
    sys.exit(1)
API = '%s/bot%s/' % (API_BASE, TOKEN)


# ---------------------------------------------------------------- tg api
def _multipart(fields, files):
    b = '----mizan' + str(int(time.time() * 1000))
    out = []
    for k, v in fields.items():
        if v is None:
            continue
        if isinstance(v, (dict, list)):
            v = json.dumps(v, ensure_ascii=False)
        out.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k, v)).encode('utf-8'))
    for k, v in files.items():
        fn, content = v[0], v[1]
        mime = v[2] if len(v) > 2 else 'audio/mpeg'
        out.append(('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\nContent-Type: %s\r\n\r\n' % (b, k, fn, mime)).encode('utf-8'))
        out.append(content)
        out.append(b'\r\n')
    out.append(('--%s--\r\n' % b).encode('utf-8'))
    return b''.join(out), 'multipart/form-data; boundary=%s' % b


def api(method, files=None, timeout=70, **params):
    for attempt in range(3):
        try:
            if files:
                body, ctype = _multipart(params, files)
            else:
                body = json.dumps(params, ensure_ascii=False).encode('utf-8')
                ctype = 'application/json'
            req = urllib.request.Request(API + method, data=body, headers={'Content-Type': ctype})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read().decode('utf-8'))
            except Exception:
                err = {'description': str(e)}
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2 + attempt * 2)
                continue
            desc = err.get('description') or ''
            if 'message is not modified' not in desc and 'query is too old' not in desc:
                print('[api error]', method, desc)
                dlog('api error %s %s' % (method, desc))
            return {'ok': False, 'description': desc}
        except Exception as e:
            if attempt < 2:
                time.sleep(2)
                continue
            print('[net error]', method, e)
            dlog('net error %s %s' % (method, e))
            return {'ok': False, 'description': str(e)}


def send(chat_id, text, kb=None, parse=None):
    p = {'chat_id': chat_id, 'text': text, 'disable_web_page_preview': True}
    if kb:
        p['reply_markup'] = kb
    if parse:
        p['parse_mode'] = parse
    return api('sendMessage', **p)


def edit(chat_id, msg_id, text, kb=None):
    p = {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'disable_web_page_preview': True}
    if kb:
        p['reply_markup'] = kb
    r = api('editMessageText', **p)
    if not r.get('ok'):
        if 'message is not modified' in (r.get('description') or ''):
            return r
        return send(chat_id, text, kb)
    return r


def send_audio(chat_id, url, title, performer, caption=None):
    return api('sendAudio', chat_id=chat_id, audio=url, title=title, performer=performer, caption=caption or '')


def send_audio_file(chat_id, path, title, performer, caption=None):
    with open(path, 'rb') as f:
        content = f.read()
    return api('sendAudio', files={'audio': (os.path.basename(path), content)},
               chat_id=chat_id, title=title, performer=performer, caption=caption or '')


def url_size(url):
    try:
        req = urllib.request.Request(url, method='HEAD', headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=20) as r:
            return int(r.headers.get('Content-Length') or 0)
    except Exception:
        return 0


def download(url, path):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=120) as r, open(path, 'wb') as f:
        while True:
            chunk = r.read(262144)
            if not chunk:
                break
            f.write(chunk)


def get_size(url):
    key = 'size:' + url
    v = cache_get(key)
    if v:
        return int(v)
    s = url_size(url)
    if s:
        cache_set(key, s)
    return s


def send_audio_fid(chat_id, fid, caption=None):
    return api('sendAudio', chat_id=chat_id, audio=fid, caption=caption or '')


def note_send(chat_id, text):
    r = send(chat_id, text)
    return (r.get('result') or {}).get('message_id')


def note_drop(chat_id, mid):
    if mid:
        api('deleteMessage', chat_id=chat_id, message_id=mid)


def log_time(kind, url, t0):
    try:
        with open(os.path.join(BASE, 'bot.log'), 'a', encoding='utf-8') as f:
            f.write('%s %.1fs %-5s %s\n' % (datetime.datetime.now().strftime('%H:%M:%S'), time.time() - t0, kind, url[-70:]))
    except Exception:
        pass


def deliver_audio(chat_id, url, title, performer, caption=None):
    """أسرع طريقة: file_id متخزن → لينك مباشر (≤٢٠ ميجا) → لينك فوري مع زرار تنزيل للملفات الكبيرة."""
    t0 = time.time()
    fid = cache_get('fid:' + url)
    if fid:
        r = send_audio_fid(chat_id, fid, caption)
        if r.get('ok'):
            log_time('fid', url, t0)
            return True
    size = get_size(url)
    if size and size <= MAX_URL_AUDIO:
        note = None
        if size > 3 * 1024 * 1024:
            note = note_send(chat_id, '⏳ بجهّز الملف...')
        r = send_audio(chat_id, url, title, performer, caption)
        if r.get('ok'):
            a = (r.get('result') or {}).get('audio') or {}
            if a.get('file_id'):
                cache_set('fid:' + url, a['file_id'])
            note_drop(chat_id, note)
            log_time('url', url, t0)
            return True
        note_drop(chat_id, note)
    # أكبر من حد اللينك: نبعت اللينك فورًا + زرار لو عايز الملف جوه تليجرام
    pid = str(int(time.time() * 1000))[-9:]
    cache_set('au:' + pid, {'url': url, 'title': title, 'performer': performer, 'caption': caption or title})
    mb = round(size / 1048576, 1) if size else '؟'
    txt = '%s\n\nحجم الملف %s ميجا (أكبر من حد تليجرام المباشر ٢٠ ميجا).\nاسمعها حالًا من اللينك ده:\n%s' % (caption or title, mb, url)
    if size and size <= MAX_UPLOAD and ALLOW_UPLOAD:
        txt += '\n\nولو عايزها ملف جوه تليجرام، دوس الزرار — بتنزّل مرة واحدة وبتفضل جاهزة بعد كده.'
        send(chat_id, txt, kb([[btn('⬇️ نزّلها جوه تليجرام', 'au:' + pid)]]))
    else:
        send(chat_id, txt)
    log_time('link', url, t0)
    return True


def upload_pending(chat_id, pid):
    """تنزيل ورفع ملف كبير بعد ما المستخدم يطلبه."""
    data = cache_get('au:' + pid)
    if not data:
        send(chat_id, 'الطلب ده انتهى، اختار الملف تاني.')
        return
    url = data['url']
    fid = cache_get('fid:' + url)
    if fid:
        r = send_audio_fid(chat_id, fid, data['caption'])
        if r.get('ok'):
            return
    note = note_send(chat_id, '⏳ بنزّل الملف...')
    tmp = os.path.join(BASE, 'tmp_audio.mp3')
    try:
        download(url, tmp)
        r = send_audio_file(chat_id, tmp, data['title'], data['performer'], data['caption'])
        if r.get('ok'):
            a = (r.get('result') or {}).get('audio') or {}
            if a.get('file_id'):
                cache_set('fid:' + url, a['file_id'])
    except Exception as e:
        print('[upload error]', e)
        send(chat_id, 'مقدرتش أنزّل الملف ده دلوقتي، جرّب من اللينك.')
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
        note_drop(chat_id, note)


# ---------------------------------------------------------------- youtube links
YT_UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36',
         'Accept-Language': 'ar,en;q=0.8'}


def http_get(url, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url, headers=YT_UA), timeout=timeout) as r:
        return r.read().decode('utf-8', 'ignore')


def yt_ids(url):
    """يرجّع (video_id, playlist_id) من أي لينك يوتيوب."""
    m = re.search(r'(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*?&)?v=|shorts/|live/|embed/|v/))([A-Za-z0-9_-]{11})', url)
    vid = m.group(1) if m else None
    pm = re.search(r'[?&]list=([A-Za-z0-9_-]+)', url)
    return vid, (pm.group(1) if pm else None)


def _ytdata(html):
    m = re.search(r'var ytInitialData\s*=\s*(\{.*?\});</script>', html, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except Exception:
        return None


def _walk(obj, key, out):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key and isinstance(v, dict):
                out.append(v)
            _walk(v, key, out)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, key, out)


def _txt(node):
    if not node:
        return ''
    if isinstance(node.get('simpleText'), str):
        return node['simpleText']
    return ''.join(r.get('text', '') for r in (node.get('runs') or []))


def _secs(d):
    try:
        parts = [int(x) for x in str(d).split(':')]
        s = 0
        for p in parts:
            s = s * 60 + p
        return s
    except Exception:
        return 0


def yt_info(vid):
    try:
        u = 'https://www.youtube.com/oembed?format=json&url=' + urllib.parse.quote('https://youtu.be/' + vid)
        return json.loads(http_get(u, 20))
    except Exception:
        return None


def yt_search(q, limit=10):
    try:
        html = http_get('https://www.youtube.com/results?hl=ar&search_query=' + urllib.parse.quote(q))
        data = _ytdata(html)
        out = []
        _walk(data, 'videoRenderer', out)
        res = []
        for r in out:
            v = r.get('videoId')
            if not v:
                continue
            runs = (r.get('ownerText') or {}).get('runs') or []
            cid = None
            if runs:
                cid = ((runs[0].get('navigationEndpoint') or {}).get('browseEndpoint') or {}).get('browseId')
            res.append({'id': v, 'title': _txt(r.get('title')), 'dur': _txt(r.get('lengthText')),
                        'channel': _txt((r.get('ownerText') or {})), 'cid': cid})
            if len(res) >= limit:
                break
        return res
    except Exception:
        return []


def yt_playlist(plid, limit=25):
    try:
        html = http_get('https://www.youtube.com/playlist?hl=ar&list=' + plid)
        data = _ytdata(html)
        out = []
        _walk(data, 'playlistVideoRenderer', out)
        items = []
        for r in out:
            v = r.get('videoId')
            if not v:
                continue
            items.append({'id': v, 'title': _txt(r.get('title')), 'dur': _txt(r.get('lengthText'))})
            if len(items) >= limit:
                break
        total = len(out)
        return items, total
    except Exception:
        return [], 0


AR_STOP = {'الحلقة', 'حلقة', 'السلسلة', 'سلسلة', 'الدرس', 'درس', 'كاملة', 'كامل', 'من', 'في', 'على', 'عن',
           'مع', 'الشيخ', 'الشيخ', 'جزء', 'الجزء', 'مقطع', 'كليب', 'جديد', 'جديدة'}

# كلام متكرر في كل فيديوهات السلسلة — مش بيفرّق درس عن درس
GENERIC_TALK = {'شرح', 'اسماء', 'الله', 'الحسني', 'اسم', 'محاضره', 'خطبه', 'كلمه', 'لقاء', 'برنامج',
                'وقفه', 'سلسله', 'حلقه', 'درس', 'دروس', 'الدرس', 'الحلقه', 'كامل', 'كامله', 'جزء',
                'للشيخ', 'الشيخ', 'ش'}


def _norm(t):
    t = re.sub(r'[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]', '', t or '')
    t = t.replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا').replace('ى', 'ي').replace('ة', 'ه')
    t = re.sub(r'[^\w\s]', ' ', t)
    return t


def _words(t):
    out = set()
    for w in _norm(t).split():
        if len(w) < 2 or w in AR_STOP:
            continue
        out.add(w)
    return out


def _nums(t):
    return set(re.findall(r'\d{1,4}', (t or '')[:80]))


def _sim(a, b):
    A, B = _words(a), _words(b)
    if not A or not B:
        return 0.0
    return len(A & B) / float(len(A | B))


def yt_channel_search(cid, q, limit=10):
    """بحث جوه قناة الشيخ نفسها."""
    try:
        url = 'https://www.youtube.com/channel/%s/search?hl=ar&query=%s' % (cid, urllib.parse.quote(q))
        data = _ytdata(http_get(url, 25))
        out = []
        _walk(data, 'videoRenderer', out)
        res = []
        for r in out:
            v = r.get('videoId')
            if not v:
                continue
            res.append({'id': v, 'title': _txt(r.get('title')), 'dur': _txt(r.get('lengthText')),
                        'channel': _txt((r.get('ownerText') or {}))})
            if len(res) >= limit:
                break
        return res
    except Exception:
        return []


def yt_duration(vid):
    try:
        html = http_get('https://www.youtube.com/watch?hl=ar&v=' + vid, 25)
        m = re.search(r'"lengthSeconds":"(\d+)"', html)
        return int(m.group(1)) if m else 0
    except Exception:
        return 0


def fb_title(url):
    """يحاول يقرأ عنوان فيديو فيسبوك."""
    try:
        u = 'https://www.facebook.com/plugins/video/oembed.json/?url=' + urllib.parse.quote(url, safe='')
        d = json.loads(http_get(u, 20))
        if d.get('title'):
            return htmllib.unescape(d['title']), htmllib.unescape(d.get('author_name', ''))
    except Exception:
        pass
    try:
        html = http_get(url, 25)
        m = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', html) or \
            re.search(r'<meta[^>]+content="([^"]+)"[^>]+property="og:title"', html)
        if m:
            return htmllib.unescape(m.group(1)), ''
    except Exception:
        pass
    return None, ''


GENERIC_WORDS = ['tiktok', 'make your day', 'instagram', 'facebook', 'استكشاف', 'رائجة',
                 'log in', 'تسجيل الدخول', 'watch videos', 'discover', 'original sound', 'الصوت الأصلي']


def _clean_title(t):
    if not t:
        return ''
    t = htmllib.unescape(t).strip()
    for junk in ['| TikTok', '- TikTok', '• Instagram photos and videos', '• Instagram', '| Facebook',
                 '- YouTube', '| YouTube', 'على TikTok', 'TikTok']:
        t = t.replace(junk, '')
    return re.sub(r'\s+', ' ', t).strip(' |-–•')


def _platform(url):
    low = url.lower()
    if 'tiktok' in low:
        return 'تيك توك'
    if 'instagram' in low:
        return 'انستجرام'
    if 'facebook' in low or 'fb.watch' in low:
        return 'فيسبوك'
    if 'youtu' in low:
        return 'يوتيوب'
    return re.sub(r'^www\.', '', urllib.parse.urlparse(url).netloc or 'الموقع')


def _generic_meta(t):
    if not t:
        return True
    low = t.lower()
    return any(bad in low for bad in GENERIC_WORDS)


def _generic(t):
    if not t:
        return True
    if _generic_meta(t):
        return True
    return len(_words(t)) < 3


def page_title(url):
    try:
        html = http_get(url, 25)
    except Exception:
        return ''
    for pat in [r'property=["\']og:title["\'][^>]*content=["\']([^"\']+)',
                r'content=["\']([^"\']+)["\'][^>]*property=["\']og:title',
                r'<title[^>]*>(.*?)</title>']:
        m = re.search(pat, html, re.S | re.I)
        if m:
            return _clean_title(m.group(1))
    return ''


def tiktok_title(url):
    try:
        u = 'https://www.tiktok.com/oembed?url=' + urllib.parse.quote(url, safe='')
        d = json.loads(http_get(u, 20))
        return _clean_title(d.get('title', '')), htmllib.unescape(d.get('author_name', ''))
    except Exception:
        return '', ''


def instagram_title(url):
    try:
        u = 'https://www.instagram.com/api/v1/oembed/?url=' + urllib.parse.quote(url, safe='')
        d = json.loads(http_get(u, 20))
        if d.get('title'):
            return _clean_title(d.get('title', '')), htmllib.unescape(d.get('author_name', ''))
    except Exception:
        pass
    return '', ''


def find_full_episode(chat_id, title, channel, own_dur, own_id=None, desc=''):
    """يدور على نفس الدرس بالظبط: نفس الشيخ + عنوان مطابق. مش بيجزم لو مش متأكد."""
    core = re.sub(r'^[\d\s\-\|.]+', '', title or '').strip() or title
    q = (core + ' ' + channel).strip() if channel else core
    cands = yt_search(q, 15)
    if desc:
        cands += yt_search((core + ' ' + desc[:80] + ' ' + channel).strip(), 8)
    # اسم الشيخ لو مكتوب في العنوان/الوصف: "| الشيخ أمجد سمير"
    _m = re.search(r'(?:الشيخ|للشيخ|د\.?)\s+([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+)?)',
                   (title or '') + ' ' + (desc or ''))
    sh_words = _words(_m.group(1)) if _m else set()
    core_clean = core
    if _m:
        core_clean = core.replace(_m.group(0), ' ')
    core_clean = re.sub(r'(?:^|\s)(?:الشيخ|للشيخ)(?:\s|$)', ' ', core_clean)
    core_words = _words(core_clean) or _words(core)
    ch_words = _words(channel)
    # كلام السلسلة الثابت + اسم الشيخ/القناة مش بيفرّق درس عن درس
    dist_words = core_words - GENERIC_TALK - ch_words
    seen = set()
    scored = []
    near = []
    for c in cands:
        if c['id'] in seen:
            continue
        seen.add(c['id'])
        if own_id and c['id'] == own_id:
            continue
        qn, cn = _nums(title), _nums(c['title'])
        if qn and cn and not (qn & cn):
            continue
        cand_words = _words(c['title'])
        cch = _words(c.get('channel', ''))
        ch_sim = (len(ch_words & cch) / float(len(ch_words))) if ch_words else 0.0
        # أو اسم الشيخ نفسه في قناة الفيديو أو عنوانه
        if sh_words:
            hit = len(sh_words & (cch | cand_words))
            if hit >= min(2, len(sh_words)):
                ch_sim = max(ch_sim, 0.6)
        shared = core_words & cand_words
        exact_phrase = bool(core) and (_norm(core) in _norm(c['title']))
        speaker_ok = (ch_sim >= 0.5 or exact_phrase)
        if speaker_ok:
            near.append({'c': c, 'dur': _secs(c['dur']), 'shared': len(shared),
                         'distinct': len(dist_words & cand_words), 'ch_sim': ch_sim})
        # شرط أساسي: المتحدث نفسه (أو العنوان كامل حرفيًا)
        if not speaker_ok:
            continue
        # ولازم كلمة مميزة من عنوان الدرس تكون في عنوان الفيديو (مش كلام السلسلة)
        if dist_words and not (dist_words & cand_words) and not exact_phrase:
            continue
        # وشرط تاني: الدرس نفسه — كلمتين مميزتين على الأقل، أو العنوان كامل
        if len(core_words) >= 2:
            if len(shared) < 2 and not exact_phrase:
                continue
            sim = len(shared) / float(len(core_words | cand_words) or 1)
            if sim < 0.25 and not exact_phrase:
                continue
            sim = max(sim, 0.6 if exact_phrase else sim)
        else:
            # عنوان كلمة واحدة: منجزمش غير لو العنوان نفسه هو نفسه
            if _norm(core) != _norm(c['title']):
                continue
            sim = 0.9
        scored.append({'sim': sim, 'ch_sim': ch_sim, 'dur': _secs(c['dur']), 'c': c})
    # خطوة تانية: بحث جوه قناة الشيخ نفسها (مرشح مش مؤكد)
    longs = []
    if own_dur:
        spk_cid = None
        for x in near:
            if x['c'].get('cid') and x['ch_sim'] >= 0.5:
                spk_cid = x['c']['cid']
                break
        if spk_cid:
            need = max(300, own_dur * 3)
            words = [w for w in re.split(r'[\s\.\|\-،؟!]+', (core_clean or core)) if len(w) >= 3][:3]
            tries = [' '.join(words)] if words else []
            if dist_words:
                tries.append(' '.join(sorted(dist_words)[:2]))
            for qq in tries:
                got = [y for y in yt_channel_search(spk_cid, qq) if _secs(y['dur']) >= need]
                if got:
                    longs = got
                    break
            # لازم عنوانه فيه كلمة من الدرس نفسه، وإلا منعرضش حد
            longs = [y for y in longs if (_words(y['title']) & dist_words)]
            longs.sort(key=lambda y: _secs(y['dur']), reverse=True)

    def pick_guess(alts_list):
        for y in longs:
            if own_id and y['id'] == own_id:
                continue
            if any(a['id'] == y['id'] for a in alts_list):
                continue
            return y
        return None
    if not scored:
        near.sort(key=lambda x: (x['distinct'], x['shared'], x['dur']), reverse=True)
        alts = [x['c'] for x in near[:3]]
        if own_dur and own_dur >= 900:
            return {'already': True, 'c': None}, alts, guess
        return None, alts, pick_guess(alts)
    scored.sort(key=lambda x: (x['dur'] * (0.4 + x['sim']), x['ch_sim']), reverse=True)
    best = scored[0]
    alts = [x['c'] for x in scored[1:4]]
    own_dur = own_dur or 0
    if own_dur >= 900 and best['dur'] <= own_dur * 1.25:
        return {'already': True, 'c': None}, alts, pick_guess(alts)
    if own_dur and best['dur'] and own_dur >= best['dur'] * 0.85:
        return {'already': True, 'c': None}, alts, pick_guess(alts)
    # قاعدة الطول: «الحلقة الكاملة» لازم تكون أطول بكتير من مقطعه (٥ دقايق على الأقل و٣ أضعاف)
    if own_dur:
        need = max(300, own_dur * 3)
        strong = [x for x in scored if x['dur'] >= need]
        if not strong:
            short = sorted(scored, key=lambda x: x['dur'], reverse=True)[:3]
            return None, [x['c'] for x in short], pick_guess([x['c'] for x in short])
        best = strong[0]
        alts = [x['c'] for x in strong[1:4]]
    return {'already': False, 'c': best['c'], 'dur': best['dur'], 'sim': best['sim']}, alts, pick_guess(alts)


def ytdlp_meta(url):
    """يجرّب يستخرج العنوان من الموقع بـ yt-dlp (لو متاح)."""
    try:
        r = subprocess.run(['yt-dlp', '--skip-download', '--no-warnings', '--no-playlist',
                            '--dump-single-json', '--socket-timeout', '20', url],
                           capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            return None
        d = json.loads(r.stdout)
        title = (d.get('title') or d.get('fulltitle') or '').strip()
        desc = (d.get('description') or '').strip().split('\n')[0][:160]
        # عنوان زي "12K views · 1.1K reactions | الإله | الشيخ ..." → نشيل الإحصائيات
        if re.search(r'views|reactions|مشاهدة|تفاعل|likes', title, re.I):
            cleaned = re.sub(r'^[^|]*\|\s*', '', title).strip()
            title = desc if (desc and len(_words(desc)) >= 2) else cleaned
        if not title:
            title = desc
        up = d.get('uploader') or d.get('channel') or ''
        full_desc = re.sub(r'\s+', ' ', (d.get('description') or '')).strip()[:300]
        dur = int(d.get('duration') or 0)
        # نشيل اسم القناة من العنوان لو مكرر
        if up:
            for variant in {up, up.replace('الشيخ ', ''), up.replace('د. ', ''), up.replace('د ', '')}:
                if variant and variant in title:
                    title = title.replace(variant, ' ')
        title = re.sub(r'\s*[|\-–]\s*$', '', re.sub(r'\s+', ' ', title)).strip(' |-–')
        # عنوان فاضي أو كلام دعائي/إعلاني → نجيب نص الدرس من الوصف
        JUNK = ('تم إنشاء هذه الفيديوهات', 'صفحة محبين', 'غير رسمية', 'قناته الرسمية', 'تابعونا',
                'اشترك', 'مشاهدة', 'تفاعل', 'views', 'reactions', 'on reels', 'reels',
                'استكشاف مقاطع', 'facebook watch', 'watch')
        if any(j in title.lower() for j in JUNK) or len(_words(title)) < 2:
            body = re.sub(r'https?://\S+', ' ', full_desc)
            body = re.sub(r'#\S+', ' ', body)
            body = re.sub(r'[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]', ' ', body)
            for j in JUNK:
                body = body.replace(j, ' ')
            body = re.sub(r'\s+', ' ', body).strip()
            if 'الشيخ' in body:
                body = body[body.index('الشيخ'):]
            for sent in re.split(r'[\.\!\?\n\u061F]', body):
                if len(_words(sent)) >= 3:
                    title = sent.strip()[:80]
                    break
        return {'title': title, 'uploader': up, 'desc': full_desc, 'dur': dur} if title else None
    except Exception:
        return None


MAX_VIDEO = 48 * 1024 * 1024          # حد أمان لرفع الفيديو لتليجرام


def dl_video(url):
    """بينزّل الفيديو بـ yt-dlp (جودة صغيرة). بيرجع مسار الملف أو None."""
    d = os.path.join(tempfile.gettempdir(), 'mizan_vid')
    try:
        os.makedirs(d, exist_ok=True)
        for f in os.listdir(d):
            try:
                os.remove(os.path.join(d, f))
            except Exception:
                pass
    except Exception:
        return None
    fmts = ('best[height<=360][ext=mp4]/best[height<=360]/worst[ext=mp4]/worst',
            'worst[ext=mp4]/worst')
    for fmt in fmts:
        try:
            subprocess.run(['yt-dlp', '--no-warnings', '--no-playlist', '--socket-timeout', '20',
                            '--max-filesize', str(MAX_VIDEO), '-f', fmt,
                            '-o', os.path.join(d, 'v_%(id)s.%(ext)s'), url],
                           capture_output=True, text=True, timeout=300)
        except Exception:
            continue
        got = [os.path.join(d, f) for f in os.listdir(d)]
        got = [f for f in got if os.path.getsize(f) <= MAX_VIDEO]
        if got:
            got.sort(key=os.path.getsize, reverse=True)
            return got[0]
    return None


def send_video(chat_id, url, caption, kb=None):
    """بينزّل الفيديو ويبعته جوه تليجرام. بيرجع True لو اتبعت."""
    path = dl_video(url)
    if not path:
        dlog('dl failed %s' % url)
        return False
    try:
        with open(path, 'rb') as f:
            content = f.read()
    except Exception:
        return False
    r = api('sendVideo', files={'video': (os.path.basename(path), content, 'video/mp4')},
            timeout=300, chat_id=chat_id, caption=caption[:1000], supports_streaming=True,
            reply_markup=kb)
    dlog('sendVideo ok=%s %s' % (r.get('ok'), r.get('description', '')))
    try:
        os.remove(path)
    except Exception:
        pass
    return bool(r.get('ok'))


def _start_secs(url):
    """وقت البداية لو اللينك فيه t= أو start=."""
    m = re.search(r'[?&#](?:t|start)=([0-9hms]+)', url or '')
    if not m:
        return 0
    v = m.group(1)
    if v.isdigit():
        return int(v)
    total = 0
    for n, u in re.findall(r'(\d+)([hms])', v):
        total += int(n) * {'h': 3600, 'm': 60, 's': 1}[u]
    return total


FAQIEH = 'https://faqieh.com/api/v1'
_ASR_MODEL = [None]


def fq_get(path, timeout=25):
    """طلب لـ faqieh مع احترام Retry-After."""
    for attempt in range(3):
        try:
            req = urllib.request.Request(FAQIEH + path, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            if e.code == 429:
                try:
                    wait = int(e.headers.get('Retry-After') or 5)
                except Exception:
                    wait = 5
                time.sleep(min(wait, 30))
                continue
            return None
        except Exception:
            time.sleep(2)
    return None


def fq_speaker(name):
    """اسم الشيخ → id في faqieh."""
    d = fq_get('/search?q=' + urllib.parse.quote(name))
    for s in ((d or {}).get('data') or {}).get('speakers', {}).get('results', []) or []:
        if _norm(s.get('name', '')) == _norm(name) or _norm(name) in _norm(s.get('name', '')):
            return s.get('id'), s.get('name')
    return None, None


def fq_search(q):
    d = fq_get('/search?q=' + urllib.parse.quote(q))
    return ((d or {}).get('data') or {}).get('transcripts', {}).get('results', []) or []


def fq_media(mid):
    d = fq_get('/media/%s' % mid)
    return (d or {}).get('data')


def fq_media_of_speaker(sid, q):
    d = fq_get('/media?speaker_id=%s&q=%s' % (sid, urllib.parse.quote(q)))
    return [m.get('id') for m in ((d or {}).get('data') or [])]


def asr_text(path):
    """تفريغ صوت المقطع بـ faster-whisper (لو متاح)."""
    try:
        from faster_whisper import WhisperModel
    except Exception:
        return ''
    try:
        if _ASR_MODEL[0] is None:
            _ASR_MODEL[0] = WhisperModel('small', device='cpu', compute_type='int8')
        segs, _info = _ASR_MODEL[0].transcribe(path, language='ar', beam_size=1)
        return ' '.join(s.text.strip() for s in segs)
    except Exception:
        return ''


def fq_phrases(text, n=10):
    words = re.sub(r'[^\u0600-\u06FF\s]', ' ', text or '').split()
    out, i = [], 0
    while i < len(words) - 5 and len(out) < n * 3:
        chunk = words[i:i + 7]
        strong = len([w for w in chunk if len(w) > 3 and w not in AR_STOP and w not in GENERIC_TALK])
        if strong >= 4:
            out.append(' '.join(chunk))
            i += 7
        else:
            i += 2
    return out[:n]


def fq_match(meta, path):
    """يدوّر على الدرس الكامل في faqieh بمطابقة كلام المقطع."""
    text = asr_text(path)
    if not text:
        return None, 'مفيش تفريغ صوت'
    heard = ''
    for sent in re.split(r'[\u061F\?!\.]', text):
        if len(_words(sent)) >= 3:
            heard = sent.strip()[:80]
            break
    heard = heard or text[:80]
    up = meta.get('uploader', '') or ''
    names = [up]
    for pre in ('محبي الشيخ ', 'محب الشيخ ', 'صفحة ', 'قناة '):
        if up.startswith(pre):
            names.append(up[len(pre):])
    # اسم الشيخ من العنوان لو الصفحة مش باسمه
    m = re.search(r'(?:الشيخ|للشيخ|الشيخ/|د\.?)\s+([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+)?)',
                  (meta.get('title') or ''))
    if m:
        names.append(m.group(1))
    # اسم العائلة في آخر اسم الصفحة (هنّاد الحويني → الحويني) + هاشتاجات العنوان
    if up.split():
        names.append(up.split()[-1])
    for tag in re.findall(r'#([\u0600-\u06FF_]+)', meta.get('title') or ''):
        names.append(tag)
    sid = sname = None
    for nm in names:
        nm = nm.strip()
        if not nm:
            continue
        sid, sname = fq_speaker(nm)
        if sid:
            break
    votes = {}
    for p in fq_phrases(text):
        for t in fq_search(p)[:4]:
            m = re.search(r'/media/(\d+)\?t=([\d.]+)', t.get('url') or '')
            if not m:
                continue
            votes.setdefault(int(m.group(1)), []).append(float(m.group(2)))
        time.sleep(1)
    clip_dur = meta.get('dur') or 0
    ranked = sorted(votes.items(), key=lambda x: -len(x[1]))
    need_hits = 2 if sid else 3
    for mid, ts in ranked[:4]:
        if len(ts) < need_hits:
            continue
        ts = sorted(ts)
        if (ts[-1] - ts[0]) > max(3 * (clip_dur or 60), 240):
            continue
        md = fq_media(mid)
        if not md or (md.get('duration') or 0) < 600:
            continue
        if sid and md.get('title'):
            if mid not in fq_media_of_speaker(sid, md['title'][:60]):
                continue
        return {'id': mid, 'title': md.get('title'), 'dur': md.get('duration_label'),
                'url': '%s?t=%d' % (md.get('url'), int(ts[0])), 'ts': int(ts[0]),
                'audio': md.get('audio_url'), 'source': md.get('source_url'),
                'speaker': sname or up, 'hits': len(ts), 'heard': heard}, ''
    return {'heard': heard}, 'مفيش تطابق واثق'


MAX_AUDIO = 45 * 1024 * 1024


def send_video_path(chat_id, path, caption, kb=None):
    try:
        with open(path, 'rb') as f:
            content = f.read()
    except Exception:
        return False
    r = api('sendVideo', files={'video': (os.path.basename(path), content, 'video/mp4')},
            timeout=300, chat_id=chat_id, caption=caption[:1000], supports_streaming=True,
            reply_markup=kb)
    dlog('sendVideo ok=%s %s' % (r.get('ok'), r.get('description', '')))
    return bool(r.get('ok'))


def send_audio_url(chat_id, url, caption):
    """بينزّل صوت الحلقة ويبعته (لو مش أكبر من الحد)."""
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=240) as r:
            content = r.read(MAX_AUDIO + 1)
    except Exception as e:
        dlog('audio dl failed %s' % e)
        return False
    if len(content) > MAX_AUDIO:
        dlog('audio too big %s' % len(content))
        return False
    r = api('sendAudio', files={'audio': ('lesson.webm', content, 'audio/webm')},
            timeout=300, chat_id=chat_id, caption=caption[:900])
    if not r.get('ok'):
        r = api('sendDocument', files={'document': ('lesson.webm', content, 'audio/webm')},
                timeout=300, chat_id=chat_id, caption=caption[:900])
    dlog('sendAudio ok=%s %s' % (r.get('ok'), r.get('description', '')))
    return bool(r.get('ok'))


def _junk_title(t):
    """عنوان مش عنوان: 'on Reels' وأخواتها."""
    if not t:
        return True
    low = t.lower().strip()
    for j in ('on reels', 'reels', 'استكشاف مقاطع', 'facebook watch', 'تم إنشاء هذه الفيديوهات',
              'صفحة محبين', 'watch'):
        if j in low:
            return True
    return len(_words(t)) < 2 and not any('\u0600' <= ch <= '\u06FF' for ch in t)


def handle_link(chat_id, text):
    """أي لينك → نقراه ونبعت نفس الفيديو: ملف جوه تليجرام لو ينفع، أو اللينك بنفس اللحظة."""
    url = text.strip()
    low = url.lower()
    is_yt = 'youtu' in low
    start_sec = _start_secs(url)
    title = channel = desc = ''
    dur = 0
    own_id = None
    kb_main = kb([[btn('🔊 الدروس والخُطب', 'l:list')], [btn('🏠 القائمة', 'menu')]])
    dlog('link %s' % url)
    send(chat_id, '⏳ بقرأ اللينك...')

    if is_yt:
        vid, _plid = yt_ids(url)
        if not vid:
            send(chat_id, 'مش قادر أفهم اللينك ده. تأكد إنه لينك فيديو صحيح.')
            return
        own_id = vid
        info = yt_info(vid)
        if not info:
            send(chat_id, 'مقدرتش أقرأ الفيديو ده — يمكن محذوف أو خاص.\nجرّب تبعتلي لينك تاني.',
                 kb([[btn('🏠 القائمة', 'menu')]]))
            return
        title = _clean_title(info.get('title', ''))
        channel = info.get('author_name', '')
        dur = yt_duration(vid)
        if not dur:
            for _r in yt_search(title, 10):
                if _r['id'] == vid:
                    dur = _secs(_r['dur'])
                    break
    else:
        meta = ytdlp_meta(url)
        if meta:
            title = meta['title']
            channel = meta.get('uploader', '')
            desc = meta.get('desc', '')
            dur = meta.get('dur', 0)
        first_title = title
        if not title or _generic_meta(title) or _junk_title(title):
            if 'tiktok.com' in low:
                t2, c2 = tiktok_title(url)
            elif 'instagram.com' in low:
                t2, c2 = instagram_title(url)
            elif 'facebook.com' in low or 'fb.watch' in low:
                t2, c2 = fb_title(url)
            else:
                t2, c2 = page_title(url), ''
            t2 = _clean_title(t2 or '')
            if t2 and not _junk_title(t2) and not _generic_meta(t2):
                title = t2
                channel = channel or c2
            else:
                title = first_title
        if title and _junk_title(title):
            t3 = _clean_title(page_title(url) or '')
            if t3 and not _junk_title(t3) and not _generic_meta(t3):
                title = t3
            elif desc and not _junk_title(desc):
                title = desc[:90]
            else:
                title = first_title
        if not title or _generic_meta(title):
            send(chat_id, 'لينك %s ده مش قادر أقراه (بيحتاج تسجيل دخول أو الفيديو مش عام).\nابعتلي اسم الدرس أو اسم الشيخ وأنا أدوّرلك عليه.' % _platform(url),
                 kb_main)
            return

    if _junk_title(title) or _generic_meta(title):
        title = channel or 'فيديو'
    head = '🎬 %s' % title[:120]
    if channel:
        head += '\nالقناة: %s' % channel
    if dur:
        head += '\nالطول: %s' % _fmt(dur)
    if dur >= 1200:
        head += '\nده الدرس كامل.'
    if start_sec:
        head += '\nالمقطع بيبدأ من %s' % _fmt(start_sec)

    if is_yt:
        link = 'https://youtu.be/%s' % own_id
        if start_sec:
            link += '?t=%d' % start_sec
        lines = [head, '', 'نفس الفيديو:', link,
                 '', '(يوتيوب مش بيسمح للسيرفر ينزّل الفيديو، فاللينك هو اللي بيوصلك%s.)' % (
                     ' ويفتح من نفس اللحظة' if start_sec else '')]
        send(chat_id, '\n'.join(lines), kb_main)
        return

    dlog('meta title=%r dur=%s' % (title[:50], dur))
    path = dl_video(url)
    ok = send_video_path(chat_id, path, head, kb_main) if path else False
    if ok:
        if start_sec:
            link = url if re.search(r'[?&#](?:t|start)=', url) else '%s%st=%d' % (
                url, '&' if '?' in url else '?', start_sec)
            send(chat_id, 'نفس اللحظة اللي في اللينك (%s):\n%s' % (_fmt(start_sec), link), kb_main)
        return
    send(chat_id, 'مقدرتش أنزّل الفيديو ده (اللينك مش مقروء أو حجمه أكبر من الحد).', kb_main)

def _fmt(sec):
    sec = int(sec or 0)
    h, m = sec // 3600, (sec % 3600) // 60
    return ('%d:%02d:%02d' % (h, m, sec % 60)) if h else ('%d:%02d' % (m, sec % 60))


# ---------------------------------------------------------------- storage
def db():
    c = sqlite3.connect(DB, timeout=20)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    c = db()
    c.executescript('''
    CREATE TABLE IF NOT EXISTS users(chat_id INTEGER PRIMARY KEY, name TEXT, joined TEXT);
    CREATE TABLE IF NOT EXISTS setting(chat_id INTEGER, key TEXT, value TEXT, PRIMARY KEY(chat_id,key));
    CREATE TABLE IF NOT EXISTS counter(chat_id INTEGER, day TEXT, key TEXT, value INTEGER, PRIMARY KEY(chat_id,day,key));
    CREATE TABLE IF NOT EXISTS sent(chat_id INTEGER, day TEXT, key TEXT, PRIMARY KEY(chat_id,day,key));
    CREATE TABLE IF NOT EXISTS cache(k TEXT PRIMARY KEY, v TEXT);
    ''')
    c.commit()
    c.close()


def today():
    return datetime.date.today().isoformat()


def get_setting(chat_id, key, default=None):
    c = db()
    r = c.execute('SELECT value FROM setting WHERE chat_id=? AND key=?', (chat_id, key)).fetchone()
    c.close()
    return r['value'] if r else default


def set_setting(chat_id, key, value):
    c = db()
    c.execute('INSERT OR REPLACE INTO setting VALUES(?,?,?)', (chat_id, key, str(value)))
    c.commit()
    c.close()


def bump(chat_id, key, n=1):
    c = db()
    c.execute('INSERT INTO counter(chat_id,day,key,value) VALUES(?,?,?,?) ON CONFLICT(chat_id,day,key) DO UPDATE SET value=value+?',
              (chat_id, today(), key, n, n))
    c.commit()
    v = c.execute('SELECT value FROM counter WHERE chat_id=? AND day=? AND key=?', (chat_id, today(), key)).fetchone()['value']
    c.close()
    return v


def get_count(chat_id, key):
    c = db()
    r = c.execute('SELECT value FROM counter WHERE chat_id=? AND day=? AND key=?', (chat_id, today(), key)).fetchone()
    c.close()
    return r['value'] if r else 0


def cache_get(k):
    c = db()
    r = c.execute('SELECT v FROM cache WHERE k=?', (k,)).fetchone()
    c.close()
    return json.loads(r['v']) if r else None


def cache_set(k, v):
    c = db()
    c.execute('INSERT OR REPLACE INTO cache VALUES(?,?)', (k, json.dumps(v, ensure_ascii=False)))
    c.commit()
    c.close()


# ---------------------------------------------------------------- keyboards
def kb(rows):
    return {'inline_keyboard': rows}


def btn(text, data):
    return {'text': text, 'callback_data': data}


MAIN_MENU = {'keyboard': [
    [{'text': '📖 القرآن الكريم'}, {'text': '🔊 الدروس والخُطب'}],
    [{'text': '🌅 أذكار الصباح'}, {'text': '🌙 أذكار المساء'}],
    [{'text': '😴 أذكار النوم'}, {'text': '📿 التسبيح'}],
    [{'text': '📋 ورد اليوم'}, {'text': '⏰ التذكيرات'}],
    [{'text': '🎬 فيديو'}, {'text': '📚 الكتب'}],
    [{'text': '🤖 بوت نفع'}, {'text': 'ℹ️ مساعدة'}],
], 'resize_keyboard': True}


def back_menu():
    return kb([[btn('🏠 القائمة', 'menu')]])


# ---------------------------------------------------------------- azkar
def azkar_text(kind, i):
    a = AZKAR[kind]
    item = a['items'][i]
    icon = {'morning': '🌅', 'evening': '🌙', 'sleep': '😴'}[kind]
    body = '%s %s  (%d/%d)\n\n%s' % (icon, a['title'], i + 1, len(a['items']), item['text'])
    if item.get('count', 1) > 1:
        body += '\n\n🔁 تُقال %d مرات' % item['count']
    return body


def azkar_kb(kind, i):
    a = AZKAR[kind]
    rows = []
    if i + 1 < len(a['items']):
        rows.append([btn('التالي (%d/%d) ➡️' % (i + 2, len(a['items'])), 'azk:%s:%d' % (kind, i + 1))])
    else:
        rows.append([btn('✅ خلصت الأذكار', 'azk:done:%s' % kind)])
    if i > 0:
        rows.append([btn('⬅️ السابق', 'azk:%s:%d' % (kind, i - 1)), btn('🏠 القائمة', 'menu')])
    else:
        rows.append([btn('🏠 القائمة', 'menu')])
    return kb(rows)


def start_azkar(chat_id, kind):
    bump(chat_id, 'azk_' + kind)
    send(chat_id, azkar_text(kind, 0), azkar_kb(kind, 0))


# ---------------------------------------------------------------- tasbih
def tasbih_view(chat_id):
    n = get_count(chat_id, 'tasbih')
    goal = int(get_setting(chat_id, 'tasbih_goal', TASBIH_GOAL))
    pct = min(100, int(n * 100 / goal)) if goal else 0
    bar = '▓' * int(pct / 10) + '░' * (10 - int(pct / 10))
    txt = '📿 التسبيح\n\nالنهارده: %d\nالهدف: %d\n%s %d%%\n\nاضغط الزرار وعدّ.' % (n, goal, bar, pct)
    return txt, kb([[btn('📿 سبّح', 'tsb:+1')], [btn('🔄 تصفير', 'tsb:reset'), btn('🏠 القائمة', 'menu')]])


# ---------------------------------------------------------------- wird
def wird_state(chat_id):
    """(عدد اللي خلص، الإجمالي، أسماء الباقي)."""
    items = []
    for k, label in WIRD_ITEMS:
        if k == 'tasbih':
            ok = get_count(chat_id, 'tasbih') >= int(get_setting(chat_id, 'tasbih_goal', TASBIH_GOAL))
        elif k == 'quran':
            ok = get_count(chat_id, 'quran_pages') >= 10 or get_count(chat_id, 'wird_quran') > 0
        elif k == 'lesson':
            ok = get_count(chat_id, 'lessons') >= 2 or get_count(chat_id, 'wird_lesson') > 0
        else:
            ok = get_count(chat_id, 'wird_' + k) > 0
        items.append((k, label, ok))
    left = [label for k, label, ok in items if not ok]
    return sum(1 for k, label, ok in items if ok), len(items), left, items


def wird_view(chat_id):
    n_done, total, left, items = wird_state(chat_id)
    lines = ['📋 ورد اليوم', 'التقدّم: %s من %s' % (_ar_num(n_done), _ar_num(total)), '']
    rows = []
    for k, label, ok in items:
        lines.append(('✅ ' if ok else '⬜️ ') + label)
        if k != 'tasbih':
            rows.append([btn(('↩️ إلغاء %s' if ok else '✅ %s') % label, 'wird:do:%s' % k)])
    lines.append('')
    if left:
        lines.append('الباقي: ' + '، '.join(left))
    else:
        lines.append('خلصت وردك النهارده 🌿')
    rows.append([btn('🔄 تحديث', 'wird:show'), btn('🏠 القائمة', 'menu')])
    return '\n'.join(lines), kb(rows)


# ---------------------------------------------------------------- quran
def reciter_list(page=0, filt=None):
    items = RECITERS
    if filt:
        f = filt.strip()
        items = [r for r in items if f in r['name']]
    per = 8
    chunk = items[page * per:(page + 1) * per]
    rows = [[btn(r['name'], 'q:r:%d' % RECITERS.index(r))] for r in chunk]
    nav = []
    if page > 0:
        nav.append(btn('⬅️', 'q:rp:%d' % (page - 1)))
    nav.append(btn('%s/%s' % (_ar_num(page + 1), _ar_num(max(1, (len(items) + per - 1) // per))), 'noop'))
    if (page + 1) * per < len(items):
        nav.append(btn('➡️', 'q:rp:%d' % (page + 1)))
    rows.append(nav)
    rows.append([btn('🔍 ابحث باسم القارئ', 'q:find')])
    rows.append([btn('🏠 القائمة', 'menu')])
    head = '📖 القرآن الكريم — اختار القارئ (%d قارئ)\n' % len(items)
    if filt:
        head += '(بحث: %s)\n' % filt
    return head, kb(rows)


def surah_list(ridx, page=0):
    per = 10
    chunk = SURAHS[page * per:(page + 1) * per]
    rows = []
    for s in chunk:
        rows.append([btn('%d. %s' % (s['n'], s['name']), 'q:s:%d:%d' % (ridx, s['n']))])
    nav = []
    if page > 0:
        nav.append(btn('⬅️', 'q:sp:%d:%d' % (ridx, page - 1)))
    nav.append(btn('%s/%s' % (_ar_num(page + 1), _ar_num(12)), 'noop'))
    if (page + 1) * per < len(SURAHS):
        nav.append(btn('➡️', 'q:sp:%d:%d' % (ridx, page + 1)))
    rows.append(nav)
    rows.append([btn('🔙 القراء', 'q:list'), btn('🏠 القائمة', 'menu')])
    return 'اختار السورة:', kb(rows)


# ---------------------------------------------------------------- books
try:
    BOOKS = json.load(open(os.path.join(DATA, 'books.json'), encoding='utf-8'))
except Exception:
    BOOKS = []


def _book_title(t):
    t = t or ''
    t = re.sub(r'(?i)\bpdf\b', ' ', t)
    t = t.replace('اقرا اونلاين', ' ').replace('اقرأ اونلاين', ' ').replace('تحميل', ' ')
    t = re.sub(r'^\s*\d+\s*كتاب', ' ', t)
    t = re.sub(r'\s{2,}', ' ', t)
    return t.strip(' -_.|')


def books_list(page=0):
    per = 6
    chunk = BOOKS[page * per:(page + 1) * per]
    rows = []
    for b in chunk:
        label = '%s (%s م.ب)' % (_book_title(b.get('t'))[:38], _ar_num(int(round(b.get('mb') or 0))))
        rows.append([btn(label, 'bk:o:%d' % BOOKS.index(b))])
    nav = []
    if page > 0:
        nav.append(btn('⬅️', 'bk:l:%d' % (page - 1)))
    nav.append(btn('%s/%s' % (_ar_num(page + 1), _ar_num(max(1, (len(BOOKS) + per - 1) // per))), 'noop'))
    if (page + 1) * per < len(BOOKS):
        nav.append(btn('➡️', 'bk:l:%d' % (page + 1)))
    rows.append(nav)
    rows.append([btn('🔍 ابحث عن كتاب', 'bk:s')])
    rows.append([btn('🏠 القائمة', 'menu')])
    return '📚 المكتبة\nعدد الكتب: %s — اختار الكتاب:' % _ar_num(len(BOOKS)), kb(rows)


def books_search(chat_id, q):
    qq = _ar_norm(q)
    if not qq:
        send(chat_id, 'اكتب حاجة أدور عليها.', back_menu())
        return
    scored = []
    for i, b in enumerate(BOOKS):
        t = _ar_norm(_book_title(b.get('t')))
        if not t:
            continue
        if qq in t:
            scored.append((100 - len(t) // 40, i))
        else:
            qt = set(qq.split())
            if qt and qt <= set(t.split()):
                scored.append((70, i))
    scored.sort(reverse=True)
    hits = scored[:8]
    if not hits:
        send(chat_id, 'ملقتش كتاب بالاسم «%s».\nجرّب كلمة من اسم الكتاب، أو اتفرج على القائمة.' % q,
             kb([[btn('📚 كل الكتب', 'bk:l:0')], [btn('🏠 القائمة', 'menu')]]))
        return
    rows = [[btn('%s (%s م.ب)' % (_book_title(BOOKS[i].get('t'))[:38],
                                  _ar_num(int(round(BOOKS[i].get('mb') or 0)))), 'bk:o:%d' % i)]
            for sc, i in hits]
    rows.append([btn('📚 كل الكتب', 'bk:l:0'), btn('🏠 القائمة', 'menu')])
    send(chat_id, '🔍 «%s» — %s نتيجة:' % (q, _ar_num(len(hits))), kb(rows))


def book_send(chat_id, idx):
    b = BOOKS[idx]
    title = _book_title(b.get('t'))[:100]
    url = 'https://archive.org/download/%s/%s' % (b['id'], urllib.parse.quote(b['f']))
    mb = b.get('mb') or 0
    send(chat_id, '⏳ بجيب الكتاب...')
    if mb <= 20:
        r = api('sendDocument', chat_id=chat_id, document=url, caption='📚 %s' % title)
        if r.get('ok'):
            return
    if mb <= 45:
        try:
            d = os.path.join(tempfile.gettempdir(), 'mizan_book')
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, 'book.pdf')
            download(url, path)
            if os.path.getsize(path) <= 45 * 1024 * 1024:
                with open(path, 'rb') as f:
                    content = f.read()
                r = api('sendDocument',
                        files={'document': (title[:40] + '.pdf', content, 'application/pdf')},
                        chat_id=chat_id, caption='📚 %s' % title)
                try:
                    os.remove(path)
                except Exception:
                    pass
                if r.get('ok'):
                    return
        except Exception:
            pass
    send(chat_id, '📚 %s\nالكتاب أكبر من الحد، ده اللينك:' % title,
         kb([[btn('🏠 القائمة', 'menu')]]))
    api('sendMessage', chat_id=chat_id, text=url, disable_web_page_preview=False)


# ---------------------------------------------------------------- lessons
def fq_playlists(sid):
    """كل سلاسل الشيخ من فقيه (مع كاش)."""
    key = 'fqp2:%d' % sid
    v = cache_get(key)
    if v is not None:
        return v
    out = []
    page = 1
    total = 1
    while page <= total and page <= 30:
        d = fq_get('/playlists?speaker_id=%d&per_page=100&page=%d' % (sid, page))
        if not d:
            break
        for it in d.get('data') or []:
            n = it.get('media_count') or it.get('media_count_total') or 0
            try:
                n = int(n)
            except Exception:
                n = 0
            out.append({'id': it['id'], 'title': it.get('title') or '', 'n': n})
        pg = d.get('pagination') or {}
        try:
            total = int(pg.get('total_pages') or 1)
        except Exception:
            total = 1
        if not pg.get('next_page'):
            break
        page = int(pg['next_page'])
    if out:
        cache_set(key, out)
    return out


def fq_media(pid):
    """حلقات السلسلة من فقيه: اسم + لينك صوت شغال (مع كاش)."""
    key = 'fqm2:%d' % pid
    v = cache_get(key)
    if v is not None:
        return v
    out = []
    page = 1
    total = 1
    while page <= total and page <= 30:
        d = fq_get('/media?playlist_id=%d&per_page=100&page=%d' % (pid, page))
        if not d:
            break
        for it in d.get('data') or []:
            u = it.get('audio_url')
            if not u:
                continue
            out.append({'t': it.get('title') or '', 'u': u, 'd': it.get('duration') or 0})
        pg = d.get('pagination') or {}
        try:
            total = int(pg.get('total_pages') or 1)
        except Exception:
            total = 1
        if not pg.get('next_page'):
            break
        page = int(pg['next_page'])
    if out:
        cache_set(key, out)
    return out


def sheikh_list(page=0):
    per = 8
    chunk = SHEIKHS[page * per:(page + 1) * per]
    rows = [[btn(n[:60], 'l:s:%d' % SHEIKHS.index(n))] for n in chunk]
    nav = []
    if page > 0:
        nav.append(btn('⬅️', 'l:lp:%d' % (page - 1)))
    nav.append(btn('%s/%s' % (_ar_num(page + 1), _ar_num(max(1, (len(SHEIKHS) + per - 1) // per))), 'noop'))
    if (page + 1) * per < len(SHEIKHS):
        nav.append(btn('➡️', 'l:lp:%d' % (page + 1)))
    rows.append(nav)
    rows.append([btn('🔍 ابحث عن شيخ', 'l:search')])
    rows.append([btn('🏠 القائمة', 'menu')])
    return '🔊 الدروس والخُطب\nعدد المشايخ: %s — اختار الشيخ:' % _ar_num(len(SHEIKHS)), kb(rows)


def sheikh_list_old():
    rows = [[btn(n, 'l:s:%d' % i)] for i, n in enumerate(SHEIKHS)]
    rows.append([btn('🔍 ابحث عن شيخ أو سلسلة', 'l:search')])
    rows.append([btn('🏠 القائمة', 'menu')])
    return '🔊 الدروس والخُطب\nاختار الشيخ:', kb(rows)


AR_DIGITS = str.maketrans('0123456789', '٠١٢٣٤٥٦٧٨٩')


def _ar_num(x):
    """أرقام عربية-هندية."""
    return str(x).translate(AR_DIGITS)


def _ep_name(fname, series_title, idx):
    """اسم الحلقة: اسم الملف لو عربي، وإلا «الحلقة ٣ - عنوان السلسلة»."""
    nm = re.sub(r'\.mp3$', '', fname.split('/')[-1])
    nm = re.sub(r'[_]+', ' ', nm).strip()
    nm = re.sub(r'\s+', ' ', nm)
    if re.search(r'[A-Za-z]', nm) and re.search(r'[\u0600-\u06FF]', nm):
        i = re.search(r'[\u0600-\u06FF]', nm).start()
        cut = nm[i:].strip(' -_.')
        if len(re.findall(r'[\u0600-\u06FF]', cut)) >= 4:
            nm = cut
    if re.search(r'[\u0600-\u06FF]', nm) and not re.fullmatch(r'[\d\s\-_.]*', nm):
        return nm
    return 'الحلقة %s - %s' % (_ar_num(idx + 1), (series_title or '')[:40])


def series_list(si, page=0):
    name = SHEIKHS[si]
    if name in FQ_BY_NAME:
        items = fq_playlists(FQ_BY_NAME[name]['id'])
        if items:
            per = 8
            chunk = items[page * per:(page + 1) * per]
            rows = []
            for x in chunk:
                t = (x['title'] or '')[:50] + ('…' if len(x['title'] or '') > 50 else '')
                if x.get('n'):
                    t += ' (%s)' % _ar_num(x['n'])
                rows.append([btn(t, 'l:i:%d:%d' % (si, items.index(x)))])
            nav = []
            if page > 0:
                nav.append(btn('⬅️', 'l:sp:%d:%d' % (si, page - 1)))
            nav.append(btn('%s/%s' % (_ar_num(page + 1), _ar_num(max(1, (len(items) + per - 1) // per))), 'noop'))
            if (page + 1) * per < len(items):
                nav.append(btn('➡️', 'l:sp:%d:%d' % (si, page + 1)))
            rows.append(nav)
            rows.append([btn('🔙 المشايخ', 'l:list'), btn('🏠 القائمة', 'menu')])
            return '🔊 %s\nعدد السلاسل: %s — اختار السلسلة:' % (name, _ar_num(len(items))), kb(rows)
    items = LESSONS.get(name, [])
    per = 6
    chunk = items[page * per:(page + 1) * per]
    rows = []
    for x in chunk:
        t = x['title']
        t = t[:55] + ('…' if len(t) > 55 else '')
        if x.get('n'):
            t += ' (%s)' % _ar_num(x['n'])
        rows.append([btn(t, 'l:i:%d:%d' % (si, items.index(x)))])
    nav = []
    if page > 0:
        nav.append(btn('⬅️', 'l:sp:%d:%d' % (si, page - 1)))
    nav.append(btn('%s/%s' % (_ar_num(page + 1), _ar_num(max(1, (len(items) + per - 1) // per))), 'noop'))
    if (page + 1) * per < len(items):
        nav.append(btn('➡️', 'l:sp:%d:%d' % (si, page + 1)))
    rows.append(nav)
    rows.append([btn('🔙 المشايخ', 'l:list'), btn('🏠 القائمة', 'menu')])
    return '🔊 %s\nاختار السلسلة أو مجموعة الدروس:' % SHEIKHS[si], kb(rows)


def series_files(si, ii):
    ident = LESSONS[SHEIKHS[si]][ii]['id']
    key = 'files:' + ident
    files = cache_get(key)
    if files is None:
        try:
            with urllib.request.urlopen('https://archive.org/metadata/' + ident, timeout=40) as r:
                meta = json.loads(r.read().decode('utf-8'))
            files = [f['name'] for f in meta.get('files', []) if f.get('name', '').lower().endswith('.mp3')]
            files.sort()
        except Exception as e:
            print('[archive error]', e)
            files = []
        cache_set(key, files)
    return files


def files_view(si, ii, page=0):
    name = SHEIKHS[si]
    if name in FQ_BY_NAME:
        pls = fq_playlists(FQ_BY_NAME[name]['id'])
        if ii < len(pls):
            pl = pls[ii]
            eps = fq_media(pl['id'])
            if eps:
                per = 8
                chunk = eps[page * per:(page + 1) * per]
                rows = []
                for x in chunk:
                    t = (x['t'] or '')[:52] + ('…' if len(x['t'] or '') > 52 else '')
                    rows.append([btn(t, 'l:p:%d:%d:%d' % (si, ii, eps.index(x)))])
                nav = []
                if page > 0:
                    nav.append(btn('⬅️', 'l:fp:%d:%d:%d' % (si, ii, page - 1)))
                nav.append(btn('%s/%s' % (_ar_num(page + 1), _ar_num((len(eps) + per - 1) // per)), 'noop'))
                if (page + 1) * per < len(eps):
                    nav.append(btn('➡️', 'l:fp:%d:%d:%d' % (si, ii, page + 1)))
                rows.append(nav)
                rows.append([btn('🔙 السلاسل', 'l:s:%d' % si), btn('🏠 القائمة', 'menu')])
                return '🔊 %s\nعدد الحلقات: %s' % ((pl['title'] or '')[:70], _ar_num(len(eps))), kb(rows)
    files = series_files(si, ii)
    if not files:
        return 'مفيش ملفات صوتية في السلسلة دي.', kb([[btn('🔙 رجوع', 'l:s:%d' % si)], [btn('🏠 القائمة', 'menu')]])
    per = 8
    chunk = files[page * per:(page + 1) * per]
    rows = []
    stitle = LESSONS[SHEIKHS[si]][ii]['title']
    for f in chunk:
        nm = _ep_name(f, stitle, files.index(f))
        rows.append([btn(nm[:52] + ('…' if len(nm) > 52 else ''), 'l:p:%d:%d:%d' % (si, ii, files.index(f)))])
    nav = []
    if page > 0:
        nav.append(btn('⬅️', 'l:fp:%d:%d:%d' % (si, ii, page - 1)))
    nav.append(btn('%s/%s' % (_ar_num(page + 1), _ar_num((len(files) + per - 1) // per)), 'noop'))
    if (page + 1) * per < len(files):
        nav.append(btn('➡️', 'l:fp:%d:%d:%d' % (si, ii, page + 1)))
    rows.append(nav)
    rows.append([btn('🔙 السلاسل', 'l:s:%d' % si), btn('🏠 القائمة', 'menu')])
    return '🔊 %s\nعدد الحلقات: %s' % (LESSONS[SHEIKHS[si]][ii]['title'][:70], _ar_num(len(files))), kb(rows)


def play_file(chat_id, si, ii, fi):
    name = SHEIKHS[si]
    if name in FQ_BY_NAME:
        pls = fq_playlists(FQ_BY_NAME[name]['id'])
        if ii < len(pls):
            eps = fq_media(pls[ii]['id'])
            if fi < len(eps):
                e = eps[fi]
                deliver_audio(chat_id, e['u'], (e['t'] or '')[:80], name,
                              '🔊 %s\n%s' % (name, (e['t'] or '')[:80]))
                bump(chat_id, 'lessons')
                return
    files = series_files(si, ii)
    if fi >= len(files):
        send(chat_id, 'الملف مش موجود.')
        return
    name = files[fi]
    ident = LESSONS[SHEIKHS[si]][ii]['id']
    url = 'https://archive.org/download/%s/%s' % (ident, urllib.parse.quote(name))
    title = _ep_name(name, LESSONS[SHEIKHS[si]][ii]['title'], fi)
    deliver_audio(chat_id, url, title, SHEIKHS[si], '🔊 %s\n%s' % (SHEIKHS[si], title))
    bump(chat_id, 'lessons')


# ---------------------------------------------------------------- reminders
def rem_view(chat_id):
    lines = ['⏰ التذكيرات\n']
    rows = []
    for k, label in REM_KINDS:
        on = get_setting(chat_id, 'rem_' + k + '_on', '1') == '1'
        t = get_setting(chat_id, 'rem_' + k, REM_DEFAULT[k])
        lines.append('%s %s — %s' % ('🟢' if on else '⚪️', label, t))
        rows.append([btn(('🔔 %s' if on else '🔕 %s') % label, 'rem:toggle:%s' % k),
                     btn('⏱ %s' % t, 'rem:set:%s' % k)])
    lines.append('\nالتوقيت بتوقيت جهازك. اضغط على الوقت تغيّره.')
    rows.append([btn('🏠 القائمة', 'menu')])
    return '\n'.join(lines), kb(rows)


def parse_time(t):
    t = t.strip().translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))
    t = t.replace('٫', ':').replace('.', ':')
    m = re.match(r'^(\d{1,2})\s*[: ]\s*(\d{2})', t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h < 24 and 0 <= mi < 60:
            return '%02d:%02d' % (h, mi)
    return None


# ---------------------------------------------------------------- handlers
def state_get(chat_id):
    raw = get_setting(chat_id, 'state')
    return json.loads(raw) if raw else None


def state_set(chat_id, val):
    set_setting(chat_id, 'state', json.dumps(val, ensure_ascii=False))


def state_clear(chat_id):
    c = db()
    c.execute("DELETE FROM setting WHERE chat_id=? AND key='state'", (chat_id,))
    c.commit()
    c.close()


STOP_NAMES = {'شيخ', 'د', 'دكتور', 'فضيله', 'فضيلة', 'الشیخ', 'الشيخ', 'المهندس', 'مهندس'}


def _ar_norm(t):
    """توحيد الحروف العربية: همزات، تاء مربوطة، ياء، تشكيل، تطويل، و«ال» في الأول."""
    t = (t or '').strip()
    t = re.sub(r'[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]', '', t)
    t = (t.replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا').replace('ٱ', 'ا')
          .replace('ى', 'ي').replace('ئ', 'ي').replace('ؤ', 'و').replace('ة', 'ه'))
    t = re.sub(r'[^\w\s]', ' ', t)
    parts = []
    for w in re.split(r'\s+', t):
        if not w:
            continue
        if w.startswith('ال') and len(w) > 3:
            w = w[2:]
        if w in STOP_NAMES:
            continue
        parts.append(w)
    return ' '.join(parts)


def _sheikh_rank(name, q):
    """قد إيه الاسم ده قريب من اللي المستخدم كتبه (١٠٠ = مطابق تمامًا)."""
    n, qq = _ar_norm(name), _ar_norm(q)
    if not qq or not n:
        return 0
    if n == qq:
        return 100
    if n.startswith(qq) or qq.startswith(n):
        return 88
    if qq in n:
        return 80
    nt, qt = set(n.split()), set(qq.split())
    if qt and qt <= nt:
        return 76
    common = qt & nt
    if common:
        return 60 + int(10 * len(common) / max(len(qt), 1))
    if any(t in n for t in qt):
        return 55
    import difflib
    r = difflib.SequenceMatcher(None, n, qq).ratio()
    return int(r * 50) if r >= 0.6 else 0


def search_sheikh(chat_id, q):
    """بحث عن شيخ بالاسم: مطابقة عربية مرنة الأول، وبعدها أرشيف الإنترنت لو مفيش."""
    q = (q or '').strip()
    ranked = sorted(((_sheikh_rank(n, q), i) for i, n in enumerate(SHEIKHS) if not n.startswith('بحث: ')), reverse=True)
    hits = [(s, i) for s, i in ranked if s >= 50][:8]
    if hits:
        rows = [[btn(SHEIKHS[i], 'l:s:%d' % i)] for s, i in hits]
        rows.append([btn('🏠 القائمة', 'menu')])
        head = '🔍 «%s» — ده اللي عندي:' % q if len(hits) == 1 else '🔍 «%s» — أقرب %d:' % (q, len(hits))
        send(chat_id, head, kb(rows))
        return
    close = [(s, i) for s, i in ranked if s > 0][:3] or [(0, i) for i in range(min(4, len(ranked)))]
    tail = ('\n\nأقرب الأسماء اللي عندي: ' + '، '.join(SHEIKHS[i] for s, i in close)) if close else ''
    try:
        params = [('q', 'title:("%s") AND mediatype:audio' % q), ('fl[]', 'identifier'), ('fl[]', 'title'),
                  ('fl[]', 'downloads'), ('rows', '12'), ('output', 'json'), ('sort[]', 'downloads desc')]
        with urllib.request.urlopen('https://archive.org/advancedsearch.php?' + urllib.parse.urlencode(params), timeout=40) as r:
            docs = json.loads(r.read().decode('utf-8'))['response']['docs']
    except Exception as e:
        rows = [[btn(SHEIKHS[i], 'l:s:%d' % i)] for s, i in close]
        rows.append([btn('🔊 قايمة المشايخ', 'l:list')])
        rows.append([btn('🏠 القائمة', 'menu')])
        send(chat_id, 'ملقتش شيخ بالاسم «%s».%s' % (q, tail), kb(rows))
        return
    if not docs:
        rows = [[btn(SHEIKHS[i], 'l:s:%d' % i)] for s, i in close]
        rows.append([btn('🔊 قايمة المشايخ', 'l:list')])
        rows.append([btn('🏠 القائمة', 'menu')])
        send(chat_id, 'ملقتش شيخ بالاسم «%s».%s' % (q, tail), kb(rows))
        return
    key = 'بحث: ' + q
    LESSONS[key] = [{'id': d['identifier'], 'title': d.get('title', ''), 'n': 0, 'dl': d.get('downloads', 0)} for d in docs]
    if key not in SHEIKHS:
        SHEIKHS.append(key)
    si = SHEIKHS.index(key)
    txt, k = series_list(si, 0)
    send(chat_id, '🔍 نتيجة البحث عن: %s%s\n%s' % (q, tail, txt), k)


def main_menu(chat_id, name=None):
    hello = 'أهلاً بيك%s في بوت ميزان يومك 🌿\n\n' % (' يا ' + name if name else '')
    send(chat_id, hello + 'اختار من القائمة تحت 👇', MAIN_MENU)


def handle_text(chat_id, text, name=''):
    st = state_get(chat_id)
    state_clear(chat_id)
    t = text.strip()
    if t.startswith('/start') or t.startswith('/menu'):
        main_menu(chat_id, name)
        return
    if t.startswith('/help') or 'مساعدة' in t:
        send(chat_id, 'اكتب /start ترجع للقائمة.\n\n• القرآن: اختار القارئ بعدين السورة، والصوت بييجي جوه تليجرام.\n• الدروس: اختار الشيخ بعدين السلسلة بعدين الحلقة.\n• التسبيح: اضغط الزرار وعدّ.\n• التذكيرات: حدد وقت لكل حاجة.\n\nابعتلي أي لينك فيسبوك أو يوتيوب وأنا أنزّله وأبعتهولك ملف هنا.', back_menu())
        return
    if 'http://' in t or 'https://' in t:
        handle_link(chat_id, t)
        return
    if st and st[0] == 'await_time':
        v = parse_time(t)
        if not v:
            send(chat_id, 'الوقت مش واضح. ابعته كده: 05:30')
            state_set(chat_id, st)
            return
        set_setting(chat_id, 'rem_' + st[1], v)
        set_setting(chat_id, 'rem_' + st[1] + '_on', '1')
        txt, k = rem_view(chat_id)
        send(chat_id, 'تم ✅\n\n' + txt, k)
        return
    if st and st[0] == 'await_reciter':
        head, k = reciter_list(0, t)
        send(chat_id, head, k)
        return
    if st and st[0] == 'await_sheikh':
        search_sheikh(chat_id, t)
        return
    if st and st[0] == 'await_book':
        books_search(chat_id, t)
        return
    if 'نفع' in t:
        send(chat_id, '🤖 بوت نفع — بوت خارجي بيلاقي الدرس الكامل من أي مقطع.\n'
                      'اضغط الزرار وابعتله لينك المقطع وهو هيرجّعلك الدرس.',
             kb([[{'text': 'افتح بوت نفع', 'url': 'https://t.me/NafaaMuslimsBot'}],
                 [btn('🏠 القائمة', 'menu')]]))
        return
    if t in ('📚 الكتب', 'الكتب', 'المكتبة', 'كتب'):
        txt, k = books_list(0)
        send(chat_id, txt, k)
        return
    if t in ('السلام عليكم', 'سلام عليكم', 'ازيك', 'إزيك', 'صباح الخير', 'مساء الخير', 'ها', 'تمام'):
        send(chat_id, 'وعليكم السلام 🌿 اختار من القائمة، أو اكتب اسم شيخ وأنا أدور عليه.', MAIN_MENU)
        return
    if t.startswith('/'):
        main_menu(chat_id, name)
        return

    if 'القرآن' in t:
        head, k = reciter_list(0)
        send(chat_id, head, k)
    elif 'الدروس' in t or 'الخطب' in t or 'الخُطب' in t:
        txt, k = sheikh_list()
        send(chat_id, txt, k)
    elif 'الصباح' in t:
        start_azkar(chat_id, 'morning')
    elif 'المساء' in t:
        start_azkar(chat_id, 'evening')
    elif 'النوم' in t:
        start_azkar(chat_id, 'sleep')
    elif 'التسبيح' in t:
        txt, k = tasbih_view(chat_id)
        send(chat_id, txt, k)
    elif 'ورد' in t:
        txt, k = wird_view(chat_id)
        send(chat_id, txt, k)
    elif 'تذكير' in t:
        txt, k = rem_view(chat_id)
        send(chat_id, txt, k)
    elif 'فيديو' in t:
        rows = [[btn(n, 'v:%d' % i)] for i, n in enumerate(SHEIKHS)]
        send(chat_id, '🎬 دروس فيديو\nاختار الشيخ:', kb(rows + [[btn('🏠 القائمة', 'menu')]]))
    else:
        if len(t) >= 3:
            search_sheikh(chat_id, t)
        else:
            send(chat_id, 'مش فاهم. اختار من القائمة تحت، أو اكتب اسم شيخ وأنا أدور عليه.', MAIN_MENU)


def handle_callback(cb):
    chat_id = cb['message']['chat']['id']
    msg_id = cb['message']['message_id']
    data = cb.get('data', '')
    api('answerCallbackQuery', callback_query_id=cb['id'])
    if data == 'menu':
        main_menu(chat_id)
        return
    if data == 'noop':
        return
    if data.startswith('au:'):
        upload_pending(chat_id, data.split(':')[1])
        return
    if data.startswith('azk:'):
        _, kind, i = data.split(':')
        if kind == 'done':
            kk = 'wird_' + i
            if not get_count(chat_id, kk):
                bump(chat_id, kk)
            edit(chat_id, msg_id, '✅ تم بحمد الله. اتسجل في ورد اليوم كمان.', back_menu())
            return
        i = int(i)
        edit(chat_id, msg_id, azkar_text(kind, i), azkar_kb(kind, i))
        return
    if data.startswith('tsb:'):
        act = data.split(':')[1]
        if act == '+1':
            n = bump(chat_id, 'tasbih')
            if n == 33:
                send(chat_id, '٣٣ ✅')
            if n == 100:
                send(chat_id, '١٠٠ ✅')
        else:
            c = db()
            c.execute('DELETE FROM counter WHERE chat_id=? AND day=? AND key=?', (chat_id, today(), 'tasbih'))
            c.commit()
            c.close()
        txt, k = tasbih_view(chat_id)
        edit(chat_id, msg_id, txt, k)
        return
    if data.startswith('wird:'):
        parts = data.split(':')
        if parts[1] == 'do':
            kk = 'wird_' + parts[2]
            if get_count(chat_id, kk):
                c = db()
                c.execute('DELETE FROM counter WHERE chat_id=? AND day=? AND key=?', (chat_id, today(), kk))
                c.commit()
                c.close()
            else:
                bump(chat_id, kk)
        txt, k = wird_view(chat_id)
        edit(chat_id, msg_id, txt, k)
        return
    if data.startswith('q:'):
        parts = data.split(':')
        if parts[1] == 'list':
            head, k = reciter_list(0)
            edit(chat_id, msg_id, head, k)
        elif parts[1] == 'find':
            state_set(chat_id, ['await_reciter'])
            edit(chat_id, msg_id, '🔍 اكتب اسم القارئ (مثلاً: المنشاوي):', back_menu())
        elif parts[1] == 'rp':
            head, k = reciter_list(int(parts[2]))
            edit(chat_id, msg_id, head, k)
        elif parts[1] == 'r':
            ridx = int(parts[2])
            r = RECITERS[ridx]
            if len(r['moshaf']) == 1:
                state_set(chat_id, ['reciter_moshaf', ridx, 0])
                txt, k = surah_list(ridx, 0)
                edit(chat_id, msg_id, '📖 %s — %s\n%s' % (r['name'], r['moshaf'][0]['name'], txt), k)
            else:
                rows = [[btn(m['name'], 'q:m:%d:%d' % (ridx, mi))] for mi, m in enumerate(r['moshaf'])]
                rows.append([btn('🔙 القراء', 'q:list')])
                edit(chat_id, msg_id, '📖 %s\nاختار الرواية:' % r['name'], kb(rows))
        elif parts[1] == 'm':
            ridx, mi = int(parts[2]), int(parts[3])
            r = RECITERS[ridx]
            state_set(chat_id, ['reciter_moshaf', ridx, mi])
            txt, k = surah_list(ridx, 0)
            edit(chat_id, msg_id, '📖 %s — %s\n%s' % (r['name'], r['moshaf'][mi]['name'], txt), k)
        elif parts[1] == 'sp':
            ridx, page = int(parts[2]), int(parts[3])
            txt, k = surah_list(ridx, page)
            edit(chat_id, msg_id, txt, k)
        elif parts[1] == 's':
            ridx, sn = int(parts[2]), int(parts[3])
            r = RECITERS[ridx]
            mi = 0
            st = state_get(chat_id)
            if st and st[0] == 'reciter_moshaf' and st[1] == ridx:
                mi = st[2]
            m = r['moshaf'][mi]
            s = SURAHS[sn - 1]
            url = '%s%03d.mp3' % (m['server'], sn)
            deliver_audio(chat_id, url, 'سورة %s' % s['name'], r['name'], '📖 سورة %s — %s\n%s' % (s['name'], r['name'], m['name']))
        return
    if data.startswith('l:'):
        parts = data.split(':')
        if parts[1] == 'list':
            txt, k = sheikh_list()
            edit(chat_id, msg_id, txt, k)
        elif parts[1] == 'lp':
            txt, k = sheikh_list(int(parts[2]))
            edit(chat_id, msg_id, txt, k)
        elif parts[1] == 'search':
            state_set(chat_id, ['await_sheikh'])
            edit(chat_id, msg_id, '🔍 اكتب اسم الشيخ أو اسم السلسلة:', back_menu())
        elif parts[1] == 's':
            si = int(parts[2])
            txt, k = series_list(si, 0)
            edit(chat_id, msg_id, txt, k)
        elif parts[1] == 'sp':
            si, page = int(parts[2]), int(parts[3])
            txt, k = series_list(si, page)
            edit(chat_id, msg_id, txt, k)
        elif parts[1] == 'i':
            si, ii = int(parts[2]), int(parts[3])
            send(chat_id, '⏳ بجيب حلقات السلسلة...')
            txt, k = files_view(si, ii, 0)
            send(chat_id, txt, k)
        elif parts[1] == 'fp':
            si, ii, page = int(parts[2]), int(parts[3]), int(parts[4])
            txt, k = files_view(si, ii, page)
            edit(chat_id, msg_id, txt, k)
        elif parts[1] == 'p':
            si, ii, fi = int(parts[2]), int(parts[3]), int(parts[4])
            play_file(chat_id, si, ii, fi)
        return
    if data.startswith('bk:'):
        p = data.split(':')
        if p[1] == 'l':
            txt, k = books_list(int(p[2]))
            edit(chat_id, msg_id, txt, k)
        elif p[1] == 'o':
            book_send(chat_id, int(p[2]))
        elif p[1] == 's':
            state_set(chat_id, ['await_book'])
            edit(chat_id, msg_id, '🔍 اكتب اسم الكتاب (مثلاً: تفسير القرطبي):', back_menu())
        return
    if data.startswith('v:'):
        si = int(data.split(':')[1])
        name = SHEIKHS[si]
        vs = VIDEOS.get(name, [])
        if not vs:
            send(chat_id, 'مفيش فيديو محفوظ للشيخ ده، بس ده بحث يوتيوب:\nhttps://www.youtube.com/results?search_query=' + urllib.parse.quote(name))
            return
        send(chat_id, '🎬 %s — %s فيديو' % (name, _ar_num(len(vs))))
        for v in vs[:8]:
            api('sendMessage', chat_id=chat_id,
                text='%s\nhttps://youtu.be/%s' % ((v.get('title') or 'فيديو')[:90], v['id']),
                disable_web_page_preview=False)
        return
    if data.startswith('rem:'):
        parts = data.split(':')
        if parts[1] == 'toggle':
            k = parts[2]
            cur = get_setting(chat_id, 'rem_' + k + '_on', '1')
            set_setting(chat_id, 'rem_' + k + '_on', '0' if cur == '1' else '1')
        elif parts[1] == 'set':
            k = parts[2]
            state_set(chat_id, ['await_time', k])
            edit(chat_id, msg_id, '⏱ ابعتلي وقت %s كده: 05:30' % dict(REM_KINDS)[k], back_menu())
            return
        txt, k = rem_view(chat_id)
        edit(chat_id, msg_id, txt, k)
        return


# ---------------------------------------------------------------- scheduler
def _mins(hhmm):
    try:
        h, m = hhmm.split(':')
        return int(h) * 60 + int(m)
    except Exception:
        return -1


def scheduler():
    while True:
        try:
            now_dt = datetime.datetime.now()
            now = now_dt.strftime('%H:%M')
            now_m = now_dt.hour * 60 + now_dt.minute
            c = db()
            users = [r['chat_id'] for r in c.execute('SELECT chat_id FROM users')]
            c.close()
            for ch in users:
                for kind, label in REM_KINDS:
                    if get_setting(ch, 'rem_' + kind + '_on', '1') != '1':
                        continue
                    target = _mins(get_setting(ch, 'rem_' + kind, REM_DEFAULT[kind]))
                    if target < 0:
                        continue
                    # بيتبعت في وقته، أو متأخر لو البوت كان واقف (لحد ٤٥ دقيقة)
                    if not (0 <= now_m - target <= 45):
                        continue
                    c = db()
                    r = c.execute('SELECT 1 FROM sent WHERE chat_id=? AND day=? AND key=?', (ch, today(), kind)).fetchone()
                    if r:
                        c.close()
                        continue
                    c.execute('INSERT INTO sent VALUES(?,?,?)', (ch, today(), kind))
                    c.commit()
                    c.close()
                    if kind == 'morning':
                        send(ch, '🌅 وقت أذكار الصباح.', kb([[btn('ابدأ الأذكار', 'azk:morning:0')]]))
                    elif kind == 'evening':
                        send(ch, '🌙 وقت أذكار المساء.', kb([[btn('ابدأ الأذكار', 'azk:evening:0')]]))
                    elif kind == 'wird':
                        t, k = wird_view(ch)
                        send(ch, '📋 تذكير ورد اليوم:\n\n' + t, k)
                    elif kind == 'lesson':
                        send(ch, '🔊 فاضل درس النهارده. اختار شيخك.', kb([[btn('الدروس', 'l:list')]]))
                # تنبيه كل ساعة لحد ما يخلّص ورد اليوم
                try:
                    wtarget = _mins(get_setting(ch, 'rem_wird', REM_DEFAULT['wird']))
                    if wtarget >= 0 and now_dt.hour >= (wtarget // 60) + 1:
                        _n, _t, _left, _items = wird_state(ch)
                        if _left:
                            nk = 'wirdnag%02d' % now_dt.hour
                            c = db()
                            r = c.execute('SELECT 1 FROM sent WHERE chat_id=? AND day=? AND key=?', (ch, today(), nk)).fetchone()
                            if not r:
                                c.execute('INSERT INTO sent VALUES(?,?,?)', (ch, today(), nk))
                                c.commit()
                                send(ch, '⏰ فاضل من وردك: ' + '، '.join(_left),
                                     kb([[btn('📋 وردي', 'wird:show')]]))
                            c.close()
                except Exception:
                    traceback.print_exc()
        except Exception:
            traceback.print_exc()
        time.sleep(30)


# ---------------------------------------------------------------- main loop
def main():
    dlog('start main')
    init_db()
    try:
        me = api('getMe', timeout=15)
        print('شغال باسم: @%s' % (me.get('result', {}).get('username', '?')), flush=True)
    except Exception as e:
        dlog('getMe failed %s' % e)
    dlog('polling')
    threading.Thread(target=scheduler, daemon=True).start()
    deadline = time.time() + int(os.environ.get('MAX_RUN_MINUTES', '0')) * 60 if os.environ.get('MAX_RUN_MINUTES') else None
    offset = int(get_setting(0, 'offset', '0') or 0)
    while True:
        if deadline and time.time() > deadline:
            print('خلصت المدة المسموحة، بقفل بهدوء.', flush=True)
            return
        try:
            _tick = globals().get('_poll_tick', 0) + 1
            globals()['_poll_tick'] = _tick
            if _tick <= 3:
                dlog('poll %d offset=%s' % (_tick, offset))
            r = api('getUpdates', offset=offset, timeout=50, allowed_updates=['message', 'callback_query'])
            if _tick <= 3:
                dlog('poll %d -> ok=%s n=%s %s' % (_tick, r.get('ok'), len(r.get('result') or []), (r.get('description') or '')[:40]))
            if r.get('ok'):
                _now = time.time()
                if _now - globals().get('_last_hb', 0) >= 60:
                    globals()['_last_hb'] = _now
                    dlog('poll ok')
            if not r.get('ok'):
                time.sleep(3)
                continue
            for u in r.get('result', []):
                offset = u['update_id'] + 1
                try:
                    if 'message' in u:
                        m = u['message']
                        ch = m['chat']['id']
                        name = m.get('from', {}).get('first_name', '')
                        c = db()
                        c.execute('INSERT OR IGNORE INTO users VALUES(?,?,?)', (ch, name, datetime.datetime.now().isoformat()))
                        c.commit()
                        c.close()
                        if 'text' in m:
                            dlog('msg %s text %r' % (ch, m['text'][:80]))
                            handle_text(ch, m['text'], name)
                        else:
                            kinds = [k for k in ('photo', 'video', 'voice', 'audio', 'document',
                                                 'sticker', 'animation', 'video_note', 'location',
                                                 'contact', 'poll') if k in m]
                            dlog('msg %s %s' % (ch, ','.join(kinds) or 'other'))
                            send(ch, 'ابعتلي اللينك كنص، أو اسم الدرس أو اسم الشيخ وأنا أدوّرلك.',
                                 kb([[btn('🔊 الدروس والخُطب', 'l:list')], [btn('🏠 القائمة', 'menu')]]))
                    elif 'callback_query' in u:
                        handle_callback(u['callback_query'])
                except Exception:
                    traceback.print_exc()
                # نسجّل إننا خلّصنا الرسالة بعد ما نعالجها، مش قبلها
                set_setting(0, 'offset', offset)
        except Exception:
            traceback.print_exc()
            time.sleep(3)


if __name__ == '__main__':
    main()
