# -*- coding: utf-8 -*-
"""
imagelinks.py — ความรู้เรื่องลิงก์รูป ไม่มีการต่อเครือข่ายในไฟล์นี้

  clean_candidate      ถอดอักขระที่ถูกเข้ารหัสไว้ในโค้ดให้เป็นลิงก์ปกติ
  guess_ext            นามสกุลรูปจากลิงก์
  looks_like_image     ลิงก์นี้ชี้ไปที่รูปหรือไม่ รวมลิงก์ไม่มีนามสกุลของผู้ให้บริการรูปที่รู้จัก
  text_hits            หาลิงก์รูปในข้อความใด ๆ ไม่ว่าจะเขียนหรือเข้ารหัสไว้แบบไหน
  css_hits             หาลิงก์รูปใน CSS โดยดูว่าอยู่ในคำสั่งอะไร
  json_hits            หาลิงก์รูปในข้อมูล JSON โดยดูชื่อช่อง
  unwrap               ลิงก์ย่อรูปที่ห่อลิงก์จริงไว้ข้างใน → ลิงก์จริง
  original_candidates  ลิงก์ที่น่าจะเป็นไฟล์ต้นฉบับ เรียงจากน่าเชื่อที่สุด
  sniff                ชนิดไฟล์และความกว้างสูงจริงจากส่วนหัวของไฟล์

ตัวหาลิงก์ทุกตัวบอกความมั่นใจมาด้วย (weak)
weak=True แปลว่าเป็นการเดา ต้องเปิดดูจริงก่อนว่าเป็นรูป จึงจะนับเป็นผลลัพธ์
"""

import base64
import binascii
import json
import mimetypes
import re
import struct
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse, urlunparse

IMAGE_EXTS = {
    "jpg", "jpeg", "jfif", "png", "gif", "webp", "avif",
    "bmp", "svg", "ico", "tiff", "tif", "heic", "apng",
}
_EXTS = "|".join(sorted(IMAGE_EXTS, key=len, reverse=True))

# นามสกุลที่ไม่ใช่รูปแน่ ๆ ลิงก์แบบนี้ไม่ต้องเสียเวลาเดา
_OTHER_EXT = re.compile(
    r"\.(?:html?|php|aspx?|jsp|js|mjs|css|json|xml|txt|pdf|zip|rar|7z|gz|mp4|m4v|webm|mov|m3u8|ts|mp3|m4a|"
    r"wav|ogg|woff2?|ttf|otf|eot|cur|map|wasm|docx?|xlsx?|pptx?|csv|vtt|srt|exe|apk|dmg)$", re.I)

SIZE_PARAMS = {
    "w", "h", "width", "height", "size", "resize", "fit", "crop", "quality", "q", "dpr", "sharp", "s",
    "maxwidth", "maxheight", "thumb", "thumbnail", "scale", "zoom", "imwidth", "imheight", "wid", "hei",
    "qlt", "auto", "downsize", "output-quality", "strip", "maxw", "maxh", "tr",
}
# ลิงก์ที่มีลายเซ็นกำกับ แก้พารามิเตอร์แล้วปลายทางไม่รับ และเป็นด่านของปลายทาง จึงไม่ไปแตะ
_SIGNED = {"sig", "signature", "token", "hash", "hmac", "expires", "oh", "oe", "policy", "key-pair-id",
           "x-amz-signature", "x-goog-signature", "x-expires", "x-signature"}


# ลิงก์ที่ยาวกว่านี้ไม่ใช่ลิงก์จริง และข้อความยาวผิดปกติทำให้ตัวค้นรูปแบบทำงานช้าจนเซิร์ฟเวอร์ค้างได้
MAX_URL = 6000


# ------------------------------------------------------- ถอดอักขระ

_JSON_ESCAPE = re.compile(r"\\+u00([2-7][0-9a-fA-F])")
_HEX_ESCAPE = re.compile(r"\\+x([2-7][0-9a-fA-F])")


def _unescape(m):
    c = int(m.group(1), 16)
    return chr(c) if 0x21 <= c <= 0x7e else m.group(0)


def clean_candidate(u: str) -> str:
    r"""ถอดอักขระที่เข้ารหัสไว้ในสคริปต์ เช่น \/  \u002F  \u0026  \x2F และ &amp;"""
    if not u:
        return ""
    u = re.sub(r"[\t\r\n]", "", u).strip().strip('"\'')
    if len(u) > MAX_URL:
        return u if u.startswith("data:") else ""
    if "\\" in u:
        u = re.sub(r"\\+/", "/", u)
        # อักขระที่ JSON เข้ารหัสไว้ เช่น \u0026 แทนเครื่องหมาย & ในพารามิเตอร์
        # เคยพลาดมาแล้ว ลิงก์รูปจาก YouTube ติดรหัสไปทั้งเส้น คัดลอกไปเปิดก็เพี้ยน บางรูปถูกตัดทิ้งเป็นลิงก์เสีย
        u = _HEX_ESCAPE.sub(_unescape, _JSON_ESCAPE.sub(_unescape, u))
    u = u.replace("&amp;", "&")
    if u.startswith("//"):
        u = "https:" + u
    return u


# ------------------------------------------------------- ลิงก์นี้เป็นรูปไหม

