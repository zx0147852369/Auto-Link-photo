# -*- coding: utf-8 -*-
"""
จัดรูปข้อมูลให้พร้อมแสดง ทำที่เซิร์ฟเวอร์

เดิมหน้าเว็บรับข้อมูลดิบไปแล้วประกอบข้อความเอง ทั้งการระบายสีโค้ด
การจัดรูปขนาดไฟล์และเวลา การประกอบป้ายกำกับ และการกรองเรียงรายการ
งานพวกนี้ทำซ้ำทุกครั้งที่มีเหตุการณ์เข้ามา เครื่องของผู้ใช้จึงต้องทำงานตลอด
โดยเฉพาะตอนสแกนระดับลึกที่ส่งเหตุการณ์เข้ามาหลายร้อยครั้ง

ไฟล์นี้ย้ายงานทั้งหมดมาไว้ที่เซิร์ฟเวอร์ หน้าเว็บเหลือหน้าที่แค่เอา
ข้อความที่ได้ไปวางเท่านั้น

ข้อควรระวัง โค้ดและชื่อไฟล์ที่นำมาแสดงเป็นของเว็บปลายทางซึ่งควบคุมไม่ได้
จึงต้องแปลงอักขระพิเศษให้เรียบร้อยก่อนเสมอ แล้วค่อยใส่แท็กของเราเอง
ถ้าทำสลับกันจะกลายเป็นช่องให้สคริปต์แปลกปลอมทำงานในหน้าเว็บ
"""

import html
import re

# ==================================================================
#  จัดรูปตัวเลข
# ==================================================================

def size_text(n):
    """ขนาดไฟล์เป็นข้อความที่คนอ่านเข้าใจ"""
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    if n < 1024:
        return "%d B" % int(n)
    if n < 1048576:
        return "%.0f KB" % (n / 1024)
    if n < 1073741824:
        return "%.2f MB" % (n / 1048576)
    return "%.2f GB" % (n / 1073741824)


def time_text(sec):
    """ความยาวเป็นข้อความ ชั่วโมงแสดงเฉพาะเมื่อมีจริง"""
    try:
        sec = int(float(sec or 0))
    except (TypeError, ValueError):
        return ""
    if sec <= 0:
        return ""
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    if h:
        return "%d:%02d:%02d" % (h, m, s)
    return "%d:%02d" % (m, s)


def count_text(n):
    """ตัวเลขจำนวนนับ คั่นหลักพันให้อ่านง่าย"""
    try:
        return "{:,}".format(int(n or 0))
    except (TypeError, ValueError):
        return "0"


# ==================================================================
#  ระบายสีโค้ด
# ==================================================================

KEYWORDS = frozenset((
    "var let const function return if else for while new class extends "
    "import export default from as async await try catch finally throw "
    "typeof instanceof of in do switch case break continue this null "
    "true false undefined void delete yield static get set super"
).split())

# ลำดับกลุ่มสำคัญ ต้องจับคำอธิบายและข้อความก่อนอย่างอื่นเสมอ
TOKEN = re.compile(
    r"(/\*.*?\*/|//[^\n]*)"                       # คำอธิบายในโค้ด
    r"|(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`)"   # ข้อความ
    r"|(\b\d[\w.]*\b)"                            # ตัวเลข
    r"|([A-Za-z_$][\w$]*)"                        # ชื่อ
    r"|([{}()\[\];:,.=+\-*/<>!?&|%~^]+)",         # เครื่องหมาย
    re.S,
)

CLASS_OF = {1: "tk-c", 2: "tk-s", 3: "tk-n", 5: "tk-p"}


def esc(text):
    """แปลงอักขระพิเศษให้ปลอดภัยก่อนนำไปแสดง"""
    return html.escape("" if text is None else str(text), quote=True)


def paint(text):
    """ใส่สีให้โค้ดหนึ่งช่วง คืน HTML ที่ปลอดภัยแล้ว"""
    if not text:
        return ""
    out = []
    last = 0
    for m in TOKEN.finditer(text):
        if m.start() > last:
            out.append(esc(text[last:m.start()]))
        word = m.group(0)
        if m.group(4):
            if word in KEYWORDS:
                out.append('<span class="tk-k">%s</span>' % esc(word))
            else:
                out.append(esc(word))
        else:
            for idx, cls in CLASS_OF.items():
                if m.group(idx):
                    out.append('<span class="%s">%s</span>' % (cls, esc(word)))
                    break
            else:
                out.append(esc(word))
        last = m.end()
    if last < len(text):
        out.append(esc(text[last:]))
    return "".join(out)


def _spans(row, length):
    """รวมช่วงที่ต้องเน้น แล้วเรียงและตัดส่วนที่ทับกันทิ้ง"""
    raw = []
    hits = row.get("hits")
    if isinstance(hits, (list, tuple)):
        raw.extend(hits)
    one = row.get("hit")
    if isinstance(one, (list, tuple)) and len(one) == 2:
        raw.append(one)

    out = []
    for span in raw:
        if not isinstance(span, (list, tuple)) or len(span) != 2:
            continue
        try:
            a, b = int(span[0]), int(span[1])
        except (TypeError, ValueError):
            continue
        a = max(0, min(length, a))
        b = max(0, min(length, b))
        if b > a:
            out.append((a, b))
    out.sort()
    return out


