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
from urllib.parse import urljoin, urlparse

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
    ("Telegram Bot Token", r"\b\d{8,10}:AA[A-Za-z0-9_-]{32,}\b",
     "high", "โทเคนบอต Telegram", 6),
    ("Discord Webhook",
     r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d{17,20}/[A-Za-z0-9_-]{60,}",
     "high", "ที่อยู่ Discord webhook ส่งข้อความได้", 40),
    ("Google OAuth Refresh Token", r"\b1//0[A-Za-z0-9_-]{30,}\b",
     "high", "โทเคนรีเฟรช OAuth ของ Google", 4),
    ("npm Token", r"\bnpm_[A-Za-z0-9]{36}\b",
     "high", "โทเคนเผยแพร่แพ็กเกจ npm", 4),
    ("Facebook Access Token", r"\bEAA[A-Za-z0-9]{40,}\b",
     "high", "โทเคนเข้าถึง Facebook", 3),
    ("รหัสผ่านฝังในที่อยู่", r"(?i)\bhttps?://[a-z0-9._%+-]{1,40}:[^/@\s:'\"]{3,40}@",
     "high", "ชื่อผู้ใช้และรหัสผ่านฝังมากับที่อยู่ URL", 10),
    ("DigitalOcean Token", r"\bdop_v1_[0-9a-f]{64}\b", "high", "โทเคน DigitalOcean", 7),
    ("Doppler Token", r"\bdp\.pt\.[A-Za-z0-9]{40,44}\b", "high", "โทเคนลับ Doppler", 7),
    ("Notion Token", r"\b(?:secret_[A-Za-z0-9]{43}|ntn_[A-Za-z0-9]{40,48})\b", "high", "โทเคน Notion", 8),
    ("Airtable Token", r"\bpat[A-Za-z0-9]{14}\.[0-9a-f]{64}\b", "high", "โทเคน Airtable", 7),
    ("Razorpay Key", r"\brzp_live_[A-Za-z0-9]{10,20}\b", "high", "คีย์ Razorpay (live)", 9),
    ("Linear API Key", r"\blin_api_[A-Za-z0-9]{40,48}\b", "high", "คีย์เรียกใช้ Linear", 8),
    ("HubSpot Token", r"\bpat-(?:na|eu)\d-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
     "high", "โทเคน HubSpot", 8),
    ("Mailchimp Key", r"\b[0-9a-f]{32}-us\d{1,2}\b", "high", "คีย์เรียกใช้ Mailchimp", 6),
    ("Sentry DSN", r"\bhttps://[0-9a-f]{20,64}@(?:[a-z0-9.-]+\.)?(?:o\d+\.)?ingest(?:\.[a-z]{2})?\.sentry\.io/\d+",
     "med", "Sentry DSN อาจถูกใช้ส่ง event ปลอม", 20),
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
#  ฐานข้อมูล / SQL
# ======================================================================
# สตริงเชื่อมต่อ (มักมีรหัสผ่าน), ที่อยู่บริการฐานข้อมูล และไฟล์ดัมป์/ไฟล์ฐานข้อมูล
# ที่หลุดมาในโค้ดฝั่งหน้าเว็บ — รายงานสิ่งที่เว็บเปิดเผยเอง ไม่ได้เชื่อมต่อหรือดึงข้อมูลใด ๆ