_PATH_EXT = re.compile(r"\.(%s)(?:[@!:][^/]*)?$" % _EXTS, re.I)
# หน้าเว็บของวิกิที่ชื่อลงท้ายเหมือนไฟล์รูป เช่น /wiki/File:Rainbow.jpg เป็นหน้ารายละเอียด ไม่ใช่ตัวรูป
_WIKI_PAGE = re.compile(r"/(?:wiki|w)/(?!images/)[^/:]+:[^/]+$", re.I)

# ผู้ให้บริการรูปที่ลิงก์มักไม่มีนามสกุล
_IMAGE_HOST = re.compile(r"""^https?://(?:
    (?:images|plus)\.unsplash\.com/[\w-]*(?:photo|premium|profile|flagged)
  | (?:[\w-]+\.)*(?:googleusercontent|ggpht)\.com/(?!.*\.(?:js|css|html?)\b).{12}
  | pbs\.twimg\.com/(?:media|profile_images|profile_banners|card_img|[a-z_]+_thumb)/
  | res\.cloudinary\.com/[^/]+/image/
  | [\w.-]+\.imgix\.net/.
  | images\.ctfassets\.net/
  | cdn\.sanity\.io/images/
  | [\w.-]+\.susercontent\.com/(?:file|res)/
  | (?:[\w-]+\.)?gravatar\.com/avatar/
  | avatars\d*\.githubusercontent\.com/
  | picsum\.photos/(?:id|seed|\d)
  | miro\.medium\.com/.
  | media\.licdn\.com/(?:dms|media)
  | encrypted-tbn\d\.gstatic\.com/images\?
  | (?:[\w-]+\.)*bing\.(?:com|net)/th[?/]
  | static\.wixstatic\.com/media/
  | [\w.-]+\.scene7\.com/is/image/
  | substackcdn\.com/image/
  | images\.squarespace-cdn\.com/content/
  | is\d+-ssl\.mzstatic\.com/image/
  | (?:i|mosaic|image-cdn[\w-]*)\.(?:scdn|spotifycdn)\.(?:co|com)/
  | image\.tmdb\.org/t/p/
  | imagedelivery\.net/[^/]+/.
  | (?:profile|obs)\.line-scdn\.net/.
)""", re.I | re.X)
# ตัวย่อรูปที่พบบ่อยในเว็บทั่วไป
_IMAGE_ROUTE = re.compile(
    r"/(?:_next/image\?(?:.*&)?url=|_vercel/image\?(?:.*&)?url=|_image\?(?:.*&)?href=|_ipx/[^/]+/.|"
    r"cdn-cgi/(?:image|imagedelivery)/.)", re.I)

# ตัวเก็บสถิติที่แฝงมาเป็นรูปขนาดหนึ่งจุด ไม่ใช่รูปที่ใครอยากได้
_TRACKER = re.compile(
    r"^https?://(?:[\w-]+\.)*(?:facebook\.com/tr\b|google-analytics\.com|googletagmanager\.com|doubleclick\.net|"
    r"googleadservices\.com|googlesyndication\.com|scorecardresearch\.com|bat\.bing\.com|px\.ads\.linkedin\.com|"
    r"analytics\.(?:twitter|tiktok)\.com|t\.co/i/adsct|ct\.pinterest\.com|quantserve\.com|criteo\.(?:com|net)|"
    r"sb\.scorecardresearch\.com|hotjar\.com|clarity\.ms|stats\.wp\.com)", re.I)


def is_tracker(url: str) -> bool:
    return bool(_TRACKER.match(url or ""))


def guess_ext(url: str) -> str:
    if url.startswith("data:"):
        mime = url[5:].split(";", 1)[0].split(",", 1)[0]
        return (mimetypes.guess_extension(mime or "") or "").lstrip(".").lower()
    try:
        p = urlparse(url)
    except ValueError:
        return ""
    path = unquote(p.path)
    m = _PATH_EXT.search(path)
    if m:
        return "" if _WIKI_PAGE.search(path) else m.group(1).lower()
    if p.query:
        for k, v in parse_qsl(p.query):
            k = k.lower()
            if k in ("format", "fm", "ext") and v.lower() in IMAGE_EXTS:
                return v.lower()
            if k in ("url", "href", "src") and _IMAGE_ROUTE.search(url):
                m = _PATH_EXT.search(v.split("?", 1)[0])
                if m:
                    return m.group(1).lower()
    return ""


def looks_like_image(url: str) -> bool:
    return (url.startswith("data:image/") or guess_ext(url) != ""
            or bool(_IMAGE_HOST.match(url) or _IMAGE_ROUTE.search(url)))


def could_be_image(url: str) -> bool:
    """ไม่มีอะไรบอกว่าเป็นรูป แต่ก็ไม่มีอะไรบอกว่าไม่ใช่ (ใช้คู่กับชื่อช่องที่บอกว่าเป็นรูป)"""
    if looks_like_image(url):
        return True
    try:
        p = urlparse(url)
    except ValueError:
        return False
    path = unquote(p.path)
    return len(path) > 1 and not path.endswith("/") and not _OTHER_EXT.search(path) and not _WIKI_PAGE.search(path)


# ------------------------------------------------------- ช่องที่แบบรอเติมค่า

_HOLE = re.compile(r"\{+\s*([\w.-]*)\s*\}+|%7B([\w.-]*)%7D", re.I)