def code_html(rows):
    """
    ประกอบหน้าต่างโค้ดทั้งก้อน คืน HTML ที่พร้อมวางลงหน้าเว็บ

    บรรทัดเดียวมักดึงรูปหลายใบ จึงเน้นได้หลายช่วงในบรรทัดเดียวกัน
    แถวที่ต่อเนื่องคือส่วนที่หั่นมาจากบรรทัดเดียวกัน จะไม่แสดงเลขบรรทัดซ้ำ
    """
    if not isinstance(rows, (list, tuple)) or not rows:
        return ""

    parts = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        text = "" if row.get("t") is None else str(row["t"])
        body = []
        at = 0
        for a, b in _spans(row, len(text)):
            if a < at:
                continue
            body.append(paint(text[at:a]))
            body.append("<b>%s</b>" % paint(text[a:b]))
            at = b
        body.append(paint(text[at:]))
        line = "".join(body)

        if row.get("ca"):
            line = '<span class="rdcut">…</span>' + line
        if row.get("cb"):
            line += '<span class="rdcut">…</span>'

        if row.get("cont"):
            gut = ('<span class="rdgut cont" title="บรรทัด %s คอลัมน์ %s">⤷</span>'
                   % (esc(row.get("n")), esc(row.get("col") or 1)))
        else:
            gut = '<span class="rdgut">%s</span>' % esc(row.get("n"))

        parts.append('<div class="rdrow%s">%s<span class="rdsrc">%s</span></div>'
                     % (" on" if row.get("on") else "", gut, line))
    return "".join(parts)


def peek_html(peek):
    """เติม HTML สำเร็จรูปลงในผลของ peek_lines แล้วเอาข้อมูลดิบออก

    ข้อมูลดิบไม่ต้องส่งไปให้หน้าเว็บอีก เพราะหน้าเว็บไม่ต้องประกอบเองแล้ว
    ส่งไปด้วยก็เปลืองสายและเปลืองหน่วยความจำของเบราว์เซอร์เปล่า ๆ
    """
    if not isinstance(peek, dict):
        return peek
    out = dict(peek)
    out["html"] = code_html(peek.get("rows"))
    out.pop("rows", None)
    return out


# ==================================================================
#  ป้ายกำกับของรายการวิดีโอ
# ==================================================================

def video_view(v):
    """เติมข้อความที่พร้อมแสดงลงในวิดีโอหนึ่งรายการ"""
    if not isinstance(v, dict):
        return v
    out = dict(v)
    out["size_text"] = size_text(v.get("size"))
    out["time_text"] = time_text(v.get("duration"))
    out["seg_text"] = ("%s ชิ้น" % count_text(v.get("segments"))
                       if v.get("segments") else "")

    head = v.get("resolution") or v.get("ext") or "วิดีโอ"
    out["head_text"] = str(head)

    bits = []
    if out["time_text"]:
        bits.append(out["time_text"])
    if out["size_text"]:
        bits.append(out["size_text"])
    if out["seg_text"]:
        bits.append(out["seg_text"])
    if v.get("from_net"):
        bits.append("ดักได้จากชั้นเครือข่าย")
    out["meta_text"] = " · ".join(bits)

    tags = []
    if v.get("drm"):
        tags.append({"text": "ถอดรหัสไม่ได้", "kind": "no"})
    elif v.get("encrypted"):
        tags.append({"text": "เข้ารหัสแบบถอดได้", "kind": "lock"})
    hl = v.get("health") or {}
    if hl.get("expired"):
        tags.append({"text": "ลิงก์หมดอายุ", "kind": "no"})
    elif hl.get("proto"):
        tags.append({"text": "ต้องใช้เครื่องมือเฉพาะทาง", "kind": "warn"})
    elif hl.get("mine"):
        tags.append({"text": "ใช้ได้จากเครื่องนี้", "kind": ""})
    elif not hl.get("usable", True):
        tags.append({"text": "ใช้จากที่นี่ไม่ได้", "kind": "no"})
    out["tags"] = tags
    return out


# ==================================================================
#  ป้ายกำกับของตัวเลือกคุณภาพ
# ==================================================================

def quality_view(f):
    """เติมข้อความที่พร้อมแสดงลงในคุณภาพหนึ่งรายการ"""
    if not isinstance(f, dict):
        return f
    out = dict(f)
    chips = []
    fps = f.get("fps") or 0
    try:
        fps = float(fps)
    except (TypeError, ValueError):
        fps = 0
    if fps >= 50:
        chips.append("%dfps" % round(fps))
    if f.get("codec"):
        chips.append(str(f["codec"]))
    if f.get("ext"):
        chips.append(str(f["ext"]).upper())
    if f.get("has_video") and not f.get("has_audio"):
        chips.append("รวมเสียงให้")

    if f.get("has_video"):
        h = f.get("height") or 0
        res = ("%dp" % h) if h else (f.get("note") or f.get("id") or "")
    else:
        res = "เสียง"

    out["chips"] = chips
    out["res_text"] = str(res)
    out["size_text"] = size_text(f.get("size"))
    return out


# ==================================================================
#  รายการรูปภาพ
# ==================================================================

SORTS = ("found", "name", "size", "ext")


def image_view(d):
    """เติมข้อความที่พร้อมแสดงลงในรูปหนึ่งใบ"""
    if not isinstance(d, dict):
        return d
    out = dict(d)
    out["size_text"] = size_text(d.get("size"))
    wh = ""
    if d.get("width") and d.get("height"):
        wh = "%s × %s" % (count_text(d["width"]), count_text(d["height"]))
    out["dim_text"] = wh
    bits = [x for x in (str(d.get("ext") or "").upper(), wh, out["size_text"]) if x]
    out["meta_text"] = " · ".join(bits)
    return out