_DB_CONN = [
    ("MongoDB", r"\bmongodb(?:\+srv)?://[^\s'\"<>`]{6,250}"),
    ("PostgreSQL", r"\bpostgres(?:ql)?://[^\s'\"<>`]{6,250}"),
    ("MySQL/MariaDB", r"\b(?:mysql|mysql2|mariadb)://[^\s'\"<>`]{6,250}"),
    ("Redis", r"\brediss?://[^\s'\"<>`]{4,250}"),
    ("RabbitMQ (AMQP)", r"\bamqps?://[^\s'\"<>`]{6,250}"),
    ("SQL Server", r"\b(?:mssql|sqlserver)://[^\s'\"<>`]{6,250}"),
    ("JDBC", r"\bjdbc:[a-z0-9]{2,20}://[^\s'\"<>`]{6,250}"),
    ("ClickHouse", r"\bclickhouse://[^\s'\"<>`]{6,250}"),
    ("Cassandra", r"\bcassandra://[^\s'\"<>`]{6,250}"),
    ("Oracle", r"\boracle://[^\s'\"<>`]{6,250}"),
    ("CockroachDB", r"\bcockroachdb://[^\s'\"<>`]{6,250}"),
    ("Snowflake", r"\bsnowflake://[^\s'\"<>`]{6,250}"),
    ("Couchbase", r"\bcouchbases?://[^\s'\"<>`]{6,250}"),
    ("Neo4j", r"\b(?:neo4j|bolt)(?:\+s(?:sc)?)?://[^\s'\"<>`]{6,250}"),
    ("Memcached", r"\bmemcached://[^\s'\"<>`]{6,250}"),
    ("InfluxDB", r"\binfluxdb://[^\s'\"<>`]{6,250}"),
]
_DB_ADO = ("SQL Server (connection string)",
           r"(?i)\b(?:Server|Data Source)\s*=\s*[^;'\"<>]{2,90};[^'\"<>]{0,180}?"
           r"(?:Password|Pwd)\s*=\s*[^;'\"<>]{1,80}")
_DB_HOST = [
    ("Firebase Realtime DB", r"\bhttps://[a-z0-9-]{3,40}\.firebaseio\.com\b", "med"),
    ("Firestore", r"\bhttps://firestore\.googleapis\.com[^\s'\"<>`]{0,100}", "info"),
    ("Supabase", r"\bhttps://[a-z0-9-]{8,45}\.(?:supabase\.(?:co|in)|pooler\.supabase\.com)\b", "med"),
    ("MongoDB Atlas", r"\b[a-z0-9-]{3,40}\.[a-z0-9]{4,10}\.mongodb\.net\b", "med"),
    ("Amazon RDS", r"\b[a-z0-9-]{3,63}\.[a-z0-9]{8,20}\.[a-z0-9-]{2,20}\.rds\.amazonaws\.com\b", "med"),
    ("Amazon DynamoDB", r"\bdynamodb\.[a-z0-9-]{2,20}\.amazonaws\.com\b", "med"),
    ("AWS Elasticsearch/OpenSearch", r"\b[a-z0-9-]{3,60}\.[a-z0-9-]{2,20}\.es\.amazonaws\.com\b", "med"),
    ("Elastic Cloud", r"\b[a-z0-9-]{3,50}\.[a-z0-9-]{2,20}\.(?:aws|gcp|azure)\.(?:found\.io|elastic-cloud\.com)\b", "med"),
    ("Azure Cosmos DB", r"\b[a-z0-9-]{3,50}\.documents\.azure\.com\b", "med"),
    ("Azure SQL", r"\b[a-z0-9-]{3,50}\.database\.windows\.net\b", "med"),
    ("Snowflake", r"\b[a-z0-9-]{3,50}\.snowflakecomputing\.com\b", "med"),
    ("PlanetScale", r"\b[a-z0-9.-]{3,60}\.psdb\.cloud\b", "med"),
    ("Neon", r"\b[a-z0-9-]{3,50}\.neon\.tech\b", "med"),
    ("Upstash", r"\b[a-z0-9-]{3,50}\.upstash\.io\b", "med"),
    ("Redis Cloud", r"\b[a-z0-9-]{3,50}\.(?:redns\.redis-cloud\.com|rediscloud\.com)\b", "med"),
    ("Couchbase Capella", r"\b[a-z0-9-]{3,50}\.cloud\.couchbase\.com\b", "med"),
]
_DB_FILE = ("ไฟล์ฐานข้อมูล/ดัมป์",
            r"""['"]([^'"\s<>]{0,200}?(?:/[^/'"\s<>]+)?\.(?:sql|sqlite3?|dump|bak|mdb|bson)(?:\.gz|\.bz2|\.zip|\.tar(?:\.gz)?)?)['"]""")
# ไฟล์ตั้งค่า/ความลับที่ถูกอ้างถึง มักเก็บข้อมูลเชื่อมต่อฐานข้อมูล
_CFG_FILE = re.compile(
    r"""(?i)['"]((?:[^'"\s<>]{0,180}/)?(?:\.env(?:\.\w+)?|wp-config\.php|config\.php|configuration\.php"""
    r"""|settings\.py|database\.ya?ml|secrets?\.ya?ml|credentials\.(?:ya?ml|json)|\.git/config|\.pgpass"""
    r"""|\.htpasswd|docker-compose\.ya?ml|appsettings(?:\.\w+)?\.json|web\.config|dump\.rdb))['"]""")
