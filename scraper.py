# -*- coding: utf-8 -*-
"""
scraper.py — เครื่องมือสแกนรูปภาพเชิงลึก

ระดับการสแกน
  1  มาตรฐาน  : แท็ก HTML ทั้งหมด (img / srcset / picture / meta / icon / inline CSS / ลิงก์ตรง)
  2  ละเอียด   : + ไฟล์ CSS ภายนอก, สคริปต์และ JSON-LD, noscript, SVG, แอตทริบิวต์ data-* ทุกตัว
  3  ลึกที่สุด  : + iframe, หน้าย่อยในโดเมนเดียวกัน, สืบค้นไฟล์ต้นฉบับความละเอียดสูง,
                  ตรวจสอบทุกลิงก์แบบขนานและตัดลิงก์เสียทิ้ง
"""

import json
import queue
import re
import mimetypes
import threading
import time
from array import array
from bisect import bisect_left
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse, urlunparse, unquote, parse_qsl, urlencode

import requests
from bs4 import BeautifulSoup

# ------------------------------------------------------------------ ค่าคงที่

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

IMAGE_EXTS = {
    "jpg", "jpeg", "jfif", "png", "gif", "webp", "avif",
    "bmp", "svg", "ico", "tiff", "tif", "heic", "apng",
}

TIMEOUT = 20
MAX_BYTES = 10 * 1024 * 1024
MAX_ASSETS = 24          # จำนวนไฟล์ CSS/JS ภายนอกสูงสุดต่อหน้า
MAX_PAGES = 12           # จำนวนหน้าสูงสุดในการสแกนระดับ 3
MAX_VERIFY = 400         # จำนวนลิงก์สูงสุดที่ตรวจสอบ
WORKERS = 12
TRACE_FOUND_MAX = 1500   # ส่งบรรทัดโค้ดของลิงก์ที่พบไปหน้าต่างโค้ดได้มากสุดเท่านี้ต่อการค้นหา
PING_EVERY = 15          # ไม่มีอะไรใหม่นานเท่านี้ (วินาที) ให้ส่งสัญญาณกันสายหลุด

RE_URL_IN_TEXT = re.compile(
    r"""(?:https?:)?\\?/\\?/[^\s"'<>()\\]+?\.(?:%s)(?:\?[^\s"'<>()]*)?"""
    % "|".join(IMAGE_EXTS), re.I)
RE_PATH_IN_TEXT = re.compile(
    r"""["'](\\?/[^"'\s<>]+?\.(?:%s)(?:\?[^"']*)?)["']"""
    % "|".join(IMAGE_EXTS), re.I)
RE_CSS_URL = re.compile(r"""url\(\s*(['"]?)(.*?)\1\s*\)""", re.I | re.S)
RE_CSS_IMPORT = re.compile(r"""@import\s+(?:url\()?\s*['"]([^'"]+)['"]""", re.I)

SIZE_PARAMS = {"w", "h", "width", "height", "size", "resize", "fit", "crop",
               "quality", "q", "dpr", "sharp", "s", "maxwidth", "maxheight",
               "thumb", "thumbnail", "scale", "zoom"}


class ScrapeError(Exception):
    """ข้อผิดพลาดที่ต้องการแสดงให้ผู้ใช้เห็นโดยตรง"""


# ------------------------------------------------------------------ ยูทิลิตี้