def pick_images(items, q="", ext="", sort="found", desc=False):
    """
    กรอง เรียง แล้วจัดรูปรายการรูปภาพ

    เดิมงานนี้ทำในเบราว์เซอร์ทุกครั้งที่ผู้ใช้พิมพ์ค้นหาหรือเปลี่ยนตัวกรอง
    รายการหลักพันใบจึงทำให้หน้าเว็บหน่วง ย้ายมาทำที่นี่แทน
    """
    q = str(q or "").strip().lower()
    ext = str(ext or "").strip().lower()
    sort = sort if sort in SORTS else "found"

    got = []
    for i, d in enumerate(items or []):
        if not isinstance(d, dict):
            continue
        if ext and str(d.get("ext") or "").lower() != ext:
            continue
        if q:
            hay = "%s %s" % (d.get("filename") or "", d.get("url") or "")
            if q not in hay.lower():
                continue
        got.append((i, d))

    if sort == "name":
        got.sort(key=lambda p: str(p[1].get("filename") or "").lower())
    elif sort == "size":
        got.sort(key=lambda p: int(p[1].get("size") or 0))
    elif sort == "ext":
        got.sort(key=lambda p: (str(p[1].get("ext") or "").lower(),
                                str(p[1].get("filename") or "").lower()))
    if desc:
        got.reverse()

    out = []
    for i, d in got:
        view = image_view(d)
        view["at"] = i          # ตำแหน่งเดิมในรายการ ใช้อ้างตอนกดเปิดดู
        out.append(view)
    return out


def ext_counts(items):
    """นับจำนวนไฟล์แต่ละชนิด ใช้ทำตัวกรอง"""
    tally = {}
    for d in items or []:
        if isinstance(d, dict):
            e = str(d.get("ext") or "").lower()
            if e:
                tally[e] = tally.get(e, 0) + 1
    return [{"ext": e, "n": n, "text": "%s (%s)" % (e.upper(), count_text(n))}
            for e, n in sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))]


# ==================================================================
#  หน้าต่างโค้ดสดระหว่างค้นหา
# ==================================================================

# แหล่งที่พบ เรียกตามชื่อในโค้ด ให้เห็นว่าลิงก์มาจากส่วนไหนของหน้า
FOUND_IN = {
    "img": "<img src>", "srcset": "srcset", "lazy": "<img data-*>",
    "picture": "<picture>", "meta": "<meta>", "icon": "<link icon>",
    "css": "url()", "css-file": "url()", "script": "<script>", "js-file": "js",
    "json-ld": "json-ld", "noscript": "<noscript>", "data-attr": "data-*",
    "svg": "<svg>", "link": "<a href>", "iframe": "<iframe>", "video": "<video>",
    "audio": "<audio>", "object": "<object>", "embed": "<embed>",
    "input": "<input>", "track": "<track>", "decoded": "ถอดรหัส",
}

_JSON_ESCAPE = re.compile(r"\\+(u00|x)([2-7][0-9a-fA-F])")


def decode_steps(code):
    """ขั้นที่ต้องถอดจากข้อความในโค้ด จนได้ที่อยู่รูปที่เปิดได้จริง
    (ถอดแบบเดียวกับ imagelinks.clean_candidate และ imagelinks.text_hits)"""
    c = str(code or "").strip("\"' ")
    if re.match(r"aHR0c[A-Za-z0-9+/_=-]+$", c):
        return ["base64 → ลิงก์"]
    steps, seen = [], set()
    if re.search(r"\\+/", c):
        steps.append("\\/ → /")
    for m in _JSON_ESCAPE.finditer(c):
        how, k = m.group(1), m.group(2).upper()
        ch = chr(int(k, 16))
        if k not in seen and "!" <= ch <= "~":
            seen.add(k)
            steps.append("\\%s%s → %s" % (how, k, ch))
    if re.match(r"(?i)https?%(?:25)?3A", c):
        steps.append("%3A%2F → :/")
    if "&amp;" in c:
        steps.append("&amp; → &")
    if re.search(r"\{\w*\}", c):
        steps.append("เติมขนาดแทน {…}")
    plain = _JSON_ESCAPE.sub(lambda m: chr(int(m.group(2), 16)), re.sub(r"\\+/", "/", c)).strip("\"' ")
    if plain.startswith("//"):
        steps.append("เติม https:")
    elif plain and not re.match(r"(?i)(https?(:|%)|data:)", plain):
        steps.append("ต่อโดเมน")
    return steps


def _bare(url, most=300):
    """ที่อยู่แบบไม่มี https:// ตัดให้สั้นพอแสดงในบรรทัดเดียว"""
    u = re.sub(r"^https?://", "", str(url or ""))
    return u if len(u) <= most else u[:most - 1] + "…"


# ---- ระบายสีโค้ดแบบโปรแกรมแก้โค้ด แยกตามภาษา
# ตัดคำทั้งบรรทัดก่อนแล้วค่อยใส่ไฮไลต์ตรงลิงก์ สีของคำจึงไม่ขาดตอนตรงขอบไฮไลต์
# บรรทัดที่ได้มาเป็นช่วงที่ตัดมาจากกลางไฟล์ อาจเริ่มกลางแท็กหรือกลางข้อความ
# จึงต้องเดาสถานะตอนเริ่มบรรทัดก่อน (ดู _html_tokens และ _css_start)

_JS_CONTROL = frozenset((
    "if else for while do return break continue switch case default throw "
    "try catch finally import export from await yield").split())
_JS_STORAGE = frozenset((
    "var let const function class extends new this super typeof instanceof "
    "void delete in of async static get set true false null undefined NaN "
    "Infinity").split())

_JS_TOKEN = re.compile(
    r"(?P<c>/\*.*?(?:\*/|$)|//.*)"
    r"|(?P<s>\"(?:[^\"\\]|\\.)*\"?|'(?:[^'\\]|\\.)*'?|`(?:[^`\\]|\\.)*`?)"
    r"|(?P<n>\b(?:0[xX][\da-fA-F]+|\d[\d_]*(?:\.\d+)?(?:[eE][+-]?\d+)?)\b)"
    r"|(?P<w>[A-Za-z_$][\w$]*)"
    r"|(?P<b>[()\[\]{}])",
    re.S)

