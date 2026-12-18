# -*- coding: utf-8 -*-
"""
apifind.py — ค้นหา "เส้น API" (ที่อยู่ที่หน้าเว็บเรียกใช้) และ "คีย์/ความลับ"
ที่หลุดออกมาอยู่ในโค้ดฝั่งหน้าเว็บ (HTML/JS ที่ทุกคนเปิดดูได้อยู่แล้ว)

ไฟล์นี้ไม่มีการต่อเครือข่าย อ่านแต่ข้อความที่ได้รับมาเท่านั้น เหมือน imagelinks.py
มีไว้เพื่อ "ตรวจการรั่วไหล" ให้เจ้าของเว็บเห็นว่ามีคีย์อะไรโผล่อยู่ตรงไหน จะได้เพิกถอน
และหมุนคีย์ใหม่ ค่าของคีย์จริงจะถูกปิดบัง (mask) ที่นี่เสมอ ไม่ส่งออกไปให้หน้าเว็บ

ป้ายระดับความเสี่ยง (severity):
  high  — ไม่ควรอยู่ในโค้ดฝั่งหน้าเว็บเด็ดขาด (คีย์ลับฝั่งเซิร์ฟเวอร์ที่หลุดออกมา)
  med   — น่าจะเป็นความลับ พบจากการตั้งค่าในโค้ด ควรตรวจสอบ
  info  — ตามปกติเปิดเผยได้ (คีย์ฝั่งหน้าเว็บ) แต่ควรจำกัดโดเมน/สิทธิ์การใช้งาน
"""

import re
from urllib.parse import urlparse

# ข้อความยาวผิดปกติทำให้ตัวค้นรูปแบบช้าจนค้างได้ อ่านลึกเท่าที่จำเป็น
MAX_TEXT = 3_000_000
PER_PATTERN = 400          # จับต่อหนึ่งรูปแบบไม่เกินเท่านี้ กันหน้าที่สร้างมากวน
MAX_ENDPOINTS = 400
MAX_SECRETS = 300


# ======================================================================
#  คีย์และความลับ
# ======================================================================
# แต่ละรายการ: (ชื่อที่คนอ่านเข้าใจ, รูปแบบ, ระดับ, คำอธิบาย, เก็บกี่ตัวหน้า)
# รูปแบบทั้งหมดเป็นแบบเชิงเส้น (ไม่มีการถอยกลับซ้อน) เปิดบนข้อความยาว ๆ ได้โดยไม่ค้าง

_SECRETS = [
    ("AWS Access Key", r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA|ANVA)[0-9A-Z]{16}\b",
     "high", "คีย์เข้าถึงบริการ AWS", 4),
    ("Stripe Secret Key", r"\b[sr]k_live_[0-9A-Za-z]{20,247}\b",
     "high", "คีย์ลับ Stripe ฝั่งเซิร์ฟเวอร์", 8),
    ("Stripe Secret Key (ทดสอบ)", r"\bsk_test_[0-9A-Za-z]{20,247}\b",
     "med", "คีย์ลับ Stripe โหมดทดสอบ", 8),
    ("OpenAI API Key", r"\bsk-(?:proj-)?[A-Za-z0-9]{20}[A-Za-z0-9_-]{10,}\b",
     "high", "คีย์เรียกใช้ OpenAI", 3),
    ("Anthropic API Key", r"\bsk-ant-[A-Za-z0-9_-]{24,}\b",
     "high", "คีย์เรียกใช้ Anthropic", 7),
    ("GitHub Token", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,255}\b",
     "high", "โทเคนเข้าถึง GitHub", 4),
    ("GitHub Fine-grained Token", r"\bgithub_pat_[A-Za-z0-9_]{60,}\b",
     "high", "โทเคนเข้าถึง GitHub", 11),
    ("GitLab Token", r"\bglpat-[A-Za-z0-9_-]{20,}\b",
     "high", "โทเคนเข้าถึง GitLab", 6),
    ("Slack Token", r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b",
     "high", "โทเคน Slack", 5),
    ("Slack Webhook", r"https://hooks\.slack\.com/services/[A-Za-z0-9/_+-]{20,120}",
     "high", "ที่อยู่ส่งข้อความเข้า Slack", 34),
    ("Google OAuth Secret", r"\bGOCSPX-[A-Za-z0-9_-]{20,}\b",
     "high", "รหัสลับ OAuth ของ Google", 7),
    ("SendGrid API Key", r"\bSG\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\b",
     "high", "คีย์เรียกใช้ SendGrid", 3),
    ("Twilio Key SID", r"\bSK[0-9a-fA-F]{32}\b",
     "high", "คีย์ลับ Twilio", 4),
    ("Mailgun Key", r"\bkey-[0-9a-f]{32}\b",
     "high", "คีย์เรียกใช้ Mailgun", 4),
    ("Square Token", r"\bsq0(?:atp|csp)-[A-Za-z0-9_-]{20,}\b",
     "high", "โทเคน Square", 8),
    ("Shopify Token", r"\bshp(?:at|ca|pa|ss)_[0-9a-fA-F]{32}\b",
     "high", "โทเคนเข้าถึง Shopify", 6),
    ("Private Key Block",
     r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----",
     "high", "คีย์ส่วนตัว (private key)", 60),
    ("JSON Web Token (JWT)",
     r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b",
     "med", "โทเคน JWT อาจเป็นโทเคนเข้าถึงหรือเซสชัน", 10),
    # ---- ปกติเปิดเผยได้ แต่ควรจำกัดโดเมน/สิทธิ์ ----
    ("Google API Key", r"\bAIza[0-9A-Za-z_-]{35}\b",
     "info", "คีย์ฝั่งหน้าเว็บ (เช่น Maps/Firebase) ควรจำกัดโดเมนผู้เรียก", 4),
    ("Stripe Publishable Key", r"\bpk_(?:live|test)_[0-9A-Za-z]{20,247}\b",
     "info", "คีย์ฝั่งหน้าเว็บของ Stripe ปกติเปิดเผยได้", 8),
    ("Mapbox Public Token", r"\bpk\.eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\b",
     "info", "โทเคนฝั่งหน้าเว็บของ Mapbox ควรจำกัดการใช้งาน", 6),
]