def normalize_url(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise ScrapeError("กรุณาระบุที่อยู่เว็บไซต์")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        raw = "https://" + raw
    p = urlparse(raw)
    if p.scheme not in ("http", "https"):
        raise ScrapeError("รองรับเฉพาะที่อยู่ที่ขึ้นต้นด้วย http:// หรือ https://")
    if not p.netloc:
        raise ScrapeError("รูปแบบที่อยู่เว็บไซต์ไม่ถูกต้อง")
    return raw


_JSON_ESCAPE = re.compile(r"\\u00([2-7][0-9a-fA-F])")


def _unescape(m):
    c = int(m.group(1), 16)
    return chr(c) if 0x21 <= c <= 0x7e else m.group(0)


def clean_candidate(u: str) -> str:
    """ล้าง escape sequence ที่พบในสคริปต์ เช่น \\/  \\u002F และ \\u0026"""
    if not u:
        return ""
    u = u.strip().strip('"\'')
    u = u.replace("\\/", "/")
    u = re.sub(r"\\u002[fF]", "/", u)
    # อักขระอื่นที่ JSON เข้ารหัสไว้ เช่น \u0026 แทนเครื่องหมาย & ในพารามิเตอร์
    # เคยพลาดมาแล้ว ลิงก์รูปจาก YouTube ติด \u0026 ไปทั้งเส้น คัดลอกไปเปิดก็เพี้ยน บางรูปถูกตัดทิ้งเป็นลิงก์เสีย
    u = _JSON_ESCAPE.sub(_unescape, u)
    u = re.sub(r"&amp;", "&", u)
    if u.startswith("//"):
        u = "https:" + u
    return u


def guess_ext(url: str) -> str:
    if url.startswith("data:"):
        mime = url[5:].split(";", 1)[0].split(",", 1)[0]
        return (mimetypes.guess_extension(mime or "") or "").lstrip(".").lower()
    p = urlparse(url)
    m = re.search(r"\.([A-Za-z0-9]{2,5})$", unquote(p.path))
    if m and m.group(1).lower() in IMAGE_EXTS:
        return m.group(1).lower()
    for k, v in parse_qsl(p.query):
        if k.lower() in ("format", "fm", "ext") and v.lower() in IMAGE_EXTS:
            return v.lower()
    return ""


def looks_like_image(url: str) -> bool:
    return url.startswith("data:image/") or guess_ext(url) != ""


def filename_of(url: str) -> str:
    if url.startswith("data:"):
        return "inline-image"
    name = unquote(urlparse(url).path).rstrip("/").split("/")[-1]
    return name or urlparse(url).netloc


def same_site(a: str, b: str) -> bool:
    ha, hb = urlparse(a).netloc.lower(), urlparse(b).netloc.lower()
    ha, hb = ha.split(":")[0], hb.split(":")[0]
    if ha == hb:
        return True
    pa, pb = ha.split("."), hb.split(".")
    return len(pa) > 1 and len(pb) > 1 and pa[-2:] == pb[-2:]


def parse_srcset(value: str):
    out = []
    for part in (value or "").split(","):
        part = part.strip()
        if not part:
            continue
        bits = part.split()
        out.append((bits[0], bits[1] if len(bits) > 1 else ""))
    return out


# ------------------------------------------------------- การเดาไฟล์ต้นฉบับ

def original_candidates(url: str):
    """สร้างรายการ URL ที่น่าจะเป็นไฟล์ต้นฉบับความละเอียดสูงกว่า"""
    if url.startswith("data:"):
        return []
    out, p = [], urlparse(url)
    path, query = p.path, p.query

    def build(new_path, new_query):
        cand = urlunparse((p.scheme, p.netloc, new_path, p.params, new_query, ""))
        if cand != url:
            out.append(cand)

    # 1) ตัดพารามิเตอร์ย่อขนาดออกจาก query string
    if query:
        kept = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True)
                if k.lower() not in SIZE_PARAMS]
        if len(kept) != len(parse_qsl(query, keep_blank_values=True)):
            build(path, urlencode(kept))

    # 2) รูปแบบ WordPress / ทั่วไป: name-800x600.jpg → name.jpg
    m = re.sub(r"[-_]\d{2,5}x\d{2,5}(?=\.\w{2,5}$)", "", path)
    if m != path:
        build(m, query)

    # 3) คำต่อท้ายบอกขนาด: name_small.jpg / name-thumb.jpg
    m = re.sub(r"[-_](?:thumb|thumbnail|small|medium|mini|tiny|preview|"
               r"low|sm|md|s|m)(?=\.\w{2,5}$)", "", path, flags=re.I)
    if m != path:
        build(m, query)

    # 4) โฟลเดอร์บอกขนาด: /thumb/ /thumbs/ /small/ /preview/
    m = re.sub(r"/(?:thumbs?|thumbnails?|small|preview|resize[d]?|cache)/",
               "/", path, flags=re.I)
    if m != path:
        build(m, query)

    # 5) MediaWiki: /thumb/a/ab/File.jpg/220px-File.jpg → /a/ab/File.jpg
    m = re.match(r"^(.*)/thumb(/.+?)/[^/]+$", path)
    if m:
        build(m.group(1) + m.group(2), query)

    # 6) เส้นทางที่ฝังขนาดไว้: /w_300,h_200/ (Cloudinary) หรือ /300x200/
    m = re.sub(r"/(?:[wh]_\d+[,/]?)+(?=/)", "/", path)
    m = re.sub(r"/\d{2,4}x\d{2,4}(?=/)", "", m)
    if m != path:
        build(m, query)

    # 7) Google/Blogger: =s320-c หรือ /s320/
    m = re.sub(r"=[sw]\d+(?:-c)?$", "=s0", path)
    if m != path:
        build(m, query)
    m = re.sub(r"/s\d{2,4}(?:-c)?/", "/s0/", path)
    if m != path:
        build(m, query)

    seen, uniq = set(), []
    for c in out:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq[:4]


# ------------------------------------------------------------------ เครือข่าย

def _session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "th,en-US;q=0.9,en;q=0.8",
    })
    return s


def decode_text(content: bytes, content_type: str = "") -> str:
    enc = ""
    m = re.search(r"charset=([\w\-]+)", content_type or "", re.I)
    if m:
        enc = m.group(1)
    if not enc:
        m = re.search(rb"""charset=["']?([\w\-]+)""", content[:4096], re.I)
        if m:
            enc = m.group(1).decode("ascii", "ignore")
    for c in (enc, "utf-8", "cp874", "latin-1"):
        if not c:
            continue
        try:
            return content.decode(c)
        except (UnicodeDecodeError, LookupError):
            continue
    return content.decode("utf-8", errors="replace")


def _ascii_url(u):
    """ส่วนหัวคำขอส่งได้แค่อักขระละติน ลิงก์ที่มีอักษรอื่น (เช่น ā หรือภาษาไทย) ต้องเข้ารหัส %XX ก่อน
    ไม่งั้นทั้งการค้นหาล้มเหลวเพราะรูปเดียว"""
    return requests.utils.requote_uri(u)