_JSON_TOKEN = re.compile(
    r"(?P<s>\"(?:[^\"\\]|\\.)*\"?)"
    r"|(?P<n>-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)"
    r"|(?P<k>\b(?:true|false|null)\b)"
    r"|(?P<b>[\[\]{}])",
    re.S)

_CSS_TOKEN = re.compile(
    r"(?P<c>/\*.*?(?:\*/|$))"
    r"|(?P<s>\"(?:[^\"\\]|\\.)*\"?|'(?:[^'\\]|\\.)*'?)"
    r"|(?P<at>@[\w-]+)"
    r"|(?P<imp>!\s*important)"
    r"|(?P<hex>#[\w-]+)"
    r"|(?P<n>-?(?:\d+\.?\d*|\.\d+)(?:%|[a-zA-Z]+\b)?)"
    r"|(?P<w>-{0,2}[A-Za-z_][\w-]*)"
    r"|(?P<b>[{}()\[\]])"
    r"|(?P<p>[:;])"
    r"|(?P<o>[.>+~*,=|^$&])",
    re.S)

_HTML_TEXT = re.compile(
    r"(?P<c><!--.*?(?:-->|$))|(?P<tag></?[A-Za-z][\w:.-]*)|(?P<ent>&#?\w+;)", re.S)
_HTML_TAG = re.compile(
    r"(?P<end>/?>)|(?P<s>\"[^\"]*\"?|'[^']*'?)|(?P<eq>=)|(?P<name>[^\s\"'=<>/]+)", re.S)


def _bracket(ch, depth):
    """วงเล็บคู่เดียวกันสีเดียวกัน วนสามสีตามชั้น"""
    if ch in "([{":
        return "b%d" % (depth % 3), depth + 1
    depth = max(depth - 1, 0)
    return "b%d" % (depth % 3), depth


def _js_tokens(t):
    depth = 0
    for m in _JS_TOKEN.finditer(t):
        g, (a, b), w = m.lastgroup, m.span(), m.group()
        if g == "w":
            prev, nxt = t[:a].rstrip()[-1:], t[b:].lstrip()[:1]
            if prev == ".":
                cls = "f" if nxt == "(" else "v"
            elif w in _JS_CONTROL:
                cls = "k2"
            elif w in _JS_STORAGE:
                cls = "k"
            elif nxt == "(":
                cls = "f"
            elif len(w) > 1 and w.isupper():
                cls = "cn"
            elif w[0].isupper():
                cls = "t"
            else:
                cls = "v"
        elif g == "b":
            cls, depth = _bracket(w, depth)
        else:
            cls = g
        yield a, b, cls


def _json_tokens(t):
    depth = 0
    for m in _JSON_TOKEN.finditer(t):
        g, (a, b) = m.lastgroup, m.span()
        if g == "s":
            cls = "v" if t[b:].lstrip().startswith(":") else "s"
        elif g == "b":
            cls, depth = _bracket(m.group(), depth)
        else:
            cls = g
        yield a, b, cls


def _css_start(t):
    """บรรทัดเริ่มตรงส่วนไหนของ CSS: ตัวเลือก ชื่อคุณสมบัติ หรือค่า"""
    ob, cb = t.find("{"), t.find("}")
    if ob >= 0 and (cb < 0 or ob < cb):
        return "sel"
    co, sc = t.find(":"), t.find(";")
    return "prop" if co >= 0 and (sc < 0 or co < sc) else "val"


def _css_tokens(t):
    st, depth, i = _css_start(t), 0, 0
    while True:
        m = _CSS_TOKEN.search(t, i)
        if not m:
            return
        g, (a, b), x = m.lastgroup, m.span(), m.group()
        i = b
        cls = None
        if g == "w" and x.lower() == "url" and t[b:b + 1] == "(" and st != "sel":
            # url(...) ที่ไม่มีเครื่องหมายคำพูด ทั้งก้อนคือข้อความ
            yield a, b, "f"
            cls, depth = _bracket("(", depth)
            yield b, b + 1, cls
            i = b + 1
            if t[i:i + 1] not in ("'", '"'):
                e = t.find(")", i)
                e = len(t) if e < 0 else e
                if e > i:
                    yield i, e, "s"
                i = e
            continue
        if g in ("c", "s"):
            cls = g
        elif g == "at":
            cls = "k2"
        elif g == "imp":
            cls = "k"
        elif g == "b":
            if x == "{":
                st = "prop"
            elif x == "}":
                st = "sel"
            cls, depth = _bracket(x, depth)
        elif g == "p":
            if x == ":" and st == "prop":
                st = "val"
            elif x == ";" and st == "val":
                st = "prop"
            elif st == "sel":
                cls = "sel"
        elif st == "sel":
            cls = "sel"
        elif g == "hex":
            cls = "s"
        elif g == "n":
            cls = "n"
        elif g == "w":
            cls = "f" if t[b:b + 1] == "(" else ("v" if st == "prop" else "s")
        if cls:
            yield a, b, cls


def _html_tokens(t):
    n = len(t)
    gt, lt = t.find(">"), t.find("<")
    tag = gt >= 0 and (lt < 0 or gt < lt)          # บรรทัดเริ่มกลางแท็ก
    i, want = 0, False
    if tag and t.count('"', 0, gt) % 2:            # และเริ่มกลางค่าที่อยู่ในเครื่องหมายคำพูด
        q = t.find('"')
        yield 0, q + 1, "s"
        i = q + 1
    while i < n:
        m = (_HTML_TAG if tag else _HTML_TEXT).search(t, i)
        if not m:
            return
        g, (a, b) = m.lastgroup, m.span()
        i = b
        if tag:
            if g == "end":
                yield a, b, "p"
                tag = False
            elif g == "eq":
                want = True
            else:
                yield a, b, "s" if (g == "s" or want) else "v"
                want = False
        elif g == "c":
            yield a, b, "c"
        elif g == "ent":
            yield a, b, "k"
        else:
            k = 2 if m.group().startswith("</") else 1
            yield a, a + k, "p"
            yield a + k, b, "k"
            tag, want = True, False