def fill_template(url):
    """ลิงก์แม่แบบที่เว็บเว้นช่องขนาดไว้ เช่น /{width}/a.jpg เติมขนาดใหญ่ให้ คืน "" ถ้าไม่รู้ว่าช่องนั้นคืออะไร"""
    url = re.sub(r"_(?:\{width\}|%7Bwidth%7D)x(?:\{height\}|%7Bheight%7D)?(?=[._])", "", url, flags=re.I)  # Shopify

    def put(m):
        k = (m.group(1) or m.group(2) or "").lower()
        if k in ("recipe", "size", "dimensions", "wxh"):
            return "1376x774"
        if k in ("width", "w", "imagewidth", "img_width", "maxwidth"):
            return "1600"
        if k in ("height", "h", "imageheight", "maxheight"):
            return "1600"
        if k in ("format", "ext", "f"):
            return "jpg"
        if k in ("quality", "q"):
            return "90"
        return "\0"
    out = _HOLE.sub(put, url)
    return "" if "\0" in out or "{" in out or "}" in out else out


# ------------------------------------------------------- หาลิงก์ในข้อความ

# เครื่องหมาย / เขียนได้หลายแบบในโค้ด:  /   \/   \u002F   \x2F
_S = r"(?:\\*/|\\+u002[fF]|\\+x2[fF])"
# อักขระที่อยู่ในลิงก์ได้ รวมแบบที่ถูกเข้ารหัส ยกเว้นรหัสของ " ' < > ซึ่งแปลว่าลิงก์จบแล้ว
_B = (r"(?:[^\s\"'`<>\\|]|\\+/|\\+u00(?:2[13-68-9a-fA-F]|3[0-9abdfABDF]|[4-7][0-9a-fA-F])"
      r"|\\+x(?:2[13-68-9a-fA-F]|3[0-9abdfABDF]|[4-7][0-9a-fA-F]))")
_ABS = re.compile(r"(?:https?(?::|\\+u003[aA]|\\+x3[aA])|(?<![:\w\\/])(?=%s%s[\w-]+\.[\w-]))%s%s%s{4,1800}"
                  % (_S, _S, _S, _S, _B), re.I)
_ROOT = re.compile(r"(?:(?<=[\"'`])|(?<=&quot;))%s(?!%s|[*/\s])%s{3,1200}" % (_S, _S, _B))
_PCT = re.compile(r"https?%(?:25)?3A%(?:25)?2F%(?:25)?2F[^\s\"'`<>()\\&|]{6,1500}", re.I)
_B64 = re.compile(r"(?<![A-Za-z0-9+/_-])aHR0c[A-Za-z0-9+/_-]{18,1400}={0,2}")
_REL = re.compile(r"[\"'`]((?:\.{0,2}%s)?(?:[\w@%%~-][\w@%%~.-]{0,120}%s){0,12}[\w@%%~+-][\w@%%~+.-]{0,160}"
                  r"\.(?:%s)(?:\?[\w=&.%%-]{0,120})?)\\*[\"'`]" % (_S, _S, _EXTS), re.I)
# ชื่อช่องที่บอกว่าค่าข้างในเป็นรูป ใช้กับลิงก์ที่ไม่มีนามสกุล
_IMG_WORD = r"(?:image|img|photo|picture|thumb|thumbnail|poster|avatar|banner|cover|screenshot|artwork|wallpaper)"
_KEYED = re.compile(r"[\"']?\b(\w{0,24}%s\w{0,16})\\*[\"']?\s*[:=]\s*\\*[\"'`]((?:https?:)?%s%s{3,900})"
                    % (_IMG_WORD, _S, _B), re.I)
_NOT_URL_KEY = re.compile(r"(?:alt|id|name|title|type|width|height|size|count|class|style|text|caption|link|page|"
                          r"href|route|label|key|format|color)$", re.I)
_TOKEN_END = re.compile(r"&quot;|&#0?3[49];|&#x2[27];|&lt;|&gt;", re.I)
_FIRST_EXT = re.compile(r"\.(?:%s)(?=[,;&)\]}])" % _EXTS, re.I)


def _trim(raw):
    """ตัดส่วนเกินท้ายลิงก์ที่ติดมาจากโค้ดรอบข้าง เช่นวงเล็บปิดหรือเครื่องหมายจบคำสั่ง"""
    m = _TOKEN_END.search(raw)
    if m:
        raw = raw[:m.start()]
    depth = 0
    for i, ch in enumerate(raw):            # วงเล็บในชื่อไฟล์ต้องมีคู่ ถ้าปิดเกินแปลว่าเป็นของโค้ด
        if ch == "(":
            depth += 1
        elif ch == ")":
            if not depth:
                raw = raw[:i]
                break
            depth -= 1
    i = raw.find("${")
    if i >= 0:                              # ค่าที่สคริปต์จะเติมทีหลัง ถ้าอยู่ในพารามิเตอร์ตัดทิ้งได้ ถ้าอยู่ในที่อยู่ใช้ไม่ได้
        q = raw.find("?")
        raw = raw[:q] if 0 <= q < i else ""
    return raw.rstrip("\\,;.:!*")


def _settle(raw, base, loose=False):
    """ข้อความดิบ → (ข้อความดิบที่ใช้จริง, ลิงก์เต็ม, เดาหรือไม่) หรือ None ถ้าไม่ใช่รูป"""
    raw = _trim(raw)
    if len(raw) < 4:
        return None
    u, weak = clean_candidate(raw), loose
    if re.search(r"\.svg#", u, re.I):       # ไฟล์ฟอนต์หรือชิ้นส่วนในไฟล์รวมไอคอน ไม่ใช่รูปเดี่ยว
        return None
    if "{" in u or "%7b" in u.lower():
        u, weak = fill_template(u), True
        if not u:
            return None
    try:
        full = urljoin(base, u)
        if not urlparse(full).hostname:
            return None
    except ValueError:
        return None
    if looks_like_image(full) or (loose and could_be_image(full)):
        return raw, full, weak
    # หลายลิงก์เขียนติดกันโดยคั่นด้วยจุลภาค เอาอันแรก
    m = _FIRST_EXT.search(raw)
    if m:
        raw = raw[:m.end()]
        return raw, urljoin(base, clean_candidate(raw)), True
    return None