# การตั้งค่าในโค้ดที่ตั้งชื่อว่าเป็นความลับ เช่น apiKey: "....", secret = '....'
# จับเฉพาะค่าที่ดูเป็นความลับจริง ไม่ใช่ตัวแปรหรือที่อยู่
_ASSIGN = re.compile(
    r"""(?i)(['"]?)(?P<name>api[_-]?key|apikey|secret|client[_-]?secret|
        access[_-]?token|auth[_-]?token|app[_-]?secret|private[_-]?key|
        password|passwd|passphrase|token)\1\s*[:=]\s*
        (?P<q>['"])(?P<val>[^'"\s]{8,80})(?P=q)""",
    re.X)

# คำที่บอกว่าเป็นค่าตัวอย่าง ไม่ใช่คีย์จริง จับเป็นคำเต็มเท่านั้น
# (เลี่ยง a/an/the ที่จะไปตรงกับค่าจริงที่ขึ้นต้นด้วยตัวอักษรนั้น)
_PLACEHOLDER = re.compile(
    r"(?i)^(?:your|example|sample|demo|test|changeme|change[_-]?me|placeholder|insert|"
    r"todo|none|null|true|false|undefined|enter|here|redacted|hidden|dummy|fake|foo|"
    r"bar|baz|replace|lorem|abc123|password|secret|apikey)\b"
    r"|^(?:\.\.\.|x{4,}|0{4,}|<|\{|\$)")
_URLISH = re.compile(r"(?i)^(?:https?:|/|\./|\.\./|data:|#|mailto:|tel:)")
_TEMPLATE = re.compile(r"[${}<>]")

_SECRET_RE = [(n, re.compile(p), sev, note, keep) for n, p, sev, note, keep in _SECRETS]


def _entropy_ok(v):
    """ค่าที่เป็นความลับจริงมักมีทั้งตัวอักษรและตัวเลข และหลากหลายพอ"""
    if len(set(v)) < 6:
        return False
    has_digit = any(c.isdigit() for c in v)
    has_alpha = any(c.isalpha() for c in v)
    return has_digit and has_alpha


def mask(value, keep=4):
    """ปิดบังค่าคีย์ คงส่วนหน้าที่บอกชนิดและตัวท้ายไว้พอระบุได้ ไม่เผยค่าจริงและไม่เผยความยาว"""
    v = str(value)
    if v.startswith("-----BEGIN"):
        return "-----BEGIN … PRIVATE KEY-----"
    keep = max(2, min(keep, 12))
    head = v[:keep]
    tail = v[-4:] if len(v) > keep + 4 else ""
    return head + "•" * 10 + tail


# ======================================================================
#  เส้น API (ที่อยู่ที่หน้าเว็บเรียกใช้)
# ======================================================================

# คำที่บ่งบอกว่าเป็นเส้น API ไม่ใช่หน้าเว็บหรือไฟล์ทั่วไป
_API_HINT = re.compile(
    r"(?i)(?:^|[./])api(?:[./]|$)|/graphql|/gql\b|/v[0-9]{1,3}/|/rest/|/wp-json/"
    r"|/oauth|/\.netlify/functions/|/api\b|\.json($|\?)|/jsonrpc|/rpc\b")