_TOKENS = {"html": _html_tokens, "css": _css_tokens, "js": _js_tokens, "json": _json_tokens}


def _lead(text, spans):
    """
    บรรทัดที่ตัดมาอาจเริ่มกลางข้อความในเครื่องหมายคำพูด ถ้าไม่รู้ตัว คู่ของเครื่องหมายคำพูด
    จะสลับกันทั้งบรรทัด ลิงก์ที่พบกลายเป็นโค้ด ส่วนโค้ดกลายเป็นข้อความ
    ลิงก์ที่พบมักอยู่ในเครื่องหมายคำพูดเสมอ จึงนับจากตัวที่อยู่หน้าลิงก์ย้อนไปถึงต้นบรรทัด
    ถ้าได้เลขคี่แปลว่าต้นบรรทัดอยู่กลางข้อความ คืนตำแหน่งที่ข้อความนั้นจบ
    """
    if not spans:
        return 0
    a = spans[0][0]
    if a < 1 or text[a - 1] not in "\"'`":
        return 0
    q = re.compile(r"(?<!\\)" + re.escape(text[a - 1]))
    marks = [m.start() for m in q.finditer(text, 0, a - 1)]
    return marks[0] + 1 if len(marks) % 2 else 0


def line_html(text, lang="js", spans=()):
    """โค้ดหนึ่งบรรทัดพร้อมสีตามภาษา ช่วงใน spans ถูกครอบด้วยไฮไลต์ คืน HTML ที่ปลอดภัยแล้ว"""
    text = "" if text is None else str(text)
    spans = list(spans)
    pieces, at = [], 0
    toks = _TOKENS.get(lang, _js_tokens)
    lead = _lead(text, spans) if lang != "html" else 0
    if lead:
        pieces.append((0, lead, "s"))
        at = lead
    for a, b, cls in ((x + lead, y + lead, c) for x, y, c in toks(text[lead:])):
        if a < at or b <= a:
            continue
        if a > at:
            pieces.append((at, a, None))
        pieces.append((a, b, cls))
        at = b
    if at < len(text):
        pieces.append((at, len(text), None))

    cuts = sorted({x for span in spans for x in span})
    out, inside = [], False
    for a, b, cls in pieces:
        edges = [a] + [c for c in cuts if a < c < b] + [b]
        for x, y in zip(edges, edges[1:]):
            hit = any(p <= x < q for p, q in spans)
            if hit != inside:
                out.append('<b class="vs-m">' if hit else "</b>")
                inside = hit
            bit = esc(text[x:y])
            out.append('<span class="vk-%s">%s</span>' % (cls, bit) if cls else bit)
    if inside:
        out.append("</b>")
    return "".join(out)


# ---- แถวในหน้าต่างโค้ด

class TraceView:
    """
    หน้าต่างโค้ดของการค้นหาหนึ่งครั้ง มีแต่บรรทัดโค้ดที่พบรูป ไม่มีอย่างอื่น

    สร้างใหม่ทุกครั้งที่เริ่มค้น แล้วส่งเหตุการณ์ของตัวค้นหาเข้ามาทีละรายการ
    ที่นี่จำบรรทัดก่อนหน้าไว้เอง จะได้บอกได้ว่าข้ามมากี่บรรทัด หน้าเว็บแค่วาง HTML ต่อท้าย
    """

    def __init__(self):
        self.last = (None, 0)    # (เลขไฟล์, บรรทัด) ของแถวก่อนหน้า
        self.apin = 0            # จำนวนสิ่งที่พบในโหมดค้นเส้น API

    def event(self, ev):
        k = ev.get("k") if isinstance(ev, dict) else None
        if k == "found":
            return {"code": self._found(ev), "badge": "พบแล้ว %s รูป" % count_text(ev.get("count"))}
        if k == "more":
            return {"code": '<div class="vs-gap">ยังพบลิงก์ต่อเนื่องอีกมาก ดูครบทุกรายการได้ในผลลัพธ์</div>'}
        if k == "api":
            self.apin += 1
            return {"code": self._api(ev.get("f") or {}), "badge": "พบแล้ว %s รายการ" % count_text(self.apin)}
        if k == "api-more":
            return {"code": '<div class="vs-gap">ยังพบอีกมาก ดูครบทุกรายการได้ในผลลัพธ์</div>'}
        return {}

    def _api(self, f):
        """บรรทัดหนึ่งในหน้าต่างโค้ดสดสำหรับโหมดค้นเส้น API/คีย์"""
        if f.get("kind") == "db":
            lab, cls = _SEV.get(f.get("severity"), ("", "info"))
            chips = [(esc(f.get("dbtype")), "k2"), ("ฐานข้อมูล", "sev-" + cls)]
            arrow = esc(f.get("display") if f.get("secret") else _bare(f.get("display"), 400))
        elif f.get("kind") == "secret":
            lab, cls = _SEV.get(f.get("severity"), ("", "info"))
            chips = [(esc(f.get("name")), "k2"), (lab, "sev-" + cls)]
            arrow = esc(_bare(f.get("source"), 400))
        elif f.get("door"):
            chips = [(esc(f.get("door")), "k2"), ("ประตูหลังบ้าน", "sev-door")]
            arrow = esc(_bare(f.get("value"), 400))
        else:
            mth = f.get("method") or ""
            chips = [(esc(mth) if mth else "เส้น API", "k2"),
                     ("ภายนอก" if f.get("external") else "ในเว็บนี้", "sev-info")]
            arrow = esc(_bare(f.get("value"), 400))
        lens = "".join('<span class="%s">%s</span><i>|</i>' % (c, t) for t, c in chips if t)
        text = str(f.get("line") or "")
        span = f.get("span") or (0, 0)
        line = line_html(text, f.get("lang") or "js", [tuple(span)])
        if f.get("ca"):
            line = '<span class="vs-cut">…</span>' + line
        if f.get("cb"):
            line += '<span class="vs-cut">…</span>'
        return ('<div class="vs-hit"><div class="vs-lens">%s<span class="vs-lu">→ %s</span></div>'
                '<div class="vs-ln">%s</div></div>' % (lens, arrow, line))

    def _found(self, ev):
        lang = ev.get("lang") if ev.get("lang") in _TOKENS else "html"
        row = ev.get("row")
        gap = ""
        if isinstance(row, dict):
            doc, n = ev.get("doc"), int(row.get("n") or 0)
            if self.last[0] == doc and n > self.last[1] + 1:
                gap = '<div class="vs-gap">ข้าม %s บรรทัด</div>' % count_text(n - self.last[1] - 1)
            self.last = (doc, n)
            text = "" if row.get("t") is None else str(row["t"])
            line = line_html(text, lang, _spans(row, len(text)))
            if row.get("ca"):
                line = '<span class="vs-cut">…</span>' + line
            if row.get("cb"):
                line += '<span class="vs-cut">…</span>'
        else:
            code = str(ev.get("code") or "")[:160]
            line = line_html(code, lang, [(0, len(code))])

        src = ev.get("source") or ""
        bits = [FOUND_IN.get(src, src)] + decode_steps(ev.get("code"))
        lens = "".join("<span>%s</span><i>|</i>" % esc(b) for b in bits if b)
        return ('<div class="vs-hit">%s<div class="vs-lens">%s<span class="vs-lu">→ %s</span></div>'
                '<div class="vs-ln">%s</div></div>'
                % (gap, lens, esc(_bare(ev.get("url"), 400)), line))