def decode_base64_url(s):
    """ข้อความ base64 ที่ข้างในเป็นลิงก์ → ลิงก์ หรือ "" ถ้าไม่ใช่"""
    s = re.sub(r"\.\w{2,5}$", "", s).replace("/", "_").replace("+", "-").rstrip("=")
    try:
        u = base64.urlsafe_b64decode(s[:len(s) - (len(s) % 4 == 1)] + "=" * (-len(s) % 4)).decode("utf-8")
    except (binascii.Error, ValueError):
        return ""
    return u if re.match(r"https?://[\w.-]+(?::\d+)?/[^\s\"'<>]+$", u) else ""


def text_hits(text, base, relative=True):
    """
    ลิงก์รูปทุกแบบที่ฝังอยู่ในข้อความ คืน (ตำแหน่ง, ข้อความดิบ, ลิงก์เต็ม, เดาหรือไม่, วิธี) เรียงตามตำแหน่ง
    วิธี: "" เขียนไว้ตรง ๆ  "dec" ต้องถอดรหัสทั้งลิงก์  "rel" ที่อยู่แบบนับจากโฟลเดอร์
    relative: นับที่อยู่แบบไม่มี / นำหน้าด้วย (เช่น "images/a.png") ซึ่งต้องเดาว่านับจากโฟลเดอร์ไหน
    """
    text = text or ""
    out = []

    def take(at, raw, loose=False):
        got = _settle(raw, base, loose)
        if got:
            out.append((at, got[0], got[1], got[2], ""))

    for m in _ABS.finditer(text):
        take(m.start(), m.group(0))
    for m in _ROOT.finditer(text):
        take(m.start(), m.group(0))
    for m in _KEYED.finditer(text):
        if not _NOT_URL_KEY.search(m.group(1)):
            take(m.start(2), m.group(2), loose=True)
    for m in _PCT.finditer(text):
        u = unquote(m.group(0))
        if "%3a" in u[:10].lower():
            u = unquote(u)
        u = fill_template(u.rstrip(",;.")) if "{" in u else u.rstrip(",;.")
        if u and looks_like_image(u):
            out.append((m.start(), m.group(0), u, True, "dec"))
    for m in _B64.finditer(text):
        u = decode_base64_url(m.group(0))
        if u and looks_like_image(u):
            out.append((m.start(), m.group(0), u, True, "dec"))
    if relative:
        for m in _REL.finditer(text):
            raw = m.group(1)
            u = clean_candidate(raw)
            if not u.startswith("/"):
                out.append((m.start(1), raw, urljoin(base, u), True, "rel"))
    out.sort(key=lambda h: (h[0], h[3]))
    return out


# ------------------------------------------------------- CSS

_CSS_URL = re.compile(r"url\(\s*", re.I)
_CSS_SET = re.compile(r"image-set\(((?:[^()]|\([^()]*\))*)\)", re.I)
_CSS_STR = re.compile(r"""(?<!url\()["']([^"']+)["']""", re.I)
RE_CSS_IMPORT = re.compile(r"""@import\s+(?:url\()?\s*['"]?([^'")\s;]+)['"]?""", re.I)
_CSS_IMAGE_PROP = re.compile(r"^(?:-\w+-)?(?:background|mask|list-style|border-image|content|shape-outside|filter|fill)", re.I)


def _css_urls(text):
    """ทุก url(...) ใน CSS: (ตำแหน่งคำสั่ง, ตำแหน่งลิงก์, ลิงก์) อ่านผ่านรอบเดียว ไฟล์ใหญ่หรือผิดรูปแค่ไหนก็ไม่ค้าง"""
    done = 0
    for m in _CSS_URL.finditer(text):
        a = m.end()
        if m.start() < done or a >= len(text):
            continue
        q = text[a] if text[a] in "\"'" else ""
        a += len(q)
        b = text.find(q or ")", a)
        if b < 0:
            if not q:
                return                      # ไม่มีวงเล็บปิดเหลืออยู่แล้ว
            continue
        if q and text[b + 1:b + 40].lstrip()[:1] != ")":
            continue
        done = b
        raw = text[a:b]
        yield m.start(), a + len(raw) - len(raw.lstrip()), raw.strip()


def css_hits(text, base):
    """ลิงก์รูปใน CSS: (ตำแหน่ง, ข้อความดิบ, ลิงก์เต็ม, เดาหรือไม่)"""
    text = text or ""
    spots = list(_css_urls(text))
    for m in _CSS_SET.finditer(text):
        for s in _CSS_STR.finditer(m.group(1)):
            spots.append((m.start(), m.start(1) + s.start(1), s.group(1)))
    for start, at, raw in sorted(spots):
        u = clean_candidate(raw)
        if not u or u.startswith("#"):
            continue
        if u.startswith("data:"):
            if u.startswith("data:image/"):
                yield at, raw, u, False
            continue
        # ไฟล์ฟอนต์ใน @font-face บางอันลงท้าย .svg เหมือนรูป
        far = max(0, start - 300000)
        if text.rfind("@font-face", far, start) > text.rfind("}", far, start):
            continue
        near = text[max(0, start - 400):start]
        near = near[max(near.rfind(c) for c in ";{}") + 1:]
        prop = near.split(":", 1)[0].strip().lower() if ":" in near else ""
        weak = False
        if "{" in u:
            u, weak = fill_template(u), True
            if not u:
                continue
        try:
            full = urljoin(base, u)
        except ValueError:
            continue
        if looks_like_image(full):
            yield at, raw, full, weak
        elif could_be_image(full) and (_CSS_IMAGE_PROP.match(prop) or prop.startswith("--")):
            yield at, raw, full, weak or prop.startswith("--")