_ABS_URL = re.compile(r"""(?P<q>['"`])((?:https?:)?//[^\s'"`<>()\\]{3,300})(?P=q)""")
_REL_PATH = re.compile(
    r"""['"`(](/(?:api|graphql|gql|rest|oauth|v[0-9]{1,3}|wp-json|jsonrpc|rpc)"""
    r"""(?:/[^\s'"`<>()\\]{0,200})?)['"`)]""")


def _clip(u):
    """ตัด query/hash ออกเพื่อนับซ้ำ ที่อยู่เดียวกันคนละพารามิเตอร์คือเส้นเดียวกัน"""
    return u.split("?")[0].split("#")[0]


def _is_asset(u):
    """ไฟล์ภาพ/ฟอนต์/สคริปต์ ไม่ใช่เส้น API ถึงจะลงท้าย .json ก็ตามให้ผ่าน"""
    return bool(re.search(
        r"(?i)\.(?:js|mjs|css|png|jpe?g|gif|webp|avif|svg|ico|woff2?|ttf|eot|map|"
        r"mp4|webm|m3u8|pdf|zip|wasm)(?:$|\?)", u))


def endpoints(text, source=""):
    """คืนรายชื่อเส้น API ที่พบในข้อความ แต่ละตัวมีที่อยู่ ชนิด (ในเว็บ/ภายนอก) และตำแหน่งในโค้ด"""
    host = urlparse(source).netloc
    for pat, rel in ((_ABS_URL, False), (_REL_PATH, True)):
        n = 0
        for m in pat.finditer(text):
            if n >= PER_PATTERN:
                break
            g = 1 if rel else 2
            raw = m.group(g)
            url = raw if rel else (("https:" + raw) if raw.startswith("//") else raw)
            if _is_asset(url):
                continue
            if not rel and not _API_HINT.search(url):
                continue
            n += 1
            ext = not rel and bool(host) and urlparse(url).netloc not in ("", host)
            yield {"value": url, "external": ext, "at": m.start(g), "end": m.end(g)}


# ======================================================================
#  ตัวค้นหลัก: อ่านข้อความหนึ่งก้อน คืนรายการที่พบ
# ======================================================================

def _window(text, a, b, shown):
    """ตัดบรรทัดรอบจุดที่พบมาแสดง แทนค่าจริงด้วยค่าที่ปิดบังแล้ว คืน (บรรทัด, ช่วงเน้น, ตัดหน้า, ตัดหลัง)"""
    ls = text.rfind("\n", 0, a) + 1
    le = text.find("\n", b)
    le = len(text) if le < 0 else le
    line = text[ls:le]
    ra, rb = a - ls, b - ls
    start = max(0, ra - 140)
    end = min(len(line), rb + 120)
    seg = line[start:end]
    ca, cb = start > 0, end < len(line)
    ma, mb = ra - start, rb - start
    seg = seg[:ma] + shown + seg[mb:]
    span = (ma, ma + len(shown))
    lead = len(seg) - len(seg.lstrip())
    if 0 < lead <= span[0]:
        seg = seg[lead:]
        span = (span[0] - lead, span[1] - lead)
        ca = ca or lead > 0
    return seg, span, ca, cb


def _scrub(s):
    """ปิดบังค่าที่เข้ารูปแบบคีย์ทุกตัวในข้อความสั้น ๆ (บรรทัดโค้ดหรือที่อยู่ที่มีคีย์ฝังใน query)
    กันไม่ให้ค่าคีย์จริงหลุดออกไปหน้าเว็บ แม้จะโผล่มาในเส้น API ก็ตาม"""
    for _n, rx, _sev, _note, keep in _SECRET_RE:
        s = rx.sub(lambda m, k=keep: mask(m.group(0), k), s)
    return s


def _lang_of(source):
    s = (source or "").lower()
    if s.endswith((".js", ".mjs", ".ts")) or "javascript" in s:
        return "js"
    if s.endswith(".json"):
        return "json"
    if s.endswith(".css"):
        return "css"
    return "html"