def scan_summary(res):
    """ข้อความสรุปตอนค้นหาเสร็จ"""
    parts = ["ค้นหาเสร็จ", "พบ %s รูป" % count_text(len((res or {}).get("images") or []))]
    try:
        parts.append("%.1f วินาที" % float(res.get("elapsed")))
    except (TypeError, ValueError, AttributeError):
        pass
    return " · ".join(parts)


# ==================================================================
#  โหมดค้นเส้น API และคีย์ที่หลุด
# ==================================================================

_SEV = {"high": ("ไม่ควรเปิดเผย", "high"),
        "med": ("ควรตรวจสอบ", "med"),
        "info": ("ปกติเปิดเผยได้", "info")}


def api_summary(res):
    """ข้อความสรุปของโหมดค้นเส้น API"""
    st = (res or {}).get("stats") or {}
    parts = ["ตรวจเสร็จ", "เส้น API %s" % count_text(st.get("endpoints"))]
    if st.get("databases"):
        parts.append("ฐานข้อมูล %s" % count_text(st.get("databases")))
    if st.get("doors"):
        parts.append("ประตูหลังบ้าน %s" % count_text(st.get("doors")))
    parts.append("คีย์ %s" % count_text(st.get("secrets")))
    try:
        parts.append("%.1f วินาที" % float(res.get("elapsed")))
    except (TypeError, ValueError, AttributeError):
        pass
    return " · ".join(parts)


def _api_row_db(f):
    lab, cls = _SEV.get(f.get("severity"), ("", "info"))
    secret = bool(f.get("secret"))
    where = _bare(f.get("source"), 90)
    note = f.get("note") or ""
    if secret:
        note = note + " · ปิดบังค่าไว้เพื่อความปลอดภัย"
    copytxt = ("%s — %s" % (f.get("dbtype") or "", f.get("source") or "")) if secret else f.get("display")
    return (
        '<div class="apirow db sev-%s">'
        '<span class="apisev sev-%s">%s</span>'
        '<div class="apimain">'
        '<div class="apiname">%s</div>'
        '<div class="apinote">%s</div>'
        '<code class="apival">%s</code>'
        '<div class="apiwhere">พบใน %s</div>'
        '<div class="apifix">วิธีแก้ · %s</div>'
        '</div>'
        '<button class="sm apicopy" data-copy="%s">%s</button>'
        '</div>'
        % (cls, cls, esc(lab), esc(f.get("dbtype")), esc(note), esc(f.get("display")),
           esc(where), esc(_fix_for(f)), esc(copytxt), "คัดลอกตำแหน่ง" if secret else "คัดลอกที่อยู่"))


def _api_row_door(f):
    where = _bare(f.get("source"), 90)
    return (
        '<div class="apirow door">'
        '<span class="apisev sev-door">%s</span>'
        '<div class="apimain">'
        '<code class="apival ep" title="%s">%s</code>'
        '<div class="apiwhere">พบอ้างถึงใน %s</div>'
        '<div class="apifix">วิธีแก้ · %s</div>'
        '</div>'
        '<button class="sm apicopy" data-copy="%s">คัดลอกที่อยู่</button>'
        '</div>'
        % (esc(f.get("door")), esc(f.get("value")), esc(_bare(f.get("value"), 160)),
           esc(where), esc(_fix_for(f)), esc(f.get("value"))))