def css_imports(text, base):
    out = []
    for m in RE_CSS_IMPORT.finditer(text or ""):
        u = clean_candidate(m.group(1))
        if u and not u.startswith("data:"):
            out.append(urljoin(base, u))
    return out


# ------------------------------------------------------- JSON

_SURE_KEYS = {"image", "thumbnailurl", "contenturl", "logo", "photo",
              "primaryimageofpage", "screenshot", "images"}
_JSON_IMG_KEY = re.compile(r"%s|^(?:logo|icon|hero|background)(?:url|src|uri)?$|^(?:displayurl|hires|fullsize)$"
                           % _IMG_WORD, re.I)
_JSON_INNER = re.compile(r"^(?:url|src|uri|href|source|path|original|full|large|medium|small|high|standard|default|"
                         r"desktop|mobile|tablet|\d+x?\d*|contenturl|file)$", re.I)


def json_hits(text, base):
    """ลิงก์รูปในข้อมูล JSON: (ข้อความดิบ, ลิงก์เต็ม, เดาหรือไม่)"""
    try:
        data = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return []
    out = []

    # role: 2 = ช่องของรูปแน่นอน  1 = ชื่อช่องบอกใบ้ว่าเป็นรูป  0 = ไม่มีอะไรบอก
    def walk(node, role, depth):
        if depth > 60:
            return
        if isinstance(node, dict):
            kind = str(node.get("@type") or "").lower()
            for k, v in node.items():
                key = re.sub(r"[_\-]", "", str(k)).lower()
                if key in _SURE_KEYS:
                    r = 2
                elif _JSON_IMG_KEY.search(key) and not _NOT_URL_KEY.search(key):
                    r = 1
                elif _JSON_INNER.match(key) and not (isinstance(v, (dict, list)) and not role):
                    r = 2 if kind == "imageobject" else min(role, 1)
                else:
                    r = 0
                walk(v, r, depth + 1)
        elif isinstance(node, list):
            for v in node:
                walk(v, role, depth + 1)
        elif isinstance(node, str) and 3 < len(node) < 4000:
            u, weak = clean_candidate(node), role < 2
            if not u.startswith(("http://", "https://", "/")) or re.search(r"\s", u):
                return
            if "{" in u:
                u, weak = fill_template(u), True
                if not u:
                    return
            try:
                full = urljoin(base, u)
            except ValueError:
                return
            if looks_like_image(full):
                out.append((node, full, "{" in node))
            elif role and could_be_image(full):
                out.append((node, full, weak))

    walk(data, 0, 0)
    return out


# ------------------------------------------------------- srcset

def parse_srcset(value: str):
    """
    แยกรายการใน srcset เป็น (ลิงก์, ขนาด) ตามวิธีที่เบราว์เซอร์ใช้
    ลิงก์มีจุลภาคอยู่ข้างในได้ เช่น /w_300,h_200/a.jpg จึงแยกด้วยจุลภาคตรง ๆ ไม่ได้
    """
    out, s, i = [], value or "", 0
    while True:
        while i < len(s) and (s[i].isspace() or s[i] == ","):
            i += 1
        if i >= len(s):
            return out
        j = i
        while j < len(s) and not s[j].isspace():
            j += 1
        url = s[i:j]
        if url.endswith(","):
            out.append((url.rstrip(","), ""))
            i = j
            continue
        k = s.find(",", j)
        k = len(s) if k < 0 else k
        desc = s[j:k].strip()
        # "a.jpg,b.jpg 2x" บางเว็บเขียนติดกันไม่มีเว้นวรรค ถ้าตัดตรง ,/ หรือ ,http ได้แปลว่าเป็นคนละลิงก์
        bits = re.split(r",(?=https?://|//|/(?!/))", url)
        out.extend((b, "") for b in bits[:-1] if b)
        out.append((bits[-1], desc))
        i = k


# ------------------------------------------------------- ลิงก์ที่ห่อลิงก์จริงไว้

_INNER_ABS = re.compile(r"/(https?(?::|%3A)(?:/|%2F){1,2}[^?]+)$", re.I)