def fetch_text(sess, url, referer=None, raise_on_error=False, meta=None):
    """คืน (ข้อความ, url สุดท้าย, content-type) — คืน None ถ้าไม่ใช่ข้อความ
    meta: ส่ง dict มาถ้าอยากรู้สถานะ ขนาด หรือสาเหตุที่ดึงไม่ได้ (ใช้แสดงในหน้าต่างโค้ด)"""
    meta = {} if meta is None else meta
    headers = {"Referer": _ascii_url(referer)} if referer else {}
    try:
        r = sess.get(url, timeout=TIMEOUT, allow_redirects=True,
                     stream=True, headers=headers)
    except requests.exceptions.SSLError:
        meta["error"] = "ใบรับรองความปลอดภัยไม่ถูกต้อง"
        if raise_on_error:
            raise ScrapeError("เชื่อมต่อไม่สำเร็จ: ใบรับรองความปลอดภัยของปลายทางไม่ถูกต้อง")
        return None, url, ""
    except requests.exceptions.Timeout:
        meta["error"] = "ตอบกลับช้าเกินกำหนด"
        if raise_on_error:
            raise ScrapeError("เชื่อมต่อไม่สำเร็จ: ปลายทางตอบกลับช้าเกินกำหนด")
        return None, url, ""
    except requests.exceptions.RequestException:
        meta["error"] = "เชื่อมต่อไม่ได้"
        if raise_on_error:
            raise ScrapeError("เชื่อมต่อไม่สำเร็จ: ไม่พบเซิร์ฟเวอร์ปลายทาง หรือถูกปฏิเสธการเชื่อมต่อ")
        return None, url, ""

    ctype = r.headers.get("Content-Type", "")
    meta["status"], meta["ctype"] = r.status_code, ctype
    if r.status_code >= 400:
        r.close()
        if raise_on_error:
            raise ScrapeError(f"ปลายทางตอบกลับสถานะ {r.status_code} — "
                              f"อาจต้องเข้าสู่ระบบ หรือหน้าดังกล่าวไม่มีอยู่")
        return None, r.url, ctype
    if "image/" in ctype:
        r.close()
        return None, r.url, ctype

    data = r.raw.read(MAX_BYTES, decode_content=True)
    meta["bytes"] = len(data)
    final = r.url
    r.close()
    return decode_text(data, ctype), final, ctype


def head_info(url, sess=None):
    s = sess or _session()
    try:
        r = s.head(url, timeout=12, allow_redirects=True,
                   headers={"Referer": _ascii_url(url)})
        if r.status_code >= 400 or "Content-Length" not in r.headers:
            r = s.get(url, timeout=12, allow_redirects=True, stream=True,
                      headers={"Referer": _ascii_url(url), "Range": "bytes=0-0"})
            r.close()
    except requests.exceptions.RequestException:
        return {"ok": False, "status": 0, "bytes": None, "content_type": ""}

    size = r.headers.get("Content-Length")
    rng = r.headers.get("Content-Range", "")
    if rng and "/" in rng:
        tail = rng.split("/")[-1]
        size = tail if tail.isdigit() else size
    ctype = r.headers.get("Content-Type", "")
    return {
        "ok": r.status_code < 400 and (not ctype or "image" in ctype
                                       or "octet-stream" in ctype),
        "status": r.status_code,
        "bytes": int(size) if size and str(size).isdigit() else None,
        "content_type": ctype,
        "final_url": r.url,
    }


# ------------------------------------------------------- ตัวดึงจากเนื้อหา

# ตัวดึงแต่ละตัวคืนทั้งข้อความดิบตามที่เขียนไว้ในโค้ดและที่อยู่ที่ถอดเสร็จแล้ว
# ข้อความดิบใช้ชี้ให้ผู้ใช้เห็นในหน้าต่างโค้ดว่าเจอลิงก์ตรงไหน และถอดอะไรออกไปบ้าง

def _css_hits(text, base):
    """(ตำแหน่ง, ข้อความดิบ, ที่อยู่เต็ม) ของรูปใน url(...) ของ CSS"""
    for m in RE_CSS_URL.finditer(text or ""):
        u = clean_candidate(m.group(2))
        if u and not u.startswith("#") and (looks_like_image(u) or u.startswith("data:image/")):
            yield m.start(2), m.group(2), urljoin(base, u)


def urls_from_css(text, base):
    return [u for _, _, u in _css_hits(text, base)]


def imports_from_css(text, base):
    return [urljoin(base, m.group(1)) for m in RE_CSS_IMPORT.finditer(text or "")]


def _script_hits(text, base):
    """(ตำแหน่ง, ข้อความดิบ, ที่อยู่เต็ม) ของลิงก์รูปที่ฝังอยู่ในสคริปต์"""
    for m in RE_URL_IN_TEXT.finditer(text or ""):
        u = clean_candidate(m.group(0))
        if u.startswith("//"):
            u = "https:" + u
        yield m.start(), m.group(0), urljoin(base, u)
    for m in RE_PATH_IN_TEXT.finditer(text or ""):
        yield m.start(1), m.group(1), urljoin(base, clean_candidate(m.group(1)))


