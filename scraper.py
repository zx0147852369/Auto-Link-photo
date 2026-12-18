# -*- coding: utf-8 -*-
"""
scraper.py — เครื่องมือสแกนรูปภาพเชิงลึก

ระดับการสแกน
  1  เร็ว       : ทุกรูปที่แสดงบนหน้า (img / srcset / picture / โหลดภายหลัง / พื้นหลัง / โปสเตอร์วิดีโอ / meta / icon)
  2  ปกติ      : + รูปที่ซ่อนในโค้ด สคริปต์ ข้อมูล JSON คอมเมนต์ แอตทริบิวต์ทุกตัว ไฟล์ CSS/JS
                   และลิงก์ที่ถูกเข้ารหัสหรือถูกตัวย่อรูปห่อไว้
  3  ลึกที่สุด  : + iframe, หน้าย่อยในโดเมนเดียวกัน, ไฟล์ประกอบของเว็บ, ทางเดาเพิ่มเติม,
                   สืบค้นไฟล์ต้นฉบับโดยวัดจากความกว้างสูงจริงของภาพ

ทุกระดับเปิดดูส่วนหัวของไฟล์จริง (เมื่อเปิดตรวจสอบไว้) ลิงก์ที่ไม่ใช่รูป ลิงก์เสีย
และรูปติดตามขนาดหนึ่งจุดจะถูกตัดออก ลิงก์ที่ได้จากการเดาจะนับก็ต่อเมื่อพิสูจน์แล้วว่าเป็นรูป
ความรู้เรื่องรูปแบบลิงก์ทั้งหมดอยู่ใน imagelinks.py
"""

import queue
import re
import threading
import time
from array import array
from bisect import bisect_left
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse, unquote

import certifi
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.ssl_ import create_urllib3_context

from imagelinks import (
    clean_candidate, could_be_image, css_hits, css_imports, fill_template, guess_ext, is_tracker,
    json_hits, looks_like_image, original_candidates, parse_srcset, sniff, text_hits, unwrap,
)

# ------------------------------------------------------------------ ค่าคงที่

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

TIMEOUT = 20
FILE_TIMEOUT = (6, 12)   # ไฟล์ประกอบของหน้า (CSS/JS) รอสั้นกว่าตัวหน้าเว็บ ไฟล์เดียวช้าจะได้ไม่ถ่วงทั้งหมด
MAX_BYTES = 10 * 1024 * 1024
MAX_ASSETS = {1: 0, 2: 24, 3: 60}        # จำนวนไฟล์ CSS/JS ภายนอกสูงสุดต่อหน้า แยกตามระดับ
MAX_GUESSES = {1: 40, 2: 160, 3: 500}    # จำนวนลิงก์ที่เดาได้สูงสุด แยกตามระดับ
MAX_PAGES = 20           # จำนวนหน้าสูงสุดในการสแกนระดับ 3
MAX_VERIFY = 800         # จำนวนลิงก์สูงสุดที่ตรวจสอบ
VERIFY_SECONDS = {1: 30, 2: 45, 3: 90}   # เวลาสูงสุดของขั้นตรวจ ครบแล้วเก็บเท่าที่รู้ ไม่ให้ผู้ใช้รอไม่จบ
ORIGINAL_SECONDS = 60
MAX_ORIGINALS = 300      # จำนวนรูปสูงสุดที่ไปสืบหาไฟล์ต้นฉบับ
PEEK = 65536             # อ่านส่วนต้นของไฟล์รูปเท่านี้ พอให้รู้ชนิดและความกว้างสูงจริง
WORKERS = 16
TRACE_FOUND_MAX = 1500   # ส่งบรรทัดโค้ดของลิงก์ที่พบไปหน้าต่างโค้ดได้มากสุดเท่านี้ต่อการค้นหา
PING_EVERY = 15          # ไม่มีอะไรใหม่นานเท่านี้ (วินาที) ให้ส่งสัญญาณกันสายหลุด

BUSY = frozenset((429, 500, 502, 503, 504))     # ปลายทางตอบไม่ไหวชั่วคราว ลองใหม่ได้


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


def filename_of(url: str) -> str:
    if url.startswith("data:"):
        return "inline-image"
    url = unwrap(url) or url            # ลิงก์ของตัวย่อรูป ใช้ชื่อไฟล์จริงที่ห่อไว้ข้างใน
    name = unquote(urlparse(url).path).rstrip("/").split("/")[-1]
    return name or urlparse(url).netloc


def same_site(a: str, b: str) -> bool:
    ha, hb = urlparse(a).netloc.lower(), urlparse(b).netloc.lower()
    ha, hb = ha.split(":")[0], hb.split(":")[0]
    if ha == hb:
        return True
    pa, pb = ha.split("."), hb.split(".")
    return len(pa) > 1 and len(pb) > 1 and pa[-2:] == pb[-2:]


# ------------------------------------------------------------------ เครือข่าย

def _tls():
    """ใบรับรองที่เชื่อถือได้ โหลดครั้งเดียวแล้วใช้ร่วมกันทุกการเชื่อมต่อ"""
    ctx = create_urllib3_context()
    ctx.load_verify_locations(certifi.where())
    return ctx


class _Pool(HTTPAdapter):
    """
    ปกติทุกการเชื่อมต่อใหม่จะโหลดรายชื่อใบรับรองทั้งชุดซ้ำ เปิดรูปพร้อมกัน 16 ใบจึงรอกันเอง
    จากใบละ 0.05 วินาทีกลายเป็นเกือบ 4 วินาที ใช้ชุดที่โหลดไว้แล้วแทน
    ยังตรวจใบรับรองและชื่อเว็บทุกครั้งเหมือนเดิม
    """
    shared = None

    def init_poolmanager(self, *args, **kwargs):
        if _Pool.shared is None:
            _Pool.shared = _tls()
        kwargs["ssl_context"] = _Pool.shared
        super().init_poolmanager(*args, **kwargs)

    def build_connection_pool_key_attributes(self, request, verify, cert=None):
        host, pool = super().build_connection_pool_key_attributes(request, verify, cert)
        if verify is True:
            pool.pop("ca_certs", None)
            pool.pop("ca_cert_dir", None)
        return host, pool

    def cert_verify(self, conn, url, verify, cert):
        super().cert_verify(conn, url, verify, cert)
        if verify is True:
            conn.ca_certs = conn.ca_cert_dir = None


def _session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "th,en-US;q=0.9,en;q=0.8",
    })
    pool = _Pool(pool_connections=32, pool_maxsize=32)
    s.mount("https://", pool)
    s.mount("http://", pool)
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


_NOT_TEXT = re.compile(r"^(?:image|video|audio|font)/|^application/(?:pdf|zip|gzip|x-rar|x-7z|x-msdownload|"
                       r"msword|octet-stream|vnd\.(?:android|openxml|ms-))", re.I)