def unwrap(url):
    """ลิงก์ของตัวย่อรูป → ลิงก์ไฟล์จริงที่มันไปหยิบมา คืน "" ถ้าไม่ได้ห่ออะไรไว้"""
    if len(url) > MAX_URL:
        return ""
    try:
        p = urlparse(url)
    except ValueError:
        return ""
    host, path = (p.hostname or "").lower(), p.path
    if host.endswith("archive.org"):
        return ""
    root = "%s://%s" % (p.scheme, p.netloc)

    def ok(u):
        u = "https:" + u if u.startswith("//") else u
        return u if u != url and looks_like_image(u) else ""

    route = _IMAGE_ROUTE.search(url)
    for k, v in parse_qsl(p.query):
        if k.lower() in ("url", "src", "href", "image", "img", "imageurl", "u", "source"):
            if re.match(r"(?:https?:)?//", v):
                got = ok(v)
            elif v.startswith("/") and route:
                got = root + v
            elif re.match(r"[\w-]+(\.[\w-]+)+/", v) and "weserv" in host:
                got = ok("https://" + v)
            else:
                got = ""
            if got:
                return got
    m = re.match(r"i[0-3]\.wp\.com$", host)
    if m:
        return ok("https:/" + path)
    m = re.match(r"^(.*?)/cdn-cgi/image/[^/]+(/.+)$", path) or re.match(r"^(.*?)/_ipx/[^/]+(/.+)$", path)
    if m and not re.match(r"/https?:", m.group(2), re.I):
        return root + m.group(1) + m.group(2)
    m = _INNER_ABS.search(path)
    if m:
        u = re.sub(r"^(https?):/+", r"\1://", unquote(m.group(1)), flags=re.I)
        return ok(u + ("?" + p.query if p.query and "%3A" not in m.group(1).upper() else ""))
    m = re.search(r"/(aHR0c[A-Za-z0-9+/_=-]+(?:\.\w{2,5})?)$", path)
    if m:
        return ok(decode_base64_url(m.group(1)))
    return ""


# ------------------------------------------------------- ไฟล์ต้นฉบับ

_CLD = r"(?:a|ar|b|bo|c|co|d|dpr|e|f|fl|g|h|l|o|q|r|t|w|x|y|z)_[^/,]+"


def _site_rules(p, host, path, query):
    """กติกาเฉพาะผู้ให้บริการ รู้แน่ว่าไฟล์ใหญ่อยู่ที่ไหน"""
    root = "%s://%s" % (p.scheme, p.netloc)
    tail = "?" + query if query else ""

    def sub(pat, rep, keep_query=True, flags=re.I):
        new = re.sub(pat, rep, path, count=1, flags=flags)
        if new != path:
            yield root + new + (tail if keep_query else "")

    if host.endswith("ytimg.com") or host == "img.youtube.com":
        m = re.match(r"^/(?:vi|vi_webp|an_webp)/([\w-]{6,})/", path)
        if m:
            for n in ("maxresdefault", "sddefault"):
                yield "https://i.ytimg.com/vi/%s/%s.jpg" % (m.group(1), n)
    elif host == "pbs.twimg.com":
        m = re.match(r"^/media/([\w-]+)(?:\.(\w+))?", path)
        if m:
            fmt = m.group(2) or dict(parse_qsl(query)).get("format") or "jpg"
            yield "https://pbs.twimg.com/media/%s?format=%s&name=orig" % (m.group(1), fmt)
        yield from sub(r"_(?:normal|bigger|mini|\d+x\d+)(?=\.\w+$)", "")
    elif host.endswith(("googleusercontent.com", "ggpht.com", "blogspot.com")):
        yield from sub(r"=[swhc]\d+[^/]*$", "=s0", False)
        yield from sub(r"/(?:s\d+|w\d+(?:-h\d+)?)(?:-[\w-]+)?/(?=[^/]+$)", "/s0/")
    elif host in ("thumb.wikimedia.org", "upload.wikimedia.org"):
        m = re.match(r"^(/[^/]+/[^/]+)/thumb(/\w/\w\w/[^/]+)/[^/]+$", path)
        if m:
            yield "https://upload.wikimedia.org" + m.group(1) + m.group(2)
            # ไฟล์เต็มจำกัดจำนวนครั้งที่ขอ แต่มีขนาดมาตรฐานใหญ่ ๆ ที่เปิดให้ใช้ได้ตามปกติ
            for n in ("3840", "1920", "1280"):
                yield from sub(r"/(?:lossy-|lossless-)?\d+px-([^/]+)$", r"/%spx-\1" % n, False)
    elif re.search(r"(^|\.)cloudinary\.com$", host) or re.search(r"/image/upload/", path):
        yield from sub(r"(/image/(?:upload|private|authenticated)/)(?:%s(?:,%s)*/)+(?=[^/]+)" % (_CLD, _CLD), r"\1")
    elif host == "cdn.shopify.com" or "/cdn/shop/" in path:
        kept = urlencode([(k, v) for k, v in parse_qsl(query) if k.lower() not in ("width", "height", "crop")])
        new = re.sub(r"_(?:\d+x\d*|x\d+|pico|icon|thumb|small|compact|medium|large|grande|master)"
                     r"(?:_crop_\w+)?(?:@\dx)?(?:\.progressive)?(?=\.\w+$)", "", path, flags=re.I)
        yield root + new + ("?" + kept if kept else "")
    elif host.endswith("wixstatic.com"):
        yield from sub(r"^(/media/[^/]+)/v1/.*$", r"\1", False)
    elif host.endswith(("squarespace-cdn.com", "squarespace.com")):
        yield root + path + "?format=original"
        yield root + path + "?format=2500w"
    elif re.search(r"(media|images|ssl-images)-?(?:[\w-]*\.)*amazon\.com$|media-imdb\.com$", host):
        yield from sub(r"\._[^/]*_(?=\.\w+$)", "")
    elif host.endswith("pinimg.com"):
        yield from sub(r"^/\d+x\d*(?:_RS)?/", "/originals/")
        yield from sub(r"^/\d+x\d*(?:_RS)?/", "/736x/")
    elif host.endswith("staticflickr.com"):
        yield from sub(r"_[sqtmnwzc](?=\.\w+$)", "_b")
    elif host.endswith("etsystatic.com"):
        yield from sub(r"/il_\d+x(?:\d+|N)\.", "/il_fullxfull.")
    elif host.endswith("ebayimg.com"):
        yield from sub(r"/s-l\d+(?=\.)", "/s-l1600")
    elif host.endswith("susercontent.com"):
        yield from sub(r"(?:_tn)?(?:@[^/]*)?(?:_tn)?$", "", False)
    elif host == "image.tmdb.org":
        yield from sub(r"^/t/p/[^/]+/", "/t/p/original/")
    elif host == "i.imgur.com":
        yield from sub(r"^/(\w{7})[sbtmlhr](?=\.\w+$)", r"/\1", flags=0)
    elif host == "miro.medium.com":
        yield root + "/" + path.rsplit("/", 1)[-1]
    elif host.endswith("unsplash.com"):
        yield root + path
    elif host.endswith("mzstatic.com"):
        yield from sub(r"/\d+x\d+[\w-]*(?=\.\w+$)", "/3000x3000bb")
    elif host == "i.scdn.co":
        yield from sub(r"/ab67616d0000(?:4851|1e02)", "/ab67616d0000b273")
    elif host.endswith("sndcdn.com"):
        yield from sub(r"-(?:t\d+x\d+|large|badge|small|tiny|mini|crop)(?=\.\w+$)", "-original")
        yield from sub(r"-(?:large|badge|small|tiny|mini|crop)(?=\.\w+$)", "-t500x500")
    elif host.endswith("gravatar.com"):
        yield root + path + "?s=2048"
    elif host.endswith("scene7.com") or "/is/image/" in path:
        yield root + path + "?scl=1"
    elif host.endswith("ichef.bbci.co.uk"):
        for n in ("2048", "1536", "1024"):
            yield from sub(r"^/(news|ace/(?:standard|ws|branded_news))/\d+/", r"/\1/%s/" % n)
        yield from sub(r"^/images/ic/\d+x\w+/", "/images/ic/1920x1080/")
    elif host.endswith("line-scdn.net"):
        yield from sub(r"/(?:[a-z]\d+x\d+|preview|small|large)$", "")
    elif host == "preview.redd.it":
        yield "https://i.redd.it" + path