def urls_from_script(text, base):
    return [u for _, _, u in _script_hits(text, base)]


def _jsonld_hits(text, base):
    """(ข้อความดิบ, ที่อยู่เต็ม) ของรูปในข้อมูล JSON"""
    out = []
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return out

    keys = {"image", "thumbnailurl", "contenturl", "logo", "photo",
            "primaryimageofpage", "screenshot", "images"}

    def walk(node, in_image_key=False):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k.lower() in keys)
        elif isinstance(node, list):
            for v in node:
                walk(v, in_image_key)
        elif isinstance(node, str):
            u = clean_candidate(node)
            if u.startswith(("http://", "https://", "/")) and (in_image_key or looks_like_image(u)):
                out.append((node, urljoin(base, u)))

    walk(data)
    return out


def urls_from_jsonld(text, base):
    return [u for _, u in _jsonld_hits(text, base)]


# ------------------------------------------------------- หน้าต่างโค้ด

_NEWLINE = re.compile("\n")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _spellings(code):
    """ข้อความเดียวกันอาจถูกเขียนไว้ในโค้ดหลายแบบ เช่น &amp; ใน HTML หรือ \\/ ใน JSON"""
    out = [code]
    for v in (code.replace("&", "&amp;"), code.replace("/", "\\/")):
        if v not in out:
            out.append(v)
    return out


class _Doc:
    """
    ไฟล์ต้นทางหนึ่งไฟล์ (หน้าเว็บ CSS หรือ JS) ที่กำลังอ่าน
    ใช้หาว่าลิงก์รูปที่พบอยู่บรรทัดไหน แล้วตัดเฉพาะช่วงนั้นไปแสดง
    """

    def __init__(self, name, text, url="", lang="html", id=0):
        self.name = name
        self.text = text or ""
        self.url = url or name
        self.lang = lang         # html, css หรือ js ใช้เลือกสีของโค้ด
        self.id = id             # หน้าเว็บใช้เลขนี้แยกว่าบรรทัดไหนเป็นของไฟล์ไหน
        self.told = False        # ส่งหัวไฟล์ไปที่หน้าต่างโค้ดแล้วหรือยัง
        self._nl = None

    def _lines(self):
        if self._nl is None:
            self._nl = array("q", (m.start() for m in _NEWLINE.finditer(self.text)))
        return self._nl

    def line_count(self):
        return len(self._lines()) + 1

    def offset(self, line, col=0):
        """ตำแหน่งในไฟล์ของบรรทัดและคอลัมน์ที่ตัวอ่าน HTML บอกมา"""
        nl = self._lines()
        k = min(max(int(line) - 1, 0), len(nl))
        return (nl[k - 1] + 1 if k else 0) + max(int(col or 0), 0)

    def locate(self, code, el=None, at=None):
        """ตำแหน่งของข้อความดิบในไฟล์ คืน (ตำแหน่ง, ความยาว) หรือ (-1, 0) ถ้าหาไม่เจอ
        at: ตำแหน่งที่รู้อยู่แล้ว  el: แท็กที่พบ ใช้เริ่มหาจากตรงแท็กนั้น"""
        code = (code or "")[:300]
        if not code:
            return -1, 0
        t = self.text
        if at is not None and t.startswith(code, at):
            return at, len(code)
        start = 0
        line = getattr(el, "sourceline", None)
        if line:
            start = self.offset(line, getattr(el, "sourcepos", 0))
        for v in _spellings(code):
            i = t.find(v, start)
            if i < 0 and start:
                i = t.find(v)
            if i >= 0:
                return i, len(v)
        return -1, 0

    def peek(self, pos, size, before=44, after=60, most=110):
        """บรรทัดโค้ดรอบตำแหน่งที่พบ ในรูปแบบที่ render.code_html ใช้
        ตัดมาเฉพาะช่วงรอบ ๆ เพราะไฟล์ที่ถูกย่อมักยาวเป็นแสนตัวอักษรในบรรทัดเดียว"""
        t, nl = self.text, self._lines()
        k = bisect_left(nl, pos)
        ls = nl[k - 1] + 1 if k else 0
        le = nl[k] if k < len(nl) else len(t)
        a = max(ls, pos - before)
        while a < pos and t[a] in " \t":         # ไม่เริ่มบรรทัดด้วยช่องว่างของการย่อหน้า
            a += 1
        show = min(size, most)
        b = min(le, pos + show + (after if size <= most else 0))
        return {
            "t": _CONTROL.sub(" ", t[a:b]),
            "n": k + 1,
            "col": pos - ls + 1,
            "hit": [pos - a, pos - a + show],
            "ca": a > ls and (a - ls > 256 or bool(t[ls:a].strip())),
            "cb": b < le,
        }