# คำสั่ง SQL ที่ฝังในโค้ดฝั่งหน้าเว็บ — บังคับให้มีโครงสร้าง SQL จริง (WHERE/VALUES/SET)
# กันจับข้อความ UI อย่าง "Delete from downloads" หรือประโยคภาษาอังกฤษทั่วไป
_SQL_STMT = re.compile(
    r"(?is)\b("
    r"SELECT\s+[\s\S]{1,120}?\sFROM\s+[`\"']?[\w.$]{1,64}[`\"']?(?:\s+(?:AS\s+)?[a-z_]\w{0,29})?"
    r"(?:\s+(?:WHERE|JOIN|INNER|LEFT|RIGHT|CROSS|GROUP|ORDER|HAVING|LIMIT|UNION|ON)\b|\s*;)"
    r"|INSERT\s+INTO\s+[`\"']?[\w.$]{1,64}[`\"']?\s*(?:\([^)]{1,200}\)\s*)?(?:VALUES|SELECT|SET)\b"
    r"|UPDATE\s+[`\"']?[\w.$]{1,64}[`\"']?\s+SET\s+[\s\S]{1,120}?\bWHERE\b"
    r"|DELETE\s+FROM\s+[`\"']?[\w.$]{1,64}[`\"']?\s+WHERE\b"
    r"|TRUNCATE\s+TABLE\s+[`\"']?[\w.$]{1,64}"
    r"|DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?[`\"']?[\w.$]{1,64}"
    r"|UNION\s+(?:ALL\s+)?SELECT\b"
    r"|CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"']?[\w.$]{1,64})")

_DB_CONN_RE = [(n, re.compile(p, re.I)) for n, p in _DB_CONN]
_DB_ADO_RE = re.compile(_DB_ADO[1])
_DB_HOST_RE = [(n, re.compile(p, re.I), sev) for n, p, sev in _DB_HOST]
_DB_FILE_RE = re.compile(_DB_FILE[1], re.I)

_DB_NOTE = {"conn": "สตริงเชื่อมต่อฐานข้อมูล มักมีรหัสผ่านอยู่ด้วย",
            "host": "ที่อยู่บริการฐานข้อมูล ควรตรวจว่าจำกัดสิทธิ์เข้าถึงแล้ว",
            "file": "ไฟล์ฐานข้อมูล/ดัมป์ที่ถูกอ้างถึง ไม่ควรเปิดให้เข้าถึงได้",
            "cfg": "ไฟล์ตั้งค่า/ความลับที่ถูกอ้างถึง มักเก็บข้อมูลเชื่อมต่อฐานข้อมูล",
            "sql": "คำสั่ง SQL ฝังในโค้ดฝั่งหน้าเว็บ อาจเป็นช่องโหว่ SQL injection"}


def _mask_conn(uri):
    """ปิดบังสตริงเชื่อมต่อ: คงชนิดฐานข้อมูลไว้ ซ่อนบัญชี/รหัสผ่านและโฮสต์ส่วนใหญ่"""
    m = re.match(r"(?i)([a-z][a-z0-9+.-]*://)([^/\s]*@)?([^/?#\s:@]{0,60})", str(uri))
    if not m:
        return str(uri)[:10] + "•••"
    host = m.group(3) or ""
    hint = (host[:3] + "•••") if len(host) > 3 else "•••"
    return m.group(1) + ("•••:•••@" if m.group(2) else "") + hint + "/…"


def _mask_ado(s):
    """ปิดบังรหัสผ่านและบัญชีใน connection string แบบ Server=…;Password=…"""
    s = re.sub(r"(?i)\b(password|pwd)\s*=\s*[^;'\"<>]{1,80}", r"\1=••••", s)
    s = re.sub(r"(?i)\b(user\s*id|uid|user)\s*=\s*[^;'\"<>]{1,80}", r"\1=••••", s)
    return s[:70] + ("…" if len(s) > 70 else "")


def databases(text, source=""):
    """คืนสิ่งที่เกี่ยวกับฐานข้อมูลที่พบ: สตริงเชื่อมต่อ (ปิดบังรหัสผ่าน), โฮสต์บริการ, ไฟล์ดัมป์"""
    seen, out = set(), []

    def add(dbtype, display, kind, a, b, sev, secret, dedup):
        key = (dbtype, dedup)
        if key in seen or len(out) >= MAX_SECRETS:
            return
        seen.add(key)
        out.append({"dbtype": dbtype, "display": display, "dbkind": kind,
                    "severity": sev, "secret": secret, "at": a, "end": b})

    for name, rx in _DB_CONN_RE:
        for i, m in enumerate(rx.finditer(text)):
            if i >= 200:
                break
            val = m.group(0)
            add(name, _mask_conn(val), "conn", m.start(), m.end(), "high", True, val)
    for i, m in enumerate(_DB_ADO_RE.finditer(text)):
        if i >= 100:
            break
        val = m.group(0)
        add(_DB_ADO[0], _mask_ado(val), "conn", m.start(), m.end(), "high", True, val[:40])
    for name, rx, sev in _DB_HOST_RE:
        for i, m in enumerate(rx.finditer(text)):
            if i >= 200:
                break
            val = m.group(0)
            add(name, val, "host", m.start(), m.end(), sev, False, val)
    for i, m in enumerate(_DB_FILE_RE.finditer(text)):
        if i >= 200:
            break
        val = m.group(1)
        add(_DB_FILE[0], val, "file", m.start(1), m.end(1), "high", False, val)
    for i, m in enumerate(_CFG_FILE.finditer(text)):
        if i >= 200:
            break
        val = m.group(1)
        add("ไฟล์ตั้งค่า/ความลับ", val, "cfg", m.start(1), m.end(1), "high", False, val)
    for i, m in enumerate(_SQL_STMT.finditer(text)):
        if i >= 200:
            break
        stmt = re.sub(r"\s+", " ", m.group(1)).strip()
        disp = stmt[:90] + ("…" if len(stmt) > 90 else "")
        add("คำสั่ง SQL ในโค้ด", disp, "sql", m.start(1), m.end(1), "med", False, stmt[:60].lower())
    return out


# ======================================================================
#  เส้น API (ที่อยู่ที่หน้าเว็บเรียกใช้)
# ======================================================================

# คำที่บ่งบอกว่าเป็นเส้น API ไม่ใช่หน้าเว็บหรือไฟล์ทั่วไป
_API_HINT = re.compile(
    r"(?i)(?:^|[./])api(?:[./]|$)|/graphql|/gql\b|/v[0-9]{1,3}/|/rest/|/wp-json/"
    r"|/oauth|/\.netlify/functions/|/api\b|\.json($|\?)|/jsonrpc|/rpc\b"
    r"|admin-ajax|rest_route|/feed/?($|\?)|\.rss\b|/oembed|\.php($|\?)|/ajax/")

_ABS_URL = re.compile(r"""(?P<q>['"`])((?:https?:)?//[^\s'"`<>()\\]{3,300})(?P=q)""")
_REL_PATH = re.compile(
    r"""['"`(](/(?:api|graphql|gql|rest|oauth|v[0-9]{1,3}|wp-json|jsonrpc|rpc)"""
    r"""(?:/[^\s'"`<>()\\]{0,200})?)['"`)]""")

# จุดที่โค้ดเรียกใช้เครือข่ายจริง ไม่ว่าที่อยู่จะมีคำว่า api หรือไม่ก็ตาม
# fetch, axios, jQuery ($.ajax/$.get/$.post/$.getJSON/.load), EventSource, WebSocket, sendBeacon
_CALL = re.compile(
    r"(?:\bfetch|\bEventSource|\bWebSocket|\bnavigator\.sendBeacon|\bsendBeacon"
    r"|\baxios(?:\.(?:get|post|put|delete|patch|request))?"
    r"|\$(?:\.ajax|\.get|\.post|\.getJSON|\.load)"
    r"|\.(?:getJSON|ajax|load))"
    r"\s*\(\s*(?:\{[^{}]{0,200}?\b(?:url|uri)\s*:\s*)?(?P<q>['\"])(?P<u>[^'\"]{1,300})(?P=q)",
    re.I)
# XMLHttpRequest: .open("GET", url)
_XHR_OPEN = re.compile(
    r"\.open\s*\(\s*(['\"])(?P<mth>GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\1\s*,\s*"
    r"(?P<q>['\"])(?P<u>[^'\"]{1,300})(?P=q)", re.I)
# ที่อยู่ที่ตั้งไว้ในตัวแปรของการตั้งค่า
_CONFIG = re.compile(
    r"(?i)\b(?:url|uri|endpoint|api|apiurl|baseurl|base_url|ajaxurl|ajax_url|action)"
    r"\s*[:=]\s*(?P<q>['\"])(?P<u>[^'\"\s]{1,300})(?P=q)")
# ปลายทางที่ฟอร์มส่งไป และลิงก์ชนิดฟีด/บริการ (เจอในหน้า HTML)
_FORM = re.compile(r"(?i)<form\b[^>]{0,500}?\baction\s*=\s*(?P<q>['\"])(?P<u>[^'\"]{1,300})(?P=q)")
_FEED = re.compile(
    r"""(?i)\bhref\s*=\s*(['\"])([^'\"]*?(?:/feed/?|/rss|\.rss|/atom|/wp-json[^'"]*"""
    r"""|/oembed[^'"]*|admin-ajax\.php[^'"]*|\?rest_route=[^'"]*|sitemap[^'"]*\.xml)[^'"]*)\1""")

# ข้อความที่เป็นที่อยู่ (absolute หรือเริ่มด้วย /) ใช้ดูว่าเป็นประตูหลังบ้านไหม แม้ไม่ได้อยู่ในการเรียกใช้
_PATHISH = re.compile(r"""(['"])((?:https?://[^'"\s<>]{5,250})|(?:/[A-Za-z0-9][^'"\s<>]{0,200}))\1""")

_SCAN_CAP = 6000          # จับต่อหนึ่งรูปแบบในข้อความเดียวไม่เกินเท่านี้ กันหน้าที่สร้างมากวน


# ประตูทางเข้าหลังบ้าน: หน้า/แผงฝั่งผู้ดูแลและหน้าเข้าสู่ระบบ จับเฉพาะที่ "ถูกอ้างถึง"
# ในโค้ดหรือ robots.txt เท่านั้น ไม่มีการเดาหรือยิงลองที่อยู่ไปที่เว็บปลายทาง
_DOOR_RULES = (
    (re.compile(r"(?i)(?:^|[/.=])(?:wp-admin|wp-login|administrator|adminer|phpmyadmin"
                r"|myadmin|pgadmin|mongo-express|redis-commander|cloudbeaver|phppgadmin"
                r"|cpanel|whm|plesk|directadmin|webmail|roundcube"
                r"|admin(?:[-_](?:login|panel|area|portal|console|cp))?)(?:[/?.&]|$)"), "แผงผู้ดูแล"),
    (re.compile(r"(?i)(?:^|[/.=])(?:backoffice|back-office|backend|dashboard|console|cms"
                r"|manage|management|controlpanel|control[-_]panel|panel)(?:[/?.&]|$)"), "แผงจัดการ"),
    (re.compile(r"(?i)(?:^|[/.=])(?:login|log-in|logon|signin|sign-in|sign_in|auth|sso|saml)(?:[/?.&]|$)"
                r"|(?:users?/sign_in|user/login|account/login|oauth2?/authorize)"), "หน้าเข้าสู่ระบบ"),
    (re.compile(r"(?i)wp-json/wp/v2/users/?(?:[?#]|$)|/api/users/?(?:[?#]|$)"), "ช่องรายชื่อผู้ใช้"),
)


def door_label(url):
    """ถ้าที่อยู่นี้เป็นประตูหลังบ้าน/หน้าเข้าระบบ คืนป้ายชนิด ไม่ใช่ก็คืน None"""
    for pat, lab in _DOOR_RULES:
        if pat.search(url or ""):
            return lab
    return None


def _clip(u):
    """ตัด query/hash ออกเพื่อนับซ้ำ ที่อยู่เดียวกันคนละพารามิเตอร์คือเส้นเดียวกัน"""
    return u.split("?")[0].split("#")[0]


def _is_asset(u):
    """ไฟล์ภาพ/ฟอนต์/สคริปต์ ไม่ใช่เส้น API ถึงจะลงท้าย .json ก็ตามให้ผ่าน"""
    return bool(re.search(
        r"(?i)\.(?:js|mjs|css|png|jpe?g|gif|webp|avif|svg|ico|woff2?|ttf|eot|map|"
        r"mp4|webm|m3u8|pdf|zip|wasm)(?:$|\?)", u))


def _looks_endpoint(v):
    """ค่าที่จับจากจุดเรียกใช้/การตั้งค่า เก็บเฉพาะที่หน้าตาเป็นที่อยู่จริง ไม่ใช่คำหรือตัวแปร"""
    v = v.strip()
    if len(v) < 2 or len(v) > 300 or " " in v or "\t" in v:
        return False
    if v[0] in "#{<":
        return False
    if re.match(r"(?i)(?:data|mailto|tel|javascript|blob|about):", v):
        return False
    if re.match(r"(?i)(?:https?|wss?)://", v):
        return True
    if v.startswith(("//", "/", "./", "../", "?")):
        return len(v) > 1
    return "/" in v and "://" not in v and bool(re.search(r"[A-Za-z]", v))


def _method_of(call):
    """เดา method ของการเรียกใช้จากชื่อฟังก์ชัน ($.post → POST, axios.get → GET ฯลฯ)"""
    s = call.split("(", 1)[0].lower()
    if ".post" in s or "sendbeacon" in s:
        return "POST"
    if ".put" in s:
        return "PUT"
    if ".patch" in s:
        return "PATCH"
    if ".delete" in s:
        return "DELETE"
    if ".get" in s or "getjson" in s:
        return "GET"
    return ""


_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"


def _id_seg(s):
    """ส่วนของที่อยู่ที่เป็นรหัส (เลข, uuid, hash, วันที่) คืนตัวแทน {id}/{date} ไม่ใช่ก็คืน None"""
    if not s:
        return None
    if s.isdigit():
        return "{id}"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return "{date}"
    if re.fullmatch(_UUID, s):
        return "{id}"
    if re.fullmatch(r"[0-9a-fA-F]{12,}", s):
        return "{id}"
    if len(s) >= 24 and re.search(r"\d", s) and re.search(r"[A-Za-z]", s) and re.fullmatch(r"[A-Za-z0-9_.-]+", s):
        return "{id}"
    return None


def _templatize(url):
    """รวมที่อยู่ที่ต่างกันแค่รหัสให้เป็นแม่แบบเดียว: /users/123 → /users/{id} ; ตัดค่าใน query เหลือชื่อ"""
    base, _, q = url.partition("?")
    base = base.split("#")[0]
    m = re.match(r"(?i)((?:https?|wss?)://[^/]+)(/.*)?$", base)
    headp, path = (m.group(1), m.group(2) or "") if m else ("", base)
    segs = [(_id_seg(s) or s) for s in path.split("/")]
    out = headp + "/".join(segs)
    if q:
        names = sorted({kv.split("=", 1)[0] for kv in q.split("&") if kv.split("=", 1)[0]})
        if names:
            out += "?" + "&".join(names)
    return out


_GQL = re.compile(r"\b(query|mutation|subscription)\s+([A-Za-z_][A-Za-z0-9_]{1,60})\s*[({]")
_GQL_TAG = {"query": "GQL·query", "mutation": "GQL·mutation", "subscription": "GQL·sub"}


def endpoints(text, source=""):
    """คืนรายชื่อเส้น API ที่พบ พร้อม method ที่เดาได้ รวมจุดเรียกใช้จริง ฟอร์ม ฟีด และ GraphQL"""
    host = urlparse(source).netloc
    by_key, out = {}, []
    cap = MAX_ENDPOINTS * 3

    def add(val, a, b, hint=False, method=""):
        val = val.strip()
        if val.startswith("//"):
            val = "https:" + val
        if not val or (not hint and not _looks_endpoint(val)) or _is_asset(val):
            return
        key = _clip(val)
        if key in by_key:                     # เจอซ้ำ: เติม method ให้ถ้ารอบนี้รู้แต่รอบก่อนไม่รู้
            if method and not by_key[key]["method"]:
                by_key[key]["method"] = method
            return
        if len(out) >= cap:
            return
        ext = bool(host) and bool(re.match(r"(?i)(?:https?|wss?)://", val)) and urlparse(val).netloc not in ("", host)
        entry = {"value": val, "external": ext, "at": a, "end": b, "method": method}
        by_key[key] = entry
        out.append(entry)

    for pat, grp in ((_ABS_URL, "u2"), (_REL_PATH, "u1")):
        for i, m in enumerate(pat.finditer(text)):
            if i >= _SCAN_CAP or len(out) >= cap:
                break
            raw, (a, b) = (m.group(2), m.span(2)) if grp == "u2" else (m.group(1), m.span(1))
            if pat is _ABS_URL:
                url = ("https:" + raw) if raw.startswith("//") else raw
                if _API_HINT.search(url):
                    add(url, a, b, hint=True)
            else:
                add(raw, a, b, hint=True)
    for i, m in enumerate(_CALL.finditer(text)):          # จุดเรียกใช้จริง + method
        if i >= _SCAN_CAP or len(out) >= cap:
            break
        add(m.group("u"), *m.span("u"), method=_method_of(m.group(0)))
    for i, m in enumerate(_XHR_OPEN.finditer(text)):
        if i >= _SCAN_CAP or len(out) >= cap:
            break
        add(m.group("u"), *m.span("u"), method=m.group("mth").upper())
    for pat in (_CONFIG, _FORM):
        for i, m in enumerate(pat.finditer(text)):
            if i >= _SCAN_CAP or len(out) >= cap:
                break
            add(m.group("u"), *m.span("u"))
    for i, m in enumerate(_FEED.finditer(text)):
        if i >= _SCAN_CAP or len(out) >= cap:
            break
        add(m.group(2), *m.span(2))
    # ประตูหลังบ้านที่เป็นที่อยู่ลอย ๆ (ไม่ได้อยู่ในการเรียกใช้) เช่น "/wp-login.php"
    for i, m in enumerate(_PATHISH.finditer(text)):
        if i >= _SCAN_CAP or len(out) >= cap:
            break
        raw = m.group(2)
        if not raw.startswith("//") and door_label(raw):
            add(raw, *m.span(2), hint=True)
    # GraphQL operations ที่ประกาศในโค้ด
    for i, m in enumerate(_GQL.finditer(text)):
        if i >= 300 or len(out) >= cap:
            break
        val = "graphql:" + m.group(2)
        if val not in by_key:
            entry = {"value": val, "external": False, "at": m.start(2), "end": m.end(2),
                     "method": _GQL_TAG[m.group(1).lower()]}
            by_key[val] = entry
            out.append(entry)
    return out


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
    """ปิดบังค่าที่เข้ารูปแบบคีย์/สตริงเชื่อมต่อทุกตัวในข้อความสั้น ๆ (บรรทัดโค้ดหรือที่อยู่)
    กันไม่ให้ค่าจริงหลุดออกไปหน้าเว็บ แม้จะโผล่มาในเส้น API หรือบรรทัดอื่นก็ตาม"""
    for _n, rx, _sev, _note, keep in _SECRET_RE:
        s = rx.sub(lambda m, k=keep: mask(m.group(0), k), s)
    for _n, rx in _DB_CONN_RE:
        s = rx.sub(lambda m: _mask_conn(m.group(0)), s)
    s = _DB_ADO_RE.sub(lambda m: _mask_ado(m.group(0)), s)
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
               "door": door_label(value), "method": e.get("method", ""),
               "source": source, "lang": lang,
               "line": line, "span": span, "ca": ca, "cb": cb}

    # ---- ฐานข้อมูล / SQL
    for d in databases(text, source):
        shown = d["display"]
        line, _sp, ca, cb = _window(text, d["at"], d["end"], shown)
        line = _scrub(line)
        idx = line.find(shown)
        span = (idx, idx + len(shown)) if idx >= 0 else (0, 0)
        yield {"kind": "db", "dbtype": d["dbtype"], "dbkind": d["dbkind"],
               "severity": d["severity"], "secret": d["secret"], "display": shown,
               "note": _DB_NOTE.get(d["dbkind"], ""), "source": source, "lang": lang,
               "line": line, "span": span, "ca": ca, "cb": cb}