def _generic_rules(p, host, path, query):
    """กติกาทั่วไปที่เว็บจำนวนมากใช้ตรงกัน"""
    root = "%s://%s" % (p.scheme, p.netloc)
    tail = "?" + query if query else ""

    def build(new, q=tail):
        return root + new + q

    pairs = parse_qsl(query, keep_blank_values=True)
    kept = [(k, v) for k, v in pairs if k.lower() not in SIZE_PARAMS]
    bare = "?" + urlencode(kept) if kept else ""
    cut = bare if len(kept) != len(pairs) else tail

    # name-800x600.jpg และไฟล์ที่ WordPress ย่อไว้ (-scaled) → name.jpg
    m = re.sub(r"[-_]\d{2,5}x\d{2,5}(?:[-_]c(?:rop\w*)?)?(?=\.\w{2,5}$)", "", path)
    if m != path:
        yield build(m, cut)
    m2 = re.sub(r"-scaled(?=\.\w{2,5}$)", "", m)
    if m2 != m:
        yield build(m2, cut)
    # ร้านค้าออนไลน์: photo.jpg_220x220q80.jpg_.webp → photo.jpg
    m = re.sub(r"(\.(?:jpe?g|png|webp))_[^/]*$", r"\1", path, flags=re.I)
    if m != path:
        yield build(m, cut)
    # /thumb/a/ab/File.jpg/220px-File.jpg → /a/ab/File.jpg
    m = re.match(r"^(.*)/thumb(/.+\.\w{2,5})/[^/]+$", path)
    if m:
        yield build(m.group(1) + m.group(2))
    # ระบบจัดการเว็บที่เก็บรูปย่อไว้ในโฟลเดอร์เฉพาะ (Drupal, Magento, Ghost)
    m = re.sub(r"/styles/[^/]+/(?:public|private)/", "/", path)
    m = re.sub(r"/cache/(?:\d+/\w+/(?:\d*x\d*/)?)?[0-9a-f]{32}/", "/", m)
    m = re.sub(r"/size/w\d+(?:h\d+)?/(?:format/\w+/)?", "/", m)
    if m != path:
        yield build(m, "")
    # ตัดพารามิเตอร์ย่อขนาด
    if cut != tail:
        yield build(path, bare)
    # name_small.jpg / name-thumb.jpg
    m = re.sub(r"[-_](?:thumb|thumbnail|small|medium|mini|tiny|preview|low|sm|md|s|m)(?=\.\w{2,5}$)",
               "", path, flags=re.I)
    if m != path:
        yield build(m, cut)
        yield build(re.sub(r"([-_])\w+(?=\.\w{2,5}$)", r"\1large", path), cut)
    # /thumbs/ /small/ /preview/
    m = re.sub(r"/(?:thumbs?|thumbnails?|small|preview|resized?|cache)/", "/", path, flags=re.I)
    if m != path:
        yield build(m, cut)
        yield build(re.sub(r"/(?:thumbs?|thumbnails?|small|preview)/", "/large/", path, flags=re.I), cut)
    # /w_300,h_200/  /300x200/  /w300/
    m = re.sub(r"/(?:[wh]_\d+[,/]?)+(?=/)", "", path)
    m = re.sub(r"/(?:\d{2,4}x\d{2,4}|[wh]\d{2,4}(?:[-_]?h\d{2,4})?)(?=/)", "", m)
    if m != path:
        yield build(m, cut)