def fetch_text(sess, url, referer=None, raise_on_error=False, timeout=TIMEOUT):
    """คืน (ข้อความ, url สุดท้าย, content-type) — คืน None ถ้าไม่ใช่ข้อความ"""
    headers = {"Referer": _ascii_url(referer)} if referer else {}
    try:
        r = sess.get(url, timeout=timeout, allow_redirects=True,
                     stream=True, headers=headers)
    except requests.exceptions.SSLError:
        if raise_on_error:
            raise ScrapeError("เชื่อมต่อไม่สำเร็จ: ใบรับรองความปลอดภัยของปลายทางไม่ถูกต้อง")
        return None, url, ""
    except requests.exceptions.Timeout:
        if raise_on_error:
            raise ScrapeError("เชื่อมต่อไม่สำเร็จ: ปลายทางตอบกลับช้าเกินกำหนด")
        return None, url, ""
    except requests.exceptions.RequestException:
        if raise_on_error:
            raise ScrapeError("เชื่อมต่อไม่สำเร็จ: ไม่พบเซิร์ฟเวอร์ปลายทาง หรือถูกปฏิเสธการเชื่อมต่อ")
        return None, url, ""

    ctype = r.headers.get("Content-Type", "")
    if r.status_code >= 400:
        r.close()
        if raise_on_error:
            raise ScrapeError(f"ปลายทางตอบกลับสถานะ {r.status_code} — "
                              f"อาจต้องเข้าสู่ระบบ หรือหน้าดังกล่าวไม่มีอยู่")
        return None, r.url, ctype
    if _NOT_TEXT.match(ctype):
        r.close()
        return None, r.url, ctype

    parts, size, end = [], 0, time.monotonic() + 30
    try:
        for part in r.iter_content(32768):
            parts.append(part)
            size += len(part)
            if size >= MAX_BYTES or time.monotonic() > end:
                break
    except requests.exceptions.RequestException:
        # สายหลุดกลางไฟล์ ใช้เท่าที่ได้มา ถ้าไม่ได้อะไรเลยถือว่าดึงไม่สำเร็จ
        if not parts:
            if raise_on_error:
                raise ScrapeError("เชื่อมต่อไม่สำเร็จ: ปลายทางตัดการเชื่อมต่อระหว่างส่งข้อมูล")
            return None, r.url, ctype
    final = r.url
    r.close()
    return decode_text(b"".join(parts)[:MAX_BYTES], ctype), final, ctype


def _peek(s, url, referer, timeout, most=PEEK, ranged=True):
    """เปิดดูส่วนต้นของไฟล์ คืน (คำตอบ, ข้อมูลส่วนต้น)"""
    headers = {"Referer": _ascii_url(referer), "Accept": "image/*,*/*;q=0.8", "Accept-Encoding": "identity"}
    if ranged:
        headers["Range"] = "bytes=0-%d" % (most - 1)
    r = s.get(url, timeout=timeout, allow_redirects=True, stream=True, headers=headers)
    data = b""
    try:
        if r.status_code < 400:
            for part in r.iter_content(16384):
                data += part
                if len(data) >= most:
                    break
    finally:
        r.close()
    return r, data


def head_info(url, sess=None, referer=None, timeout=12):
    """
    ดูว่าลิงก์นี้เป็นรูปจริงไหม โดยดูจากเนื้อไฟล์ ไม่ใช่แค่ที่ปลายทางบอก
    ok    เป็นรูปและเปิดได้     dead  แน่ใจแล้วว่าเปิดไม่ได้หรือไม่ใช่รูป     late  ปลายทางตอบช้าเกินไป ยังสรุปไม่ได้
    """
    s = sess or _session()
    out = {"ok": False, "status": 0, "bytes": None, "content_type": "", "width": None, "height": None}
    r, data = None, b""
    try:
        # เปิดแบบเดียวกับที่เบราว์เซอร์เปิดรูปจากหน้านั้นก่อน
        for ref in OrderedDict.fromkeys(x for x in (referer, url) if x):
            r, data = _peek(s, url, ref, timeout)
            if r.status_code in (400, 405, 416, 501):       # บางเว็บไม่รับการขออ่านเฉพาะส่วนต้น
                r, data = _peek(s, url, ref, timeout, ranged=False)
            if r.status_code not in (401, 403):
                break
        kind, w, h = sniff(data)
        if kind in ("jpg", "avif", "heic") and not w and len(data) >= PEEK:
            # ข้อมูลกล้องที่ฝังมายาวมาก ขนาดภาพอยู่ลึกกว่าที่อ่านมา
            more = _peek(s, url, referer or url, timeout, most=PEEK * 6)[1]
            kind, w, h = sniff(more) if len(more) > len(data) else (kind, w, h)
    except requests.exceptions.Timeout:
        return dict(out, late=True)
    except (requests.exceptions.RequestException, ValueError):
        return dict(out, dead=True)

    ctype = r.headers.get("Content-Type", "").lower()
    if kind == "svg" and "html" in ctype and not re.match(rb"\s*<(?:svg|\?xml)", data[:200]):
        kind = "html"
    size = r.headers.get("Content-Length")
    rng = r.headers.get("Content-Range", "")
    if "/" in rng:
        size = rng.split("/")[-1]
    size = int(size) if size and str(size).isdigit() else (len(data) if 0 < len(data) < PEEK else None)
    wait = r.headers.get("Retry-After") or ""
    good = r.status_code < 400
    ok = good and kind != "html" and size != 0 and bool(
        kind or not ctype or "image" in ctype or "octet-stream" in ctype)
    return {
        "ok": ok,
        "dead": r.status_code in (404, 410) or (good and not ok),
        "status": 200 if r.status_code == 206 else r.status_code,
        "bytes": size,
        "content_type": r.headers.get("Content-Type", ""),
        "final_url": r.url,
        "kind": kind,
        "width": w or None,
        "height": h or None,
        "wait": int(wait) if r.status_code == 429 and wait.isdigit() else 0,
    }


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

    def __init__(self, text, lang="html", id=0):
        self.text = text or ""
        self.lang = lang         # html, css หรือ js ใช้เลือกสีของโค้ด
        self.id = id             # ใช้ดูว่าบรรทัดที่พบติดกันมาจากไฟล์เดียวกันไหม
        self._nl = None

    def _lines(self):
        if self._nl is None:
            self._nl = array("q", (m.start() for m in _NEWLINE.finditer(self.text)))
        return self._nl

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