def _row_lang(doc, source, el):
    """ภาษาของบรรทัดที่พบ ใช้เลือกสีของโค้ด
    สคริปต์และสไตล์ที่ฝังอยู่ในหน้าเว็บ เป็นโค้ดคนละภาษากับตัวหน้าเว็บ"""
    if source == "json-ld":
        return "json"
    if source == "script":
        return "js"
    if source == "css" and getattr(el, "name", "") == "style":
        return "css"
    return doc.lang if doc is not None else "html"


class _Stopped(Exception):
    """ผู้ใช้กดหยุดหรือปิดหน้าไปแล้ว ไม่ต้องค้นต่อ"""


# ------------------------------------------------------------------ ตัวหลัก

class Scanner:
    def __init__(self, level=2, include_data_uri=False, follow_pages=False,
                 find_originals=True, verify=True, trace=None, stop=None):
        """
        trace: ฟังก์ชันรับเหตุการณ์ของหน้าต่างโค้ด (ไม่ส่งมาก็ไม่ต้องเตรียมอะไรเพิ่ม)
        stop:  threading.Event ที่ถูกตั้งเมื่อผู้ใช้เลิกรอ ตัวค้นหาจะหยุดที่จุดตรวจถัดไป
        """
        self.level = int(level)
        self.include_data_uri = include_data_uri
        self.follow_pages = follow_pages and self.level >= 3
        self.find_originals = find_originals and self.level >= 3
        self.verify = verify
        self.sess = _session()
        self.records = OrderedDict()
        self.stats = {"pages": 0, "css": 0, "scripts": 0, "iframes": 0,
                      "checked": 0, "removed": 0, "originals": 0}
        self.trace = trace
        self.stop = stop
        self.t0 = time.monotonic()
        self._doc = None
        self._docs = 0
        self._told_found = 0

    # ---- หน้าต่างโค้ด
    def _emit(self, ev):
        ev["t"] = round(time.monotonic() - self.t0, 2)
        self.trace(ev)

    def check(self):
        """จุดตรวจ ถ้าผู้ใช้เลิกรอแล้วให้หยุดตรงนี้"""
        if self.stop is not None and self.stop.is_set():
            raise _Stopped()

    def use(self, name, text, url="", lang="html"):
        """เริ่มอ่านไฟล์ใหม่ ลิงก์ที่พบหลังจากนี้จะชี้บรรทัดในไฟล์นี้"""
        if not self.trace:
            self._doc = None
            return
        self._docs += 1
        self._doc = _Doc(name, text, url, lang, self._docs)

    def get(self, url, referer=None, kind="page", raise_on_error=False):
        """ดึงข้อความหนึ่งไฟล์ แล้วรายงานผลลงหน้าต่างโค้ด"""
        self.check()
        meta, began = {}, time.monotonic()
        try:
            return fetch_text(self.sess, url, referer=referer,
                              raise_on_error=raise_on_error, meta=meta)
        finally:
            if self.trace:
                self._emit(dict(meta, k="get", kind=kind, url=url,
                                ms=int((time.monotonic() - began) * 1000)))

    def _tell_found(self, url, source, code, el, at):
        """ส่งบรรทัดโค้ดตรงที่พบลิงก์นี้ไปที่หน้าต่างโค้ด"""
        self._told_found += 1
        if self._told_found > TRACE_FOUND_MAX:
            if self._told_found == TRACE_FOUND_MAX + 1:
                self._emit({"k": "more"})
            return
        code = str(code or "")
        doc, row = self._doc, None
        if doc is not None:
            if not doc.told:
                doc.told = True
                self._emit({"k": "doc", "id": doc.id, "name": doc.name, "url": doc.url[:500],
                            "lang": doc.lang, "lines": doc.line_count(),
                            "bytes": len(doc.text)})
            pos, size = doc.locate(code, el, at)
            if pos >= 0:
                row = doc.peek(pos, size)
                code = doc.text[pos:pos + size]      # ตามที่เขียนไว้จริงในไฟล์
        self._emit({"k": "found", "doc": doc.id if doc else 0, "lang": _row_lang(doc, source, el),
                    "row": row, "code": code[:300], "url": url[:500],
                    "source": source, "count": len(self.records)})

    # ---- เก็บผลลัพธ์
    def add(self, raw, source, base, alt="", w="", h="", srcset="", page="",
            code=None, el=None, at=None):
        """
        code: ข้อความตามที่เขียนไว้ในโค้ด ถ้าต่างจาก raw (เช่นก่อนถอด \\/ หรือก่อนต่อโดเมน)
        el, at: แท็กหรือตำแหน่งในไฟล์ที่พบ ใช้ชี้บรรทัดในหน้าต่างโค้ด
        """
        u = clean_candidate(raw)
        if not u or u.startswith(("javascript:", "about:", "mailto:", "#")):
            return
        if u.startswith("data:"):
            if not (self.include_data_uri and u.startswith("data:image/")):
                return
            full = u[:200000]
        else:
            try:
                full = urljoin(base, u)
            except ValueError:
                return
            if urlparse(full).scheme not in ("http", "https"):
                return
            full = full.split("#")[0]

        if full in self.records:
            rec = self.records[full]
            if alt and not rec["alt"]:
                rec["alt"] = alt.strip()[:300]
            if w and not rec["width"]:
                rec["width"], rec["height"] = str(w), str(h)
            return

        self.records[full] = {
            "url": full,
            "source": source,
            "alt": (alt or "").strip()[:300],
            "filename": filename_of(full),
            "ext": guess_ext(full) or "-",
            "width": str(w or ""),
            "height": str(h or ""),
            "srcset": srcset or "",
            "host": urlparse(full).netloc,
            "page": page,
        }
        if self.trace:
            self._tell_found(full, source, raw if code is None else code, el, at)

    # ---- สแกน HTML หนึ่งหน้า
    def scan_html(self, html, base, page_url, progress=None):
        soup = BeautifulSoup(html, "html.parser")
        p = urlparse(page_url)
        self.use(p.netloc + (p.path if p.path not in ("", "/") else ""), html, page_url, "html")
        bt = soup.find("base", href=True)
        if bt:
            base = urljoin(base, bt["href"].strip())

        # --- ระดับ 1 : แท็กรูปโดยตรง
        for img in soup.find_all("img"):
            alt = img.get("alt", "")
            w, h = img.get("width", ""), img.get("height", "")
            ss = img.get("srcset") or img.get("data-srcset") or ""
            self.add(img.get("src"), "img", base, alt, w, h, ss, page_url, el=img)
            for u, _ in parse_srcset(ss):
                self.add(u, "srcset", base, alt, "", "", ss, page_url, el=img)
            for k, v in img.attrs.items():
                if k.startswith("data-") and isinstance(v, str) and v.strip():
                    if looks_like_image(v) or v.startswith(("http", "/")):
                        self.add(v, "lazy", base, alt, w, h, "", page_url, el=img)

        for s in soup.find_all("source"):
            ss = s.get("srcset") or s.get("data-srcset") or ""
            for u, _ in parse_srcset(ss):
                self.add(u, "picture", base, "", "", "", ss, page_url, el=s)
            self.add(s.get("src"), "picture", base, page=page_url, el=s)

        for meta in soup.find_all("meta"):
            key = (meta.get("property") or meta.get("name") or "").lower()
            if key in ("og:image", "og:image:url", "og:image:secure_url", "image",
                       "twitter:image", "twitter:image:src", "thumbnail",
                       "msapplication-tileimage", "itemprop"):
                self.add(meta.get("content"), "meta", base, page=page_url, el=meta)

        for link in soup.find_all("link", href=True):
            rel = " ".join(link.get("rel") or []).lower()
            if "icon" in rel or "image_src" in rel or "preload" in rel:
                if "icon" in rel or looks_like_image(link["href"]):
                    self.add(link["href"], "icon", base, page=page_url, el=link)

        for el in soup.find_all(style=True):
            for _, raw, u in _css_hits(el["style"], base):
                self.add(u, "css", base, page=page_url, code=raw, el=el)

        for a in soup.find_all("a", href=True):
            if looks_like_image(a["href"]):
                self.add(a["href"], "link", base,
                         a.get_text(strip=True)[:120], page=page_url, el=a)

        if self.level < 2:
            return soup, base

        # --- ระดับ 2 : เนื้อหาที่ซ่อนอยู่
        for tag in soup.find_all(["object", "embed", "video", "audio",
                                  "input", "track", "iframe"]):
            for attr in ("src", "data", "poster", "href"):
                v = tag.get(attr)
                if v and looks_like_image(v):
                    self.add(v, tag.name, base, page=page_url, el=tag)

        for im in soup.find_all(["image", "use"]):
            v = im.get("href") or im.get("xlink:href")
            if v:
                self.add(v, "svg", base, page=page_url, el=im)

        for ns in soup.find_all("noscript"):
            inner = BeautifulSoup(ns.decode_contents(), "html.parser")
            for img in inner.find_all("img"):
                self.add(img.get("src"), "noscript", base,
                         img.get("alt", ""), page=page_url, el=ns)
                for u, _ in parse_srcset(img.get("srcset") or ""):
                    self.add(u, "noscript", base, page=page_url, el=ns)

        # แอตทริบิวต์ data-* บนทุกแท็ก
        for el in soup.find_all(True):
            for k, v in el.attrs.items():
                if not k.startswith("data-") or not isinstance(v, str):
                    continue
                v = v.strip()
                if len(v) > 4 and looks_like_image(v) and not v.startswith("data:"):
                    self.add(v, "data-attr", base, page=page_url, el=el)
                elif v.startswith("[") or v.startswith("{"):
                    for raw, u in _jsonld_hits(v, base):
                        self.add(u, "data-attr", base, page=page_url, code=raw, el=el)

        # <style> ภายในหน้า
        for st in soup.find_all("style"):
            for _, raw, u in _css_hits(st.get_text(), base):
                self.add(u, "css", base, page=page_url, code=raw, el=st)

        # <script> ภายในหน้า + JSON-LD
        for sc in soup.find_all("script"):
            stype = (sc.get("type") or "").lower()
            body = sc.string or sc.get_text() or ""
            if not body.strip():
                continue
            if "json" in stype:
                for raw, u in _jsonld_hits(body, base):
                    self.add(u, "json-ld", base, page=page_url, code=raw, el=sc)
            for _, raw, u in _script_hits(body, base):
                self.add(u, "script", base, page=page_url, code=raw, el=sc)

        # ไฟล์ CSS / JS ภายนอก
        assets = []
        for lk in soup.find_all("link", href=True):
            rel = " ".join(lk.get("rel") or []).lower()
            if "stylesheet" in rel:
                assets.append(("css", urljoin(base, lk["href"])))
        for sc in soup.find_all("script", src=True):
            assets.append(("js", urljoin(base, sc["src"])))

        for kind, aurl in assets[:MAX_ASSETS]:
            if not same_site(aurl, page_url) and kind == "js":
                continue      # ข้ามสคริปต์ของบุคคลที่สาม (โฆษณา/สถิติ)
            if progress:
                progress("asset", f"อ่านไฟล์ {kind.upper()}: {filename_of(aurl)}")
            text, furl, _ = self.get(aurl, referer=page_url, kind=kind)
            if not text:
                continue
            self.use(filename_of(furl), text, furl, kind)
            if kind == "css":
                self.stats["css"] += 1
                for at, raw, u in _css_hits(text, furl):
                    self.add(u, "css-file", furl, page=page_url, code=raw, at=at)
                for imp in imports_from_css(text, furl)[:6]:
                    itext, iurl, _ = self.get(imp, referer=page_url, kind="css")
                    if itext:
                        self.stats["css"] += 1
                        self.use(filename_of(iurl), itext, iurl, "css")
                        for at, raw, u in _css_hits(itext, iurl):
                            self.add(u, "css-file", iurl, page=page_url, code=raw, at=at)
            else:
                self.stats["scripts"] += 1
                for at, raw, u in _script_hits(text, furl):
                    self.add(u, "js-file", furl, page=page_url, code=raw, at=at)

        return soup, base

    # ---- ตรวจสอบลิงก์แบบขนาน
    def verify_all(self, progress=None):
        targets = [u for u in self.records if not u.startswith("data:")][:MAX_VERIFY]
        if not targets:
            return {}
        done = [0]
        info = {}

        def work(u):
            self.check()
            r = head_info(u, self.sess)
            done[0] += 1
            if self.trace:
                self._emit({"k": "head", "url": u, "status": r.get("status"),
                            "bytes": r.get("bytes"), "ctype": r.get("content_type"),
                            "ok": r.get("ok"), "drop": self.level >= 3 and not r.get("ok")})
            if progress and done[0] % 5 == 0:
                progress("checking", f"ตรวจสอบลิงก์ {done[0]}/{len(targets)}")
            return u, r

        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            for u, r in ex.map(work, targets):
                info[u] = r
        self.stats["checked"] = len(targets)

        if self.level >= 3:
            for u, r in info.items():
                if not r.get("ok"):
                    self.records.pop(u, None)
                    self.stats["removed"] += 1
        return info

    # ---- สืบค้นไฟล์ต้นฉบับความละเอียดสูง
    def upgrade_originals(self, info, progress=None):
        pairs = []
        for u, rec in list(self.records.items()):
            if u.startswith("data:"):
                continue
            for cand in original_candidates(u):
                if cand not in self.records:
                    pairs.append((u, cand))
        pairs = pairs[:180]
        if not pairs:
            return info
        if progress:
            progress("original", f"สืบค้นไฟล์ต้นฉบับ {len(pairs)} รายการ")

        def work(pair):
            self.check()
            src, cand = pair
            return src, cand, head_info(cand, self.sess)

        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            for src, cand, r in ex.map(work, pairs):
                if not r.get("ok"):
                    continue
                base_bytes = (info.get(src) or {}).get("bytes")
                cand_bytes = r.get("bytes")
                better = (base_bytes is None or cand_bytes is None
                          or cand_bytes > base_bytes * 1.05)
                if not better:
                    continue
                old = self.records.get(src)
                if not old or cand in self.records:
                    continue
                self.records[cand] = {
                    **old, "url": cand, "source": "original",
                    "filename": filename_of(cand), "ext": guess_ext(cand) or "-",
                    "width": "", "height": "", "host": urlparse(cand).netloc,
                }
                info[cand] = r
                self.stats["originals"] += 1
                if self.trace:
                    self._emit({"k": "orig", "from": src, "to": cand,
                                "bytes": cand_bytes, "was": base_bytes})
        return info