def scan_text(text, source="", lang=None):
    """
    อ่านข้อความหนึ่งก้อน (HTML หรือไฟล์ JS) คืนตัวสร้างของรายการที่พบ

    รายการคีย์/ความลับ: ค่าจริงถูกปิดบังแล้ว (masked) ไม่มีค่าจริงหลุดออกไป
    รายการเส้น API: แสดงที่อยู่เต็ม เพราะเป็นเพียงเส้นทางที่หน้าเว็บเรียกใช้
    """
    text = text or ""
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT]
    lang = lang or _lang_of(source)

    # ---- คีย์/ความลับที่มีรูปแบบชัดเจน
    seen = set()
    known = set()          # ค่าที่รูปแบบเฉพาะจับได้แล้ว การตั้งค่าแบบทั่วไปจะได้ไม่จับซ้ำ
    for name, rx, sev, note, keep in _SECRET_RE:
        n = 0
        for m in rx.finditer(text):
            if n >= PER_PATTERN:
                break
            val = m.group(0)
            key = (name, val)
            if key in seen:
                continue
            seen.add(key)
            known.add(val)
            n += 1
            shown = mask(val, keep)
            line, _sp, ca, cb = _window(text, m.start(), m.end(), shown)
            line = _scrub(line)                       # เผื่อมีคีย์ตัวอื่นในบรรทัดเดียวกัน
            idx = line.find(shown)
            span = (idx, idx + len(shown)) if idx >= 0 else (0, 0)
            yield {"kind": "secret", "name": name, "severity": sev, "note": note,
                   "masked": shown, "source": source, "lang": lang,
                   "line": line, "span": span, "ca": ca, "cb": cb}

    # ---- ความลับที่พบจากการตั้งค่าในโค้ด (ชื่อบอกว่าเป็นคีย์)
    n = 0
    for m in _ASSIGN.finditer(text):
        if n >= PER_PATTERN:
            break
        val = m.group("val")
        if (val in known or _PLACEHOLDER.match(val) or _URLISH.match(val)
                or _TEMPLATE.search(val) or not _entropy_ok(val)):
            continue
        key = ("assign", val)
        if key in seen:
            continue
        seen.add(key)
        n += 1
        shown = mask(val, 3)
        a, b = m.span("val")
        line, _sp, ca, cb = _window(text, a, b, shown)
        line = _scrub(line)
        idx = line.find(shown)
        span = (idx, idx + len(shown)) if idx >= 0 else (0, 0)
        label = m.group("name")
        yield {"kind": "secret", "name": "ค่าที่ตั้งเป็น “%s”" % label,
               "severity": "med", "note": "ค่าที่ตั้งชื่อว่าเป็นความลับในโค้ดฝั่งหน้าเว็บ",
               "masked": shown, "source": source, "lang": lang,
               "line": line, "span": span, "ca": ca, "cb": cb}

    # ---- เส้น API (ปิดบังคีย์ที่อาจฝังอยู่ใน query string ด้วย)
    for e in endpoints(text, source):
        line, _sp, ca, cb = _window(text, e["at"], e["end"], e["value"])
        line = _scrub(line)
        value = _scrub(e["value"])
        idx = line.find(value)
        span = (idx, idx + len(value)) if idx >= 0 else (0, 0)
        yield {"kind": "endpoint", "value": value, "external": e["external"],
               "source": source, "lang": lang,
               "line": line, "span": span, "ca": ca, "cb": cb}


# ======================================================================
#  รวบ จัดกลุ่ม นับ หลังอ่านทุกไฟล์เสร็จ
# ======================================================================

_SEV_RANK = {"high": 0, "med": 1, "info": 2}


def collect(found):
    """
    รับรายการที่พบทั้งหมด (จากหลายไฟล์) คืนผลที่จัดกลุ่ม นับ และตัดซ้ำแล้ว

    คืน {"secrets": [...], "endpoints": [...], "stats": {...}}
    - คีย์: ตัดซ้ำตามชนิด+ค่าที่ปิดบัง เรียงตามความเสี่ยงมากไปน้อย
    - เส้น API: ตัดซ้ำตามที่อยู่ (ไม่รวม query) เรียงในเว็บก่อนภายนอก
    """
    secrets, sec_key = [], set()
    ends, end_key = [], set()
    for f in found:
        if f["kind"] == "secret":
            k = (f["name"], f["masked"])
            if k in sec_key or len(secrets) >= MAX_SECRETS:
                continue
            sec_key.add(k)
            secrets.append(f)
        else:
            k = _clip(f["value"])
            if k in end_key or len(ends) >= MAX_ENDPOINTS:
                continue
            end_key.add(k)
            ends.append(f)

    secrets.sort(key=lambda f: _SEV_RANK.get(f["severity"], 3))
    ends.sort(key=lambda f: (f["external"], _clip(f["value"]).lower()))

    risky = sum(1 for f in secrets if f["severity"] in ("high", "med"))
    public = sum(1 for f in secrets if f["severity"] == "info")
    return {"secrets": secrets, "endpoints": ends,
            "stats": {"endpoints": len(ends), "secrets": len(secrets),
                      "risky": risky, "public": public,
                      "external": sum(1 for f in ends if f["external"])}}