_IMG_TAG = re.compile(r"^(?:img|[\w-]+-(?:img|image|picture)|(?:img|image|picture)-[\w-]+)$", re.I)
_SRCSET = re.compile(r"\S\s+\d+(?:\.\d+)?[wx]\s*(?:,|$)")
_URL_START = re.compile(r"(?:https?:)?//|/(?!/)|\.{1,2}/", re.I)
_LAZY_SURE = frozenset((
    "data-src", "data-original", "data-lazy-src", "data-lazy", "data-original-src", "data-srcset", "data-lazy-srcset",
    "data-src-set", "lazy-src", "data-image-src", "data-img-src", "data-hi-res-src", "data-full-src", "data-large-src"))
# ชื่อแอตทริบิวต์ที่บอกใบ้ว่าค่าข้างในเป็นรูป
_IMG_ATTR = re.compile(r"(?:^|[-_:])(?:src|srcset|img|image|original|lazy|full|large|big|hi-?res|retina|zoom|photo|pic|"
                       r"picture|thumb|thumbnail|poster|bg|background|cover|avatar|banner|logo|icon)s?(?:$|[-_])", re.I)
_META_IMG = re.compile(r"(?:^|[:_.-])(?:image\d*|thumbnail(?:url)?|tileimage|[\w]*logo)(?::(?:url|src|secure_url))?$")
_PLAIN_ATTRS = frozenset(("class", "id", "style", "alt", "title", "srcset", "imagesrcset", "poster", "background",
                          "width", "height", "rel", "type", "name", "role", "aria-label", "placeholder", "integrity"))
_DONE_ATTRS = frozenset((("img", "src"), ("a", "href"), ("source", "src"), ("image", "href"), ("image", "xlink:href"),
                         ("script", "src"), ("link", "href"), ("iframe", "src"), ("form", "action"), ("base", "href")))
FOUND_TAGS = frozenset(("object", "embed", "video", "audio", "input", "track", "iframe"))
_CODE_OPEN = re.compile(r"<(script|style)\b", re.I)
_CODE_CLOSE = {n: re.compile("</" + n, re.I) for n in ("script", "style")}
# คลังสคริปต์สาธารณะและระบบโฆษณา ไม่มีรูปของเว็บนี้อยู่ข้างใน
_PUBLIC_LIB = re.compile(r"cdnjs|jsdelivr|unpkg|googleapis|gstatic|google|jquery|bootstrapcdn|cloudflareinsights|"
                         r"facebook|twitter|tiktok|hotjar|clarity|segment|sentry|newrelic|nr-data|optimizely|adservice|"
                         r"doubleclick|criteo|taboola|outbrain|onetrust|cookielaw|recaptcha|stripe|paypal|intercom", re.I)
# หน้าที่ไม่ควรตามไป: ออกจากระบบ ตะกร้า บัญชี และไฟล์ที่ไม่ใช่หน้าเว็บ
_SKIP_PAGE = re.compile(r"/(?:log-?(?:in|out)|sign-?(?:in|out|up)|register|cart|checkout|account|wp-admin|wp-login|auth|"
                        r"password|unsubscribe|delete|remove|add-to-cart)\b|[?&](?:action|add-to-cart|logout)=", re.I)
_GOOD_PAGE = re.compile(r"gallery|album|photo|image|picture|product|collection|portfolio|media|wallpaper|รูป|ภาพ", re.I)


def without_code(html):
    """หน้าเว็บที่แทนเนื้อสคริปต์และสไตล์ด้วยช่องว่างยาวเท่าเดิม ตำแหน่งของส่วนอื่นจึงไม่เลื่อน"""
    out, at = [], 0
    while True:
        m = _CODE_OPEN.search(html, at)
        a = html.find(">", m.end()) + 1 if m else 0
        if not a:
            out.append(html[at:])
            return "".join(out)
        end = _CODE_CLOSE[m.group(1).lower()].search(html, a)
        b = end.start() if end else len(html)
        out += [html[at:a], " " * (b - a)]
        at = b