# ------------------------------------------------------- จุดเข้าใช้งานหลัก

def scan_iter(url, level=2, include_data_uri=False, follow_pages=False,
              find_originals=True, verify=True, trace=False):
    """
    ตัวสร้าง (generator) คืนค่าเป็น tuple:
      ("progress", {stage, text})   ระหว่างทำงาน
      ("trace",    {k, t, ...})     สิ่งที่ตัวค้นหากำลังอ่านอยู่ (ส่งเฉพาะเมื่อขอ trace=True)
      ("ping",     {})              เงียบนานเกินไป ให้ส่งอะไรสักอย่างกันสายหลุด
      ("result",   {...})           เมื่อเสร็จสิ้น

    งานค้นหาทำในเธรดแยก ทุกเหตุการณ์จึงออกมาทันทีที่เกิด ไม่ต้องรอจบแต่ละขั้น
    เลิกอ่านกลางทาง (ผู้ใช้กดหยุดหรือปิดหน้า) งานในเธรดจะหยุดที่จุดตรวจถัดไป
    """
    box, stop, end = queue.Queue(), threading.Event(), object()

    def put(kind, payload):
        box.put((kind, payload))

    def work():
        try:
            _run(url, put, stop, trace, level=level, include_data_uri=include_data_uri,
                 follow_pages=follow_pages, find_originals=find_originals, verify=verify)
        except _Stopped:
            pass
        except BaseException as e:          # ส่งกลับไปให้ฝั่งที่รออยู่จัดการเหมือนเดิม
            box.put((end, e))
            return
        box.put((end, None))

    threading.Thread(target=work, name="scan", daemon=True).start()
    try:
        while True:
            try:
                kind, payload = box.get(timeout=PING_EVERY)
            except queue.Empty:
                yield "ping", {}
                continue
            if kind is end:
                if payload is not None:
                    raise payload
                return
            yield kind, payload
    finally:
        stop.set()