def _api_row_secret(f):
    lab, cls = _SEV.get(f.get("severity"), ("", "info"))
    where = _bare(f.get("source"), 90)
    copytxt = "%s — %s" % (f.get("name") or "", f.get("source") or "")
    return (
        '<div class="apirow sev-%s">'
        '<span class="apisev sev-%s">%s</span>'
        '<div class="apimain">'
        '<div class="apiname">%s</div>'
        '<div class="apinote">%s · ปิดบังค่าไว้เพื่อความปลอดภัย</div>'
        '<code class="apival">%s</code>'
        '<div class="apiwhere">พบใน %s</div>'
        '<div class="apifix">วิธีแก้ · %s</div>'
        '</div>'
        '<button class="sm apicopy" data-copy="%s">คัดลอกตำแหน่ง</button>'
        '</div>'
        % (cls, cls, esc(lab), esc(f.get("name")), esc(f.get("note")),
           esc(f.get("masked")), esc(where), esc(_fix_for(f)), esc(copytxt)))


def _api_row_endpoint(f):
    tag = "ภายนอก" if f.get("external") else "ในเว็บนี้"
    cls = "med" if f.get("external") else "info"
    val = f.get("value") or ""
    meths = "".join('<span class="apimeth">%s</span>' % esc(m) for m in (f.get("methods") or []))
    count = f.get("count") or 1
    badge = (' <span class="apicount">×%s</span>' % count_text(count)) if count > 1 else ""
    return (
        '<div class="apirow end">'
        '<span class="apisev sev-%s">%s</span>'
        '%s'
        '<code class="apival ep" title="%s">%s</code>%s'
        '<button class="sm apicopy" data-copy="%s">คัดลอกที่อยู่</button>'
        '</div>'
        % (cls, tag, meths, esc(val), esc(_bare(val, 160)), badge, esc(val)))


_DB_FIX = {
    "conn": "เปลี่ยนรหัสผ่านฐานข้อมูล และเชื่อมต่อผ่านฝั่งเซิร์ฟเวอร์เท่านั้น ไม่ฝังในโค้ดหน้าเว็บ",
    "host": "จำกัดการเข้าถึงฐานข้อมูลด้วยไฟร์วอลล์/allowlist ปิดไม่ให้เข้าถึงจากอินเทอร์เน็ตตรง ๆ",
    "cfg": "บล็อกไม่ให้เข้าถึงไฟล์ตั้งค่านี้จากเว็บ และหมุนความลับทั้งหมดที่อยู่ในไฟล์",
    "file": "ย้ายไฟล์ดัมป์/ฐานข้อมูลออกจากที่ที่เข้าถึงได้จากเว็บ",
    "sql": "ไม่ประกอบ SQL ที่ฝั่งหน้าเว็บ ใช้ parameterized query ฝั่งเซิร์ฟเวอร์แทน"}


def _fix_for(f):
    """คำแนะนำวิธีแก้สั้น ๆ ของรายการหนึ่ง (เน้นการตั้งรับ ไม่ใช่การเอาค่ารหัสมา)"""
    kind = f.get("kind")
    if kind == "db":
        return _DB_FIX.get(f.get("dbkind"), "")
    if f.get("door"):
        return "ตรวจว่าหน้านี้จำกัดสิทธิ์เข้าถึง ใส่การยืนยันตัวตน/MFA และไม่เปิดให้คนทั่วไปเห็น"
    if kind == "secret":
        sev = f.get("severity")
        if sev == "info":
            return "ปกติเปิดเผยได้ แต่ควรจำกัดโดเมน/สิทธิ์ของคีย์ไม่ให้ถูกนำไปใช้ที่อื่น"
        if sev == "med":
            return "ตรวจว่าควรเป็นความลับหรือไม่ ถ้าใช่ให้หมุนค่าใหม่และย้ายไปฝั่งเซิร์ฟเวอร์"
        return "เพิกถอน/หมุนคีย์นี้ทันที แล้วย้ายไปเก็บฝั่งเซิร์ฟเวอร์ ไม่ใส่ในโค้ดหน้าเว็บ"
    return ""


def _risk_banner(secrets, dbs, doors):
    """ประเมินความเสี่ยงโดยรวมจากสิ่งที่พบ แสดงคำตัดสินไว้บนสุด"""
    high = sum(1 for f in secrets if f.get("severity") == "high") + \
        sum(1 for f in dbs if f.get("severity") == "high")
    med = sum(1 for f in secrets if f.get("severity") == "med") + \
        sum(1 for f in dbs if f.get("severity") == "med") + len(doors)
    if high:
        return ('<div class="apibanner risk-high"><b>ความเสี่ยงสูง · พบ %s จุดที่ควรแก้โดยด่วน</b>'
                '<span>มีคีย์หรือข้อมูลเชื่อมต่อที่ไม่ควรเปิดเผยอยู่ในโค้ดหน้าเว็บ ใครก็เปิดดูได้ '
                'ควรเพิกถอนและหมุนค่าใหม่ทันที</span></div>' % count_text(high))
    if med:
        return ('<div class="apibanner risk-med"><b>ความเสี่ยงปานกลาง · พบ %s จุดที่ควรตรวจสอบ</b>'
                '<span>มีจุดที่ควรยืนยันว่าจำกัดสิทธิ์หรือปิดการเข้าถึงไว้เรียบร้อยแล้ว</span></div>'
                % count_text(med))
    return ('<div class="apibanner risk-low"><b>ไม่พบจุดเสี่ยงเร่งด่วน</b>'
            '<span>ตรวจแล้วไม่พบคีย์หรือข้อมูลเชื่อมต่อที่ไม่ควรเปิดเผยในหน้านี้</span></div>')


_SEV_TAG = {"high": "[สูง]", "med": "[กลาง]", "info": "[ข้อมูล]"}