def rank_pages(links, start):
    """เรียงหน้าที่น่าจะมีรูปก่อน: หน้าถัดไป อัลบั้ม แล้วหน้าในหมวดเดียวกัน"""
    first = urlparse(start).path.strip("/").split("/")[0]

    def score(item):
        url, rel = item
        p = urlparse(url)
        path = unquote(p.path)
        return -(6 * ("next" in rel) + 4 * bool(re.search(r"(?:^|&)(?:page|p)=\d+|/page/\d+", p.query + path))
                 + 3 * bool(_GOOD_PAGE.search(path)) + 2 * bool(first and path.strip("/").split("/")[0] == first))
    return [u for u, _ in sorted(links, key=score)]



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
        self.proving = verify or self.level >= 3     # มีขั้นเปิดดูไฟล์จริงไหม
        self.sess = _session()
        self.records = OrderedDict()
        self.sure = 0            # จำนวนรูปที่แน่ใจแล้ว ไม่นับลิงก์ที่ยังเดาอยู่
        self.guesses = 0
        self._files = set()      # ไฟล์ CSS/JS ที่อ่านไปแล้ว หน้าถัดไปใช้ไฟล์เดิมไม่ต้องอ่านซ้ำ
        self._late = Counter()   # เว็บไหนตอบช้าไปแล้วกี่ครั้ง
        self._full = Counter()   # เว็บไหนบอกว่าขอถี่เกินไปให้รอนาน ๆ แล้วกี่ครั้ง
        self.stats = {"pages": 0, "css": 0, "scripts": 0, "iframes": 0,
                      "checked": 0, "removed": 0, "originals": 0}
        self.trace = trace
        self.stop = stop
        self.t0 = time.monotonic()
        self._doc = None
        self._docs = 0
        self._told_found = 0

    # ---- หน้าต่างโค้ด
    def check(self):
        """จุดตรวจ ถ้าผู้ใช้เลิกรอแล้วให้หยุดตรงนี้"""
        if self.stop is not None and self.stop.is_set():
            raise _Stopped()

    def use(self, text, lang="html"):
        """เริ่มอ่านไฟล์ใหม่ ลิงก์ที่พบหลังจากนี้จะชี้บรรทัดในไฟล์นี้"""
        if not self.trace:
            self._doc = None
            return
        self._docs += 1
        self._doc = _Doc(text, lang, self._docs)

    def get(self, url, referer=None, raise_on_error=False, timeout=TIMEOUT):
        """ดึงข้อความหนึ่งไฟล์ ก่อนดึงดูก่อนว่าผู้ใช้ยังรออยู่ไหม"""
        self.check()
        return fetch_text(self.sess, url, referer=referer, raise_on_error=raise_on_error, timeout=timeout)

    def get_many(self, urls, referer, timeout=FILE_TIMEOUT):
        """ดึงหลายไฟล์พร้อมกัน แต่ส่งคืนตามลำดับเดิม ผลลัพธ์จึงเรียงเหมือนกันทุกครั้งที่ค้น"""
        ex = ThreadPoolExecutor(max_workers=8)
        try:
            jobs = [ex.submit(self.get, u, referer, False, timeout) for u in urls]
            for u, j in zip(urls, jobs):
                yield (u,) + j.result()
        finally:
            ex.shutdown(wait=False, cancel_futures=True)

    def _row_event(self, url, source, code, el, at):
        """บรรทัดโค้ดตรงที่พบลิงก์นี้ สำหรับหน้าต่างโค้ด"""
        code = str(code or "")
        doc, row = self._doc, None
        if doc is not None:
            pos, size = doc.locate(code, el, at)
            if pos >= 0:
                row = doc.peek(pos, size)
                code = doc.text[pos:pos + size]      # ตามที่เขียนไว้จริงในไฟล์
        return {"k": "found", "doc": doc.id if doc else 0, "lang": _row_lang(doc, source, el),
                "row": row, "code": code[:300], "url": url[:500], "source": source}

    def _tell(self, ev):
        """ส่งบรรทัดโค้ดไปที่หน้าต่างโค้ด"""
        self._told_found += 1
        if self._told_found > TRACE_FOUND_MAX:
            if self._told_found == TRACE_FOUND_MAX + 1:
                self.trace({"k": "more"})
            return
        self.trace(dict(ev, count=self.sure))

    def _confirm(self, rec):
        """ลิงก์ที่เดาไว้ พิสูจน์แล้วว่าเป็นรูป"""
        rec.pop("_weak", None)
        self.sure += 1
        ev = rec.pop("_ev", None)
        if ev:
            self._tell(ev)

    # ---- เก็บผลลัพธ์
    def add(self, raw, source, base, alt="", w="", h="", srcset="", page="",
            code=None, el=None, at=None, weak=False):
        """
        code: ข้อความตามที่เขียนไว้ในโค้ด ถ้าต่างจาก raw (เช่นก่อนถอดรหัสหรือก่อนต่อโดเมน)
        el, at: แท็กหรือตำแหน่งในไฟล์ที่พบ ใช้ชี้บรรทัดในหน้าต่างโค้ด
        weak: เป็นการเดา จะนับเป็นผลลัพธ์ก็ต่อเมื่อเปิดดูแล้วเป็นรูปจริง
        """
        u = clean_candidate(raw)
        if not u or u.startswith(("javascript:", "about:", "mailto:", "blob:", "#")):
            return
        if u.startswith("data:"):
            if not (self.include_data_uri and u.startswith("data:image/")):
                return
            full, weak = u[:200000], False
        else:
            if "{" in u or "%7b" in u.lower():      # ลิงก์แม่แบบที่เว็บรอเติมขนาด
                u, weak = fill_template(u), True
            try:
                full = urljoin(base, u)
                p = urlparse(full)
                if not u or p.scheme not in ("http", "https") or not p.hostname:
                    return
            except ValueError:
                return
            full = full.split("#")[0]
            if is_tracker(full):
                return

        rec = self.records.get(full)
        if rec is not None:
            if alt and not rec["alt"]:
                rec["alt"] = alt.strip()[:300]
            if w and not rec["width"]:
                rec["width"], rec["height"] = str(w), str(h)
            if rec.get("_weak") and not weak:
                self._confirm(rec)
            return
        if weak:
            if not self.proving or self.guesses >= MAX_GUESSES.get(self.level, 160):
                return
            self.guesses += 1

        rec = self.records[full] = {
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
        shown = raw if code is None else code
        ev = self._row_event(full, source, shown, el, at) if self.trace else None
        if weak:
            rec["_weak"], rec["_ev"] = True, ev
        else:
            self.sure += 1
            if ev:
                self._tell(ev)
        # ลิงก์ของตัวย่อรูป มีลิงก์ไฟล์จริงซ่อนอยู่ข้างใน
        if self.level >= 2 and not full.startswith("data:"):
            inner = unwrap(full)
            if inner:
                self.add(inner, "decoded", base, alt, page=page, code=shown, el=el, at=at, weak=True)

    # ---- ระดับ 1 : รูปที่แสดงบนหน้า
    def _value(self, el, key, v, source, base, page, alt="", sure=False):
        """ค่าของแอตทริบิวต์หนึ่งตัว อาจเป็นลิงก์เดียว ชุดความละเอียด หรือคำสั่ง CSS"""
        v = v.strip()
        if len(v) < 5 or v.startswith("data:"):
            return
        if _SRCSET.search(v):
            for u, _ in parse_srcset(v):
                if looks_like_image(u) or could_be_image(u):
                    self.add(u, source, base, alt, srcset=v, page=page, el=el,
                             weak=not (sure or looks_like_image(u)))
        elif "url(" in v:
            for _, raw, u, weak in css_hits(v, base):
                self.add(u, source, base, alt, page=page, code=raw, el=el, weak=weak)
        elif looks_like_image(clean_candidate(v)):
            # ชื่อไฟล์ลอย ๆ อาจเป็นแค่คำบรรยาย ไม่ใช่ลิงก์
            self.add(v, source, base, alt, page=page, el=el, weak="/" not in v and not sure)
        elif _URL_START.match(v) and not re.search(r"\s", v) and could_be_image(v) and (sure or _IMG_ATTR.search(key)):
            self.add(v, source, base, alt, page=page, el=el, weak=not sure)

    def _tags(self, soup, base, page):
        for img in soup.find_all(_IMG_TAG):
            alt = img.get("alt") or ""
            w, h = img.get("width", ""), img.get("height", "")
            ss = img.get("srcset") or img.get("data-srcset") or ""
            self.add(img.get("src"), "img", base, alt, w, h, ss, page, el=img)
            for u, _ in parse_srcset(img.get("srcset")):
                self.add(u, "srcset", base, alt, "", "", ss, page, el=img)
            for k, v in img.attrs.items():
                if isinstance(v, str) and k not in ("src", "srcset", "alt", "title", "style", "href", "longdesc"):
                    if k.startswith("data-") or "src" in k or "lazy" in k:
                        self._value(img, k, v, "srcset" if "srcset" in k else "lazy", base, page, alt,
                                    sure=k in _LAZY_SURE)

        for s in soup.find_all("source"):
            film = s.parent is not None and s.parent.name in ("video", "audio")
            for k in ("srcset", "data-srcset", "data-lazy-srcset"):
                for u, _ in parse_srcset(s.get(k)):
                    self.add(u, "picture", base, "", "", "", s.get(k), page, el=s)
            src = s.get("src") or s.get("data-src")
            if src and (looks_like_image(src) or not film and not (s.get("type") or "").startswith(("video", "audio"))):
                self.add(src, "picture", base, page=page, el=s)

        for v in soup.find_all(["video", "input", "image"]):
            if v.name == "video":
                self.add(v.get("poster") or v.get("data-poster"), "video", base, page=page, el=v)
            elif v.name == "image":
                self.add(v.get("href") or v.get("xlink:href"), "svg", base, page=page, el=v)
            elif (v.get("type") or "").lower() == "image":
                self.add(v.get("src"), "input", base, page=page, el=v)

        for meta in soup.find_all("meta", content=True):
            key = (meta.get("property") or meta.get("name") or meta.get("itemprop") or "").lower()
            if _META_IMG.search(key):
                self.add(meta["content"], "meta", base, page=page, el=meta)

        for link in soup.find_all("link"):
            rel = " ".join(link.get("rel") or []).lower()
            href = link.get("href")
            if "icon" in rel or "image_src" in rel or "startup-image" in rel:
                self.add(href, "icon", base, page=page, el=link)
            elif ("preload" in rel and (link.get("as") or "").lower() == "image") or link.get("itemprop") in (
                    "image", "logo", "thumbnailUrl", "contentUrl"):
                self.add(href, "img", base, page=page, el=link)
            elif href and "preload" in rel and looks_like_image(href):
                self.add(href, "img", base, page=page, el=link)
            for u, _ in parse_srcset(link.get("imagesrcset")):
                self.add(u, "srcset", base, page=page, el=link)

        for el in soup.find_all(style=True):
            for _, raw, u, weak in css_hits(el["style"], base):
                self.add(u, "css", base, page=page, code=raw, el=el, weak=weak)
        for el in soup.find_all(background=True):
            self._value(el, "background", el["background"], "css", base, page, sure=True)
        for st in soup.find_all("style"):
            for _, raw, u, weak in css_hits(st.get_text(), base):
                self.add(u, "css", base, page=page, code=raw, el=st, weak=weak)

        for a in soup.find_all("a", href=True):
            if looks_like_image(urljoin(base, a["href"]) if _URL_START.match(a["href"]) else a["href"]):
                self.add(a["href"], "link", base,
                         a.get_text(strip=True)[:120], page=page, el=a)

    # ---- ระดับ 2 : รูปที่ซ่อนอยู่ในโค้ด
    def _hidden(self, soup, html, base, page):
        for el in soup.find_all(True):
            for k, v in el.attrs.items():
                if not isinstance(v, str) or len(v) < 5 or k in _PLAIN_ATTRS or (el.name, k) in _DONE_ATTRS:
                    continue
                v = v.strip()
                if "<img" in v or "&lt;img" in v:           # เช่น <iframe srcdoc="...">
                    self._tags(BeautifulSoup(v, "html.parser"), base, page)
                elif v[:1] in "[{":
                    for raw, u, weak in json_hits(v, base):
                        self.add(u, "data-attr", base, page=page, code=raw, el=el, weak=weak)
                elif k in ("href", "src", "data", "value", "content", "action"):
                    if looks_like_image(v):
                        self.add(v, {"use": "svg"}.get(el.name, el.name if el.name in FOUND_TAGS else "data-attr"),
                                 base, page=page, el=el, weak=k in ("value", "content"))
                else:
                    self._value(el, k, v, "data-attr", base, page)

        for sc in soup.find_all("script"):
            body = sc.string or sc.get_text() or ""
            if not body.strip() or sc.get("src"):
                continue
            if "json" in (sc.get("type") or "").lower() or body.lstrip()[:1] in "[{":
                kind = "json-ld" if "ld+json" in (sc.get("type") or "").lower() else "script"
                for raw, u, weak in json_hits(body, base):
                    self.add(u, kind, base, page=page, code=raw, el=sc, weak=weak)
            for _, raw, u, weak, how in text_hits(body, base):
                if how != "rel" or "/" in raw or self.level >= 3:
                    self.add(u, "decoded" if how == "dec" else "script", base, page=page, code=raw, el=sc, weak=weak)

        # กวาดทั้งหน้าอีกรอบ เก็บที่หลงอยู่ในคอมเมนต์หรือที่แปลก ๆ (เว้นเนื้อสคริปต์และสไตล์ที่อ่านไปแล้ว)
        for at, raw, u, weak, how in text_hits(without_code(html), base, relative=False):
            self.add(u, "decoded" if how == "dec" else "data-attr", base, page=page, code=raw, at=at, weak=weak)

    # ---- ระดับ 2 ขึ้นไป : ไฟล์ CSS / JS ของหน้า
    def _file_list(self, soup, base, page):
        sheets, scripts = [], []
        for lk in soup.find_all("link", href=True):
            rel = " ".join(lk.get("rel") or []).lower()
            kind = (lk.get("as") or "").lower()
            if "stylesheet" in rel or ("preload" in rel and kind == "style"):
                sheets.append(urljoin(base, lk["href"]))
            elif self.level >= 3 and ("modulepreload" in rel or ("preload" in rel and kind == "script")):
                scripts.append(urljoin(base, lk["href"]))
        for sc in soup.find_all("script", src=True):
            scripts.append(urljoin(base, sc["src"]))
        # สคริปต์ของเว็บเองมักฝากไว้คนละโดเมน ดูได้จากการที่รูปหรือสไตล์ของหน้ามาจากที่เดียวกัน
        own = {urlparse(u).netloc for u in sheets} | {r["host"] for r in self.records.values()}

        def ours(u):
            if same_site(u, page):
                return True
            host = urlparse(u).netloc
            return not _PUBLIC_LIB.search(host) and not is_tracker(u) and (host in own or self.level >= 3)

        out = []
        for kind, u in [("css", u) for u in sheets] + [("js", u) for u in scripts if ours(u)]:
            if u.startswith(("http://", "https://")) and u not in self._files:
                self._files.add(u)
                out.append((kind, u))
        return out[:MAX_ASSETS.get(self.level, 24)]

    def _read_files(self, soup, base, page, progress):
        todo, depth = self._file_list(soup, base, page), 0
        while todo and depth < 3:
            kinds, more = {u: k for k, u in todo}, []
            for url, text, furl, _ in self.get_many([u for _, u in todo], page):
                kind = kinds[url]
                if progress:
                    progress("asset", f"อ่านไฟล์ {kind.upper()}: {filename_of(url)}")
                if not text or text.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
                    continue
                self.use(text, kind)
                if kind == "css":
                    self.stats["css"] += 1
                    for at, raw, u, weak in css_hits(text, furl):
                        self.add(u, "css-file", furl, page=page, code=raw, at=at, weak=weak)
                    for u in css_imports(text, furl)[:8]:
                        if u not in self._files:
                            self._files.add(u)
                            more.append(("css", u))
                else:
                    self.stats["scripts"] += 1
                    self._script_file(text, furl, base, page)
            todo, depth = more[:16], depth + 1

    def _script_file(self, text, furl, base, page):
        away = urlparse(furl).netloc != urlparse(page).netloc
        for at, raw, u, weak, how in text_hits(text, furl):
            c = clean_candidate(raw)
            if how == "dec":
                spots = [(u, "decoded", True)]
            elif how == "rel":
                # ไม่รู้ว่านับจากโฟลเดอร์ไหน เบราว์เซอร์นับจากหน้าเว็บ แต่หลายเว็บต่อกับที่เก็บไฟล์ของตัวเอง
                if self.level < 3 and "/" not in c:
                    continue
                spots = [(urljoin(base, c), "js-file", True)]
                if self.level >= 3:
                    spots += [(u, "js-file", True), (urljoin(furl, "/" + c.lstrip("./")), "js-file", True)]
            elif c.startswith("/") and away:
                spots = [(urljoin(base, c), "js-file", True), (u, "js-file", True)]
            else:
                spots = [(u, "js-file", weak)]
            for full, source, guess in spots:
                self.add(full, source, furl, page=page, code=raw, at=at, weak=guess)

    # ---- ระดับ 3 : ข้อมูลประกอบของเว็บ
    def _site_files(self, soup, base, page):
        jobs = []
        for lk in soup.find_all("link", href=True):
            rel, kind = " ".join(lk.get("rel") or []).lower(), (lk.get("type") or "").lower()
            if "manifest" in rel or "json+oembed" in kind:
                u = urljoin(base, lk["href"])
                if u not in self._files and same_site(u, page):
                    self._files.add(u)
                    jobs.append(u)
        for url, text, furl, _ in self.get_many(jobs[:4], page):
            if text:
                self.use(text, "js")
                for raw, u, _w in json_hits(text.replace('"src"', '"image"'), furl):
                    self.add(u, "icon", furl, page=page, code=raw, weak=True)
        for name in ("/favicon.ico", "/apple-touch-icon.png"):
            self.add(urljoin(page, name), "icon", base, page=page, weak=True)

    # ---- สแกน HTML หนึ่งหน้า
    def scan_html(self, html, base, page_url, progress=None):
        soup = BeautifulSoup(html, "html.parser")
        self.use(html)
        bt = soup.find("base", href=True)
        if bt:
            base = urljoin(base, bt["href"].strip())
        self._tags(soup, base, page_url)
        if self.level >= 2:
            self._hidden(soup, html, base, page_url)
            self._read_files(soup, base, page_url, progress)
        if self.level >= 3:
            self._site_files(soup, base, page_url)
        return soup, base

    # ---- เปิดดูไฟล์จริง
    def probe(self, url, page="", tries=2, until=None):
        """เปิดดูหัวไฟล์ ถ้าปลายทางตอบไม่ไหวชั่วคราวให้ลองใหม่ ไม่รีบสรุปว่าเสีย"""
        host, r = urlparse(url).netloc, {"ok": False, "status": 0, "bytes": None, "content_type": "", "late": True}
        for i in range(tries + 1):
            self.check()
            if self._late[host] >= 4 or (until and time.monotonic() > until):
                return r
            if self._full[host] >= 3:            # ปลายทางขอให้หยุดก่อน ก็หยุด ไม่ขอซ้ำ
                return dict(r, status=429, late=False)
            if i:
                time.sleep(.4 * i * i)
            r = head_info(url, self.sess, referer=page or None)
            if r.get("late"):
                self._late[host] += 1
            elif r.get("wait", 0) > 10:
                self._full[host] += 1
                return r
            elif r["status"] not in BUSY:
                return r
        return r

    def verify_all(self, progress=None):
        order = sorted((u for u in self.records if not u.startswith("data:")),
                       key=lambda u: bool(self.records[u].get("_weak")))       # ลิงก์ที่แน่ใจได้ตรวจก่อน
        targets = order[:MAX_VERIFY]
        if not targets:
            return {}
        done, info = [0], {}
        until = time.monotonic() + VERIFY_SECONDS.get(self.level, 45)

        def work(u):
            rec = self.records[u]
            r = self.probe(u, rec.get("page"), tries=0 if rec.get("_weak") else 2, until=until)
            done[0] += 1
            if progress and done[0] % 5 == 0:
                progress("checking", f"ตรวจสอบลิงก์ {done[0]}/{len(targets)}")
            return u, r

        def picture(r):
            """เป็นรูปจริง และไม่ใช่รูปติดตามหรือรูปเว้นที่ซึ่งมีขนาดไม่เกินสองจุด"""
            w, h = r.get("width") or 0, r.get("height") or 0
            return r["ok"] and not (w and h and w <= 2 and h <= 2)

        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            for u, r in ex.map(work, targets):
                info[u] = r
                if picture(r) and self.records[u].get("_weak"):
                    self._confirm(self.records[u])
        self.stats["checked"] = len(targets)

        # ทั้งเว็บตอบเป็นหน้าเว็บแทนรูปทุกใบ แปลว่าเซิร์ฟเวอร์เราถูกกันไว้ ไม่ใช่รูปเสีย อย่าเพิ่งตัดออก
        seen, walled = Counter(), Counter()
        for u, r in info.items():
            if not self.records[u].get("_weak"):
                seen[urlparse(u).netloc] += 1
                walled[urlparse(u).netloc] += r["status"] == 200 and r.get("kind") == "html"
        walls = {h for h, n in walled.items() if n >= 4 and n == seen[h]} if self.level < 3 else set()

        for u, r in info.items():
            rec = self.records[u]
            if picture(r):
                if r.get("width") and r.get("height"):
                    rec["width"], rec["height"] = str(r["width"]), str(r["height"])
                if rec["ext"] == "-" and r.get("kind"):
                    rec["ext"] = r["kind"]
            elif rec.get("_weak"):
                self.records.pop(u)
            elif r["ok"] or (r.get("dead") and rec["host"] not in walls) or (
                    self.level >= 3 and not r.get("late") and r["status"] not in BUSY):
                self.records.pop(u)
                self.stats["removed"] += 1
        return info

    def finish(self):
        """ทิ้งลิงก์ที่ยังเดาอยู่และพิสูจน์ไม่ได้ แล้วคืนรายการที่พร้อมส่งให้หน้าเว็บ"""
        for u in [u for u, rec in self.records.items() if rec.get("_weak")]:
            self.records.pop(u)
        big = {}                     # ไฟล์ต้นฉบับขึ้นก่อนรูปย่อของมัน จะได้เห็นคู่กัน
        for rec in self.records.values():
            if "_from" in rec:
                big.setdefault(rec.pop("_from"), []).append(rec)
        moved = {id(r) for rows in big.values() for r in rows}
        out = []
        for u, rec in self.records.items():
            if id(rec) not in moved:
                out += big.pop(u, []) + [rec]
        return out + [r for rows in big.values() for r in rows]

    # ---- สืบค้นไฟล์ต้นฉบับความละเอียดสูง
    def upgrade_originals(self, info, progress=None):
        groups = OrderedDict()       # รูปเดียวกันหลายขนาดมักชี้ไปต้นฉบับเดียวกัน รวมไว้ถามครั้งเดียว
        for u, rec in self.records.items():
            cands = [] if rec.get("_weak") else original_candidates(u)
            if cands:
                groups.setdefault(cands[0], (cands, []))[1].append(u)
        jobs = list(groups.values())[:MAX_ORIGINALS]
        if not jobs:
            return info
        if progress:
            progress("original", f"สืบค้นไฟล์ต้นฉบับ {len(jobs)} รายการ")
        until = time.monotonic() + ORIGINAL_SECONDS

        def size(r):
            return (r.get("width") or 0) * (r.get("height") or 0), r.get("bytes") or 0

        def better(new, old):
            """ดูจำนวนจุดภาพก่อน ไฟล์หนักกว่าแต่ภาพเล็กกว่าไม่ใช่ต้นฉบับ"""
            (na, nb), (oa, ob) = size(new), size(old)
            if na and oa and not oa * .97 < na < oa * 1.03:
                return na > oa
            return nb > ob * 1.05 or not ob

        def work(job):
            cands, members = job
            top = max(members, key=lambda u: size(info.get(u) or {}))
            now = info.get(top) or {}
            for c in cands:
                if c in self.records:
                    r = info.get(c) or {}
                    now = r if better(r, now) else now
                    continue
                r = self.probe(c, self.records[top].get("page"), tries=0, until=until)
                if r["ok"] and r.get("kind") not in ("svg", "ico") and better(r, now):
                    return top, c, r
            return top, "", None

        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            found = [x for x in ex.map(work, jobs) if x[1]]
        # ที่อยู่คนละอันแต่ได้ไฟล์เหมือนกันเป๊ะหลายครั้ง แปลว่าเว็บตอบรูปสำรองให้ทุกที่อยู่ที่ไม่มีจริง
        same = Counter((r.get("bytes"),) + size(r) for _, _, r in found if r.get("bytes"))
        for top, cand, r in found:
            if same[(r.get("bytes"),) + size(r)] >= 3 or cand in self.records:
                continue
            self.records[cand] = {
                **self.records[top], "url": cand, "source": "original", "srcset": "",
                "filename": filename_of(cand), "ext": guess_ext(cand) or r.get("kind") or "-",
                "width": str(r.get("width") or ""), "height": str(r.get("height") or ""),
                "host": urlparse(cand).netloc, "_from": top,
            }
            info[cand] = r
            self.stats["originals"] += 1
        return info


# ------------------------------------------------------- จุดเข้าใช้งานหลัก

def scan_iter(url, level=2, include_data_uri=False, follow_pages=False,
              find_originals=True, verify=True, trace=False, find="images"):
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
            if find == "api":
                _run_api(url, put, stop, trace, level=level, follow_pages=follow_pages)
            else:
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

    html, final_url, ctype = sc.get(url, raise_on_error=True)

    # กรณีผู้ใช้ใส่ที่อยู่ไฟล์รูปโดยตรง
    if html is None:
        info = {final_url: head_info(final_url, sc.sess)}
        if not info[final_url]["ok"] and "image/" not in ctype:
            raise ScrapeError("ลิงก์นี้ไม่ใช่หน้าเว็บหรือไฟล์รูปภาพ")
        rec = {
            "url": final_url, "source": "direct", "alt": "",
            "filename": filename_of(final_url), "ext": guess_ext(final_url) or "-",
            "width": "", "height": "", "srcset": "",
            "host": urlparse(final_url).netloc, "page": final_url,
        }
        for k in ("width", "height"):
            rec[k] = str(info[final_url].get(k) or "")
        sc.records[final_url] = rec
        if sc.find_originals:
            progress("original", "สืบค้นไฟล์ต้นฉบับความละเอียดสูง")
            info = sc.upgrade_originals(info, progress=progress)
        put("result", {
            "page_url": final_url, "page_title": filename_of(final_url),
            "images": sc.finish(), "info": info, "stats": sc.stats, "level": level,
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
            room = min(4, page_limit - len(pages_done) + 1)
            batch = [purl] + [u for u in todo if u not in page_html and u not in pages_done][:room - 1]
            for u, text, got, _ in sc.get_many(batch, final_url, timeout=TIMEOUT):
                page_html[u] = (text, got)
            phtml, pbase = page_html[purl]
        page_html[purl] = None              # อ่านแล้วไม่ต้องเก็บไว้ หน้าใหญ่ ๆ กินหน่วยความจำ
        if not phtml:
            continue

        progress("parse", f"วิเคราะห์โครงสร้างหน้า ({len(pages_done)})")
        soup, pbase = sc.scan_html(phtml, pbase, purl, progress=progress)
        sc.stats["pages"] += 1
        progress("found", f"พบลิงก์รูปภาพแล้ว {sc.sure} รายการ")

        if sc.level >= 3:
            # iframe ในโดเมนเดียวกัน
            for fr in soup.find_all("iframe", src=True):
                fsrc = urljoin(pbase, fr["src"])
                if same_site(fsrc, final_url) and fsrc not in pages_done:
                    sc.stats["iframes"] += 1
                    todo.append(fsrc)
            # หน้าย่อยในโดเมนเดียวกัน
            if sc.follow_pages:
                links = OrderedDict()
                for a in soup.find_all("a", href=True):
                    nxt = urljoin(pbase, a["href"]).split("#")[0]
                    if (same_site(nxt, final_url) and nxt not in pages_done and nxt not in todo
                            and not looks_like_image(nxt) and could_be_image(nxt + "x" * nxt.endswith("/"))
                            and not _SKIP_PAGE.search(nxt)):
                        links.setdefault(nxt, " ".join(a.get("rel") or []).lower())
                todo.extend(rank_pages(links.items(), final_url))

        if not title:
            t = soup.title.get_text(strip=True) if soup.title else ""
            title = t or urlparse(final_url).netloc

    info = {}
    if sc.proving:
        progress("verify", f"ตรวจสอบลิงก์ {min(len(sc.records), MAX_VERIFY)} รายการ")
        info = sc.verify_all(progress=progress)

    if sc.find_originals:
        progress("original", "สืบค้นไฟล์ต้นฉบับความละเอียดสูง")
        info = sc.upgrade_originals(info, progress=progress)

    put("result", {
        "page_url": final_url,
        "page_title": title or urlparse(final_url).netloc,
        "images": sc.finish(),
        "info": info,
        "stats": sc.stats,
        "level": level,
        "elapsed": round(time.monotonic() - sc.t0, 2),
    })


API_TRACE_MAX = 250          # บรรทัดที่ขึ้นหน้าต่างโค้ดสดสูงสุด ที่เหลือยังอยู่ครบในผลลัพธ์
API_FOLLOW_AUTO = 5          # ตามเข้าไปดูหน้าอื่นในเว็บเดียวกันเองเท่านี้ แม้ไม่ติ๊กตัวเลือก
API_FOLLOW_MORE = 15         # ถ้าติ๊ก "ค้นหาหน้าอื่น" ตามได้ถึงเท่านี้
API_SECONDS = 35             # งบเวลารวมของการตามหน้า ครบแล้วสรุปผลด้วยที่มีอยู่


def _run_api(url, put, stop, trace, level=3, follow_pages=False):
    """ค้นหา 'เส้น API' และคีย์/ความลับที่หลุดอยู่ในโค้ดฝั่งหน้าเว็บ

    อ่านเฉพาะเนื้อหาที่เว็บส่งให้ทุกคนอยู่แล้ว (HTML และไฟล์ JS/CSS ของหน้า)
    ไม่ฝ่าการป้องกันใด ๆ ค่าคีย์จริงถูกปิดบังที่ apifind ไม่หลุดออกไปหน้าเว็บ
    ตามเข้าไปดูหน้าอื่นในเว็บเดียวกันเองสองสามหน้า จะได้เห็นเส้น API มากกว่าหน้าแรกหน้าเดียว
    """
    import apifind

    url = normalize_url(url)
    sc = Scanner(level=max(3, level), trace=None, stop=stop)   # ยืมเฉพาะส่วนดึงไฟล์

    def progress(stage, text):
        put("progress", {"stage": stage, "text": text})

    found, sent, nfiles = [], [0], [0]

    def feed(text, source, lang=None):
        nfiles[0] += 1
        for f in apifind.scan_text(text, source, lang):
            found.append(f)
            if trace:
                if sent[0] < API_TRACE_MAX:
                    put("trace", {"k": "api", "f": f})
                elif sent[0] == API_TRACE_MAX:
                    put("trace", {"k": "api-more"})
                sent[0] += 1
        sc.check()

    progress("connect", "กำลังเชื่อมต่อปลายทาง")
    html, final_url, ctype = sc.get(url, raise_on_error=True)

    pages = 0
    title = urlparse(final_url).netloc
    if html is None:
        # ผู้ใช้ใส่ลิงก์ไฟล์โดยตรง ถ้าเป็นไฟล์ข้อความ (เช่น .js) ก็อ่านได้
        text, furl, ct = fetch_text(sc.sess, final_url, raise_on_error=False)
        if not text or "image/" in (ct or ""):
            raise ScrapeError("ลิงก์นี้ไม่ใช่หน้าเว็บหรือไฟล์โค้ด")
        final_url = furl or final_url
        progress("parse", "อ่านไฟล์")
        feed(text, final_url)
        pages = 1
    else:
        budget = API_FOLLOW_MORE if follow_pages else API_FOLLOW_AUTO
        until = time.monotonic() + API_SECONDS
        read_files = set()
        pages_done, todo = set(), [final_url]
        page_html = {final_url: (html, final_url)}

        while todo and pages < budget and time.monotonic() < until:
            purl = todo.pop(0)
            if purl in pages_done:
                continue
            pages_done.add(purl)
            if purl in page_html:
                phtml, pbase = page_html.pop(purl)
            else:
                progress("page", f"อ่านหน้า: {purl[:80]}")
                got = list(sc.get_many([purl], final_url))
                phtml, pbase = (got[0][1], got[0][2] or purl) if got else (None, purl)
            if not phtml:
                continue
            pages += 1
            soup = BeautifulSoup(phtml, "html.parser")
            base = pbase
            bt = soup.find("base", href=True)
            if bt:
                base = urljoin(base, bt["href"].strip())
            if pages == 1 and soup.title:
                title = soup.title.get_text(strip=True) or title
            progress("parse", f"อ่านโครงสร้างหน้า ({pages})")
            feed(phtml, pbase, "html")

            jobs = sc._file_list(soup, base, purl)      # ไฟล์ JS/CSS ของหน้า (อ่านซ้ำไฟล์เดิมไม่ต้อง)
            kinds = {u: k for k, u in jobs}
            new = [u for _, u in jobs if u not in read_files]
            read_files.update(new)
            done = 0
            for u, text, furl, _ in sc.get_many(new, purl):
                sc.check()
                done += 1
                kind = kinds.get(u, "js")
                progress("asset", "อ่านไฟล์ %s (%d/%d)" % (kind.upper(), done, len(new)))
                if text and not text.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
                    feed(text, furl or u, "css" if kind == "css" else "js")

            if pages < budget:                          # เก็บหน้าในเว็บเดียวกันไว้ตามต่อเอง
                links = OrderedDict()
                for a in soup.find_all("a", href=True):
                    nxt = urljoin(base, a["href"]).split("#")[0]
                    if (same_site(nxt, final_url) and nxt not in pages_done and nxt not in todo
                            and not looks_like_image(nxt) and not _SKIP_PAGE.search(nxt)):
                        links.setdefault(nxt, " ".join(a.get("rel") or []).lower())
                todo.extend(rank_pages(links.items(), final_url))

        # robots.txt — ไฟล์มาตรฐานที่เว็บเผยแพร่ไว้ให้อ่าน มักระบุเส้นทางหลังบ้านไว้
        progress("asset", "อ่าน robots.txt")
        try:
            rurl = urljoin(final_url, "/robots.txt")
            rtext, rfinal, rct = fetch_text(sc.sess, rurl, raise_on_error=False)
            head = (rtext or "").lstrip()[:200].lower()
            if rtext and "<html" not in head and "<!doctype" not in head:
                nfiles[0] += 1
                for f in apifind.scan_robots(rtext, final_url, rfinal or rurl):
                    found.append(f)
                    if trace and sent[0] < API_TRACE_MAX:
                        put("trace", {"k": "api", "f": f})
                        sent[0] += 1
        except (ScrapeError, OSError, ValueError):
            pass

    progress("verify", "สรุปผลการตรวจ")
    data = apifind.collect(found)
    data["stats"]["pages"] = pages
    data["stats"]["files"] = nfiles[0]
    put("result", {
        "mode": "api",
        "page_url": final_url,
        "page_title": title,
        "secrets": data["secrets"],
        "databases": data["databases"],
        "doors": data["doors"],
        "endpoints": data["endpoints"],
        "stats": data["stats"],
        "elapsed": round(time.monotonic() - sc.t0, 2),
    })


def scan(url, **kw):
    """เวอร์ชันเรียกใช้แบบปกติ (ไม่สตรีม)"""
    out = None
    for kind, payload in scan_iter(url, **kw):
        if kind == "result":
            out = payload
    return out