def _run(url, put, stop, trace, level=2, include_data_uri=False, follow_pages=False,
         find_originals=True, verify=True):
    """ขั้นตอนค้นหาทั้งหมด ส่งความคืบหน้าและผลลัพธ์ออกทาง put"""
    url = normalize_url(url)
    sc = Scanner(level, include_data_uri, follow_pages, find_originals, verify,
                 trace=(lambda ev: put("trace", ev)) if trace else None, stop=stop)

    def progress(stage, text):
        put("progress", {"stage": stage, "text": text})

    progress("connect", "กำลังเชื่อมต่อปลายทาง")

    html, final_url, ctype = sc.get(url, kind="page", raise_on_error=True)

    # กรณีผู้ใช้ใส่ที่อยู่ไฟล์รูปโดยตรง
    if html is None:
        rec = {
            "url": final_url, "source": "direct", "alt": "",
            "filename": filename_of(final_url), "ext": guess_ext(final_url) or "-",
            "width": "", "height": "", "srcset": "",
            "host": urlparse(final_url).netloc, "page": final_url,
        }
        info = {final_url: head_info(final_url, sc.sess)}
        put("result", {
            "page_url": final_url, "page_title": filename_of(final_url),
            "images": [rec], "info": info, "stats": sc.stats, "level": level,
            "elapsed": round(time.monotonic() - sc.t0, 2),
        })
        return

    title = ""
    pages_done, todo = set(), [final_url]
    page_html = {final_url: (html, final_url)}
    page_limit = MAX_PAGES if sc.level >= 3 else 1

    while todo:
        purl = todo.pop(0)
        if purl in pages_done or len(pages_done) >= page_limit:
            continue
        pages_done.add(purl)

        if purl in page_html:
            phtml, pbase = page_html[purl]
        else:
            progress("page", f"อ่านหน้า: {purl[:90]}")
            phtml, pbase, _ = sc.get(purl, referer=final_url, kind="page")
            if not phtml:
                continue

        progress("parse", f"วิเคราะห์โครงสร้างหน้า ({len(pages_done)})")
        soup, pbase = sc.scan_html(phtml, pbase, purl, progress=progress)
        sc.stats["pages"] += 1
        progress("found", f"พบลิงก์รูปภาพแล้ว {len(sc.records)} รายการ")

        if sc.level >= 3:
            # iframe ในโดเมนเดียวกัน
            for fr in soup.find_all("iframe", src=True):
                fsrc = urljoin(pbase, fr["src"])
                if same_site(fsrc, final_url) and fsrc not in pages_done:
                    sc.stats["iframes"] += 1
                    todo.append(fsrc)
            # หน้าย่อยในโดเมนเดียวกัน
            if sc.follow_pages:
                for a in soup.find_all("a", href=True):
                    nxt = urljoin(pbase, a["href"]).split("#")[0]
                    if (same_site(nxt, final_url) and nxt not in pages_done
                            and not looks_like_image(nxt) and nxt not in todo):
                        todo.append(nxt)

        if not title:
            t = soup.title.get_text(strip=True) if soup.title else ""
            title = t or urlparse(final_url).netloc

    info = {}
    if verify or sc.level >= 3:
        progress("verify", f"ตรวจสอบลิงก์ {min(len(sc.records), MAX_VERIFY)} รายการ")
        info = sc.verify_all(progress=progress)

    if sc.find_originals:
        progress("original", "สืบค้นไฟล์ต้นฉบับความละเอียดสูง")
        info = sc.upgrade_originals(info, progress=progress)

    put("result", {
        "page_url": final_url,
        "page_title": title or urlparse(final_url).netloc,
        "images": list(sc.records.values()),
        "info": info,
        "stats": sc.stats,
        "level": level,
        "elapsed": round(time.monotonic() - sc.t0, 2),
    })


def scan(url, **kw):
    """เวอร์ชันเรียกใช้แบบปกติ (ไม่สตรีม)"""
    out = None
    for kind, payload in scan_iter(url, **kw):
        if kind == "result":
            out = payload
    return out