def _report_text(res, secrets, dbs, doors, ends):
    """รายงานสรุปแบบข้อความ เอาไปส่งทีมแก้ได้ — ค่ารหัส/คีย์ยังปิดบังไว้ ไม่มีค่าจริง"""
    st = res.get("stats") or {}
    out = ["รายงานการตรวจการรั่วไหลในโค้ดหน้าเว็บ (ค่ารหัส/คีย์ถูกปิดบัง)",
           "หน้า: %s" % (res.get("page_url") or ""),
           "สรุป: เส้น API %s · ฐานข้อมูล/SQL %s · ประตูหลังบ้าน %s · คีย์ %s" % (
               count_text(st.get("endpoints")), count_text(st.get("databases")),
               count_text(st.get("doors")), count_text(st.get("secrets")))]
    if secrets:
        out += ["", "== คีย์และความลับ =="]
        for f in secrets:
            out.append("%s %s — %s — พบใน %s" % (_SEV_TAG.get(f.get("severity"), "[-]"),
                       f.get("name"), f.get("masked"), _bare(f.get("source"), 120)))
            fx = _fix_for(f)
            if fx:
                out.append("   วิธีแก้: " + fx)
    if dbs:
        out += ["", "== ฐานข้อมูล / SQL =="]
        for f in dbs:
            out.append("%s %s — %s — พบใน %s" % (_SEV_TAG.get(f.get("severity"), "[-]"),
                       f.get("dbtype"), f.get("display"), _bare(f.get("source"), 120)))
            fx = _fix_for(f)
            if fx:
                out.append("   วิธีแก้: " + fx)
    if doors:
        out += ["", "== ประตูหลังบ้าน / หน้าเข้าระบบ =="]
        for f in doors:
            out.append("[กลาง] %s — %s" % (f.get("door"), f.get("value")))
    if ends:
        out += ["", "== เส้น API ที่เรียกใช้ (%s) ==" % count_text(len(ends))]
        for f in ends:
            m = "/".join(f.get("methods") or []) or "-"
            cnt = (" ×%s" % count_text(f.get("count"))) if (f.get("count") or 1) > 1 else ""
            out.append("- [%s] %s%s" % (m, f.get("value"), cnt))
    return "\n".join(out)


def api_panel(res):
    """ประกอบพาเนลผลลัพธ์ทั้งหมดของโหมดค้นเส้น API ที่เซิร์ฟเวอร์ หน้าเว็บแค่วางลงไป"""
    res = res or {}
    secrets = res.get("secrets") or []
    dbs = res.get("databases") or []
    doors = res.get("doors") or []
    ends = res.get("endpoints") or []
    st = res.get("stats") or {}
    risky = int(st.get("risky") or 0)

    if not secrets and not ends and not doors and not dbs:
        return ('<div class="apir"><div class="apiempty glass">'
                '<p>ไม่พบเส้น API คีย์ ฐานข้อมูล หรือประตูหลังบ้านในหน้านี้</p>'
                '<p>หน้านี้อาจไม่มีโค้ดที่เรียกใช้ API ตรง ๆ หรือโหลดข้อมูลหลังเปิดหน้า</p>'
                '</div></div>')

    parts = ['<div class="apir">']
    parts.append(_risk_banner(secrets, dbs, doors))
    parts.append('<div class="apitools"><button class="sm apicopy" data-copy="%s">'
                 'คัดลอกรายงานสรุป</button></div>'
                 % esc(_report_text(res, secrets, dbs, doors, ends)))

    cells = [("เส้น API", st.get("endpoints"), False),
             ("ฐานข้อมูล / SQL", st.get("databases"), bool(st.get("db_risky"))),
             ("ประตูหลังบ้าน", st.get("doors"), bool(doors)),
             ("คีย์ที่ควรเป็นความลับ", st.get("risky"), bool(risky)),
             ("คีย์สาธารณะ", st.get("public"), False),
             ("หน้าที่ตรวจ", st.get("pages"), False)]
    parts.append('<div class="apistat">')
    for lab, val, key in cells:
        parts.append('<div class="glass stat%s"><b>%s</b><span>%s</span></div>'
                     % (" key" if key else "", esc(count_text(val)), esc(lab)))
    parts.append('</div>')

    if dbs:
        parts.append('<div class="apigrp"><div class="apihd">ฐานข้อมูล / SQL '
                     '<span>%s</span></div>'
                     '<div class="apihint">สตริงเชื่อมต่อ ที่อยู่บริการฐานข้อมูล ไฟล์ตั้งค่า/ดัมป์ '
                     'และคำสั่ง SQL ที่พบอ้างถึงในโค้ด (ค่ารหัสผ่านถูกปิดบังไว้)</div>' % count_text(len(dbs)))
        parts.extend(_api_row_db(f) for f in dbs)
        parts.append('</div>')

    if doors:
        parts.append('<div class="apigrp"><div class="apihd">ประตูทางเข้าหลังบ้าน / หน้าเข้าระบบ '
                     '<span>%s</span></div>'
                     '<div class="apihint">ที่อยู่เหล่านี้ถูกอ้างถึงในโค้ดหรือ robots.txt ของเว็บเอง '
                     'ควรตรวจว่าจำกัดสิทธิ์เข้าถึงไว้แล้ว</div>' % count_text(len(doors)))
        parts.extend(_api_row_door(f) for f in doors)
        parts.append('</div>')

    if secrets:
        parts.append('<div class="apigrp"><div class="apihd">คีย์และความลับที่พบ '
                     '<span>%s</span></div>' % count_text(len(secrets)))
        parts.extend(_api_row_secret(f) for f in secrets)
        parts.append('</div>')

    if ends:
        parts.append('<div class="apigrp"><div class="apihd">เส้น API ที่หน้านี้เรียกใช้ '
                     '<span>%s</span></div>' % count_text(len(ends)))
        parts.extend(_api_row_endpoint(f) for f in ends)
        parts.append('</div>')

    parts.append('</div>')
    return "".join(parts)