_ROBOTS = re.compile(r"(?im)^\s*(?:dis)?allow\s*:\s*(\S+)")


def scan_robots(text, base, source):
    """อ่าน robots.txt (ไฟล์มาตรฐานที่เว็บเผยแพร่เอง) คืนเฉพาะเส้นทางที่เป็นประตูหลังบ้าน
    ไม่ได้ยิงลองเปิดที่อยู่เหล่านี้ แค่รายงานสิ่งที่เว็บระบุไว้ในไฟล์ของตัวเอง"""
    text = text or ""
    if len(text) > 200000:
        text = text[:200000]
    seen = set()
    for i, m in enumerate(_ROBOTS.finditer(text)):
        if i >= PER_PATTERN:
            break
        raw = m.group(1).strip()
        path = raw.replace("*", "")
        if not path or path == "/" or path in seen:
            continue
        seen.add(path)
        try:
            url = urljoin(base, path)
        except ValueError:
            continue
        lab = door_label(url) or door_label(path)
        if not lab:                      # เอาเฉพาะประตูหลังบ้าน จะได้ไม่กลายเป็นตัวไล่เส้นทางซ่อน
            continue
        a, b = m.span(1)
        line, _sp, ca, cb = _window(text, a, b, raw)
        idx = line.find(raw)
        span = (idx, idx + len(raw)) if idx >= 0 else (0, 0)
        yield {"kind": "endpoint", "value": url, "external": False, "door": lab,
               "source": source, "lang": "txt", "line": line, "span": span, "ca": ca, "cb": cb}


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
    dbs, db_key = [], set()
    doors, door_key = [], set()
    end_raw, end_key = [], set()
    for f in found:
        if f["kind"] == "db":
            k = (f["dbtype"], f["display"])
            if k in db_key or len(dbs) >= MAX_SECRETS:
                continue
            db_key.add(k)
            dbs.append(f)
        elif f["kind"] == "secret":
            k = (f["name"], f["masked"])
            if k in sec_key or len(secrets) >= MAX_SECRETS:
                continue
            sec_key.add(k)
            secrets.append(f)
        elif f.get("door"):
            k = _clip(f["value"])
            if k in door_key or len(doors) >= MAX_ENDPOINTS:
                continue
            door_key.add(k)
            doors.append(f)
        else:
            v = f["value"]
            if _clip(v) in door_key or v in end_key or len(end_raw) >= MAX_ENDPOINTS * 3:
                continue
            end_key.add(v)
            end_raw.append(f)

    # รวมเส้น API ที่ต่างกันแค่รหัสให้เป็นแม่แบบเดียว พร้อมนับจำนวนและรวม method
    groups = {}
    for f in end_raw:
        t = _templatize(f["value"])
        g = groups.get(t)
        if g is None:
            if len(groups) >= MAX_ENDPOINTS:
                continue
            g = groups[t] = {"n": 0, "sample": f["value"], "methods": set(), "external": bool(f["external"])}
        g["n"] += 1
        g["external"] = g["external"] or bool(f["external"])
        if f.get("method"):
            g["methods"].add(f["method"])
    ends = [{"value": g["sample"] if g["n"] == 1 else t, "template": t, "count": g["n"],
             "methods": sorted(g["methods"]), "external": g["external"]}
            for t, g in groups.items()]

    secrets.sort(key=lambda f: _SEV_RANK.get(f["severity"], 3))
    dbs.sort(key=lambda f: (_SEV_RANK.get(f["severity"], 3), f["dbtype"]))
    doors.sort(key=lambda f: (str(f.get("door")), _clip(f["value"]).lower()))
    ends.sort(key=lambda f: (f["external"], f["value"].lower()))

    risky = sum(1 for f in secrets if f["severity"] in ("high", "med"))
    public = sum(1 for f in secrets if f["severity"] == "info")
    return {"secrets": secrets, "databases": dbs, "doors": doors, "endpoints": ends,
            "stats": {"endpoints": len(ends), "secrets": len(secrets), "doors": len(doors),
                      "databases": len(dbs), "db_risky": sum(1 for f in dbs if f["severity"] == "high"),
                      "risky": risky, "public": public,
                      "external": sum(1 for f in ends if f["external"])}}