def original_candidates(url: str, most=6):
    """ลิงก์ที่น่าจะเป็นไฟล์ต้นฉบับความละเอียดสูงกว่า เรียงจากน่าเชื่อที่สุด"""
    if len(url) > MAX_URL or url.startswith("data:") or guess_ext(url) in ("svg", "ico"):
        return []
    try:
        p = urlparse(url)
        names = {k.lower() for k, _ in parse_qsl(p.query)}
    except ValueError:
        return []
    out, inner = [], unwrap(url)
    if inner:
        out.append(inner)
        out += original_candidates(inner, 3)
    if not (names & _SIGNED):
        host = (p.hostname or "").lower()
        out += _site_rules(p, host, p.path, p.query)
        out += _generic_rules(p, host, p.path, p.query)
    seen, uniq = {url}, []
    for c in out:
        if c and c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq[:most]


# ------------------------------------------------------- ส่วนหัวของไฟล์

def _jpeg_size(b):
    i, n = 2, len(b)
    while i + 9 < n:
        if b[i] != 0xFF:
            i += 1
            continue
        mark = b[i + 1]
        if mark == 0xFF:
            i += 1
            continue
        if 0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", b[i + 5:i + 9])
            return w, h
        if mark in (0x01, 0xD8) or 0xD0 <= mark <= 0xD7:
            i += 2
            continue
        i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0]
    return 0, 0


def _svg_size(b):
    m = re.search(r"<svg\b[^>]*>", b.decode("utf-8", "ignore"), re.I | re.S)
    if not m:
        return 0, 0
    tag = m.group(0)
    w = re.search(r"""\swidth=["']\s*([\d.]+)(?:px)?\s*["']""", tag)
    h = re.search(r"""\sheight=["']\s*([\d.]+)(?:px)?\s*["']""", tag)
    if w and h:
        pair = w.group(1), h.group(1)
    else:
        v = re.search(r"""viewBox=["']\s*[\d.-]+[\s,]+[\d.-]+[\s,]+([\d.]+)[\s,]+([\d.]+)""", tag, re.I)
        if not v:
            return 0, 0
        pair = v.group(1), v.group(2)
    try:
        return int(float(pair[0])), int(float(pair[1]))
    except ValueError:
        return 0, 0


def sniff(b):
    """
    ดูส่วนต้นของไฟล์ คืน (ชนิด, กว้าง, สูง)
    ชนิดเป็นนามสกุลรูป "html" ถ้าเป็นหน้าเว็บ หรือ "" ถ้าไม่รู้จัก · กว้าง/สูงเป็น 0 ถ้าอ่านไม่ได้
    """
    b = b or b""
    try:
        if b[:8] == b"\x89PNG\r\n\x1a\n":
            return ("png",) + (struct.unpack(">II", b[16:24]) if len(b) >= 24 else (0, 0))
        if b[:3] == b"\xff\xd8\xff":
            return ("jpg",) + _jpeg_size(b)
        if b[:6] in (b"GIF87a", b"GIF89a"):
            return ("gif",) + (struct.unpack("<HH", b[6:10]) if len(b) >= 10 else (0, 0))
        if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
            kind = b[12:16]
            if kind == b"VP8X" and len(b) >= 30:
                return "webp", 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
            if kind == b"VP8 " and len(b) >= 30:
                w, h = struct.unpack("<HH", b[26:30])
                return "webp", w & 0x3FFF, h & 0x3FFF
            if kind == b"VP8L" and len(b) >= 25:
                n = int.from_bytes(b[21:25], "little")
                return "webp", (n & 0x3FFF) + 1, ((n >> 14) & 0x3FFF) + 1
            return "webp", 0, 0
        if b[4:8] == b"ftyp":
            brands = b[8:40]
            kind = "avif" if b"avif" in brands or b"avis" in brands else \
                "heic" if re.search(rb"hei[cxms]|hevc|mif1", brands) else ""
            if kind:
                best = (0, 0)
                for m in re.finditer(b"ispe", b[:65536]):
                    at = m.end() + 4
                    if at + 8 <= len(b):
                        w, h = struct.unpack(">II", b[at:at + 8])
                        if w * h > best[0] * best[1] and w < 65536 and h < 65536:
                            best = (w, h)
                return (kind,) + best
        if b[:4] == b"\x00\x00\x01\x00" and len(b) >= 22:
            best = (0, 0)
            for i in range(min(b[4] + b[5] * 256, 20)):
                at = 6 + i * 16
                if at + 2 > len(b):
                    break
                w, h = b[at] or 256, b[at + 1] or 256
                if w * h > best[0] * best[1]:
                    best = (w, h)
            return ("ico",) + best
        if b[:2] == b"BM" and len(b) >= 26:
            w, h = struct.unpack("<ii", b[18:26])
            return "bmp", abs(w), abs(h)
        if b[:4] in (b"II*\x00", b"MM\x00*"):
            return "tif", 0, 0
    except struct.error:
        return "", 0, 0
    head = b[:4096].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if re.match(rb"<!doctype html|<html|<head|<body", head):
        return "html", 0, 0
    if b"<svg" in head:
        return ("svg",) + _svg_size(b[:8192])
    return "", 0, 0
