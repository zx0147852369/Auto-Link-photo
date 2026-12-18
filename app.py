# -*- coding: utf-8 -*-
"""
app.py — เว็บเซิร์ฟเวอร์
รัน:  python app.py   แล้วเปิด http://127.0.0.1:5000
"""

import io
import json
import os
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, jsonify, render_template, request, Response, send_file

import auth
import render
import security
from imagelinks import guess_ext, sniff
from scraper import (
    _ascii_url,
    ScrapeError, scan, scan_iter, head_info, filename_of, USER_AGENT,
)

app = Flask(__name__)


def _save_name(url, data, fallback="image"):
    """ชื่อไฟล์ตอนบันทึก ลิงก์จำนวนมากไม่มีนามสกุล ดูชนิดจากเนื้อไฟล์แทน ไม่อย่างนั้นเปิดในเครื่องไม่ได้"""
    name = filename_of(url) or fallback
    if not guess_ext(url) or "." not in name:
        name = re.sub(r'[\\/:*?"<>|]+', "_", name)[:120] + "." + (sniff(data[:4096])[0] or "jpg")
    return name


try:
    app.json.ensure_ascii = False
except AttributeError:
    app.config["JSON_AS_ASCII"] = False

auth.install(app)          # ระบบเข้าสู่ระบบ (Google + รหัสผ่าน) · ปิดไว้ก่อน ดู auth.login_enabled()

# หน้าค้นหาเปิดให้ทุกคนใช้โดยไม่ต้องเข้าสู่ระบบ เซิร์ฟเวอร์จึงต้องไม่ยอมไปดึงที่อยู่ในเครือข่ายภายใน
# (เครื่องตัวเอง, เครือข่ายส่วนตัวของ Railway, ที่อยู่ข้อมูลเครื่องคลาวด์) ไม่ว่าจะมาทางไหน
security.install_network_guard(
    lambda: bool(app.config.get("APP_CONFIG", {}).get("allow_private_network")))


def _bool(v, default=False):
    if v is None:
        return default
    return str(v).lower() in ("1", "true", "yes", "on")


@app.route("/")
def index():
    return render_template("index.html")


# ------------------------------------------------------------ สแกนแบบสตรีม

@app.get("/api/scan-stream")
def api_scan_stream():
    """ส่งความคืบหน้าแบบเรียลไทม์ด้วย Server-Sent Events"""
    url = request.args.get("url", "")
    level = int(request.args.get("level", 2) or 2)
    find = "api" if request.args.get("find") == "api" else "images"
    opts = dict(
        level=max(1, min(3, level)),
        find=find,
        include_data_uri=_bool(request.args.get("data_uri")),
        follow_pages=_bool(request.args.get("follow")),
        find_originals=_bool(request.args.get("originals"), True),
        verify=_bool(request.args.get("verify"), True),
    )

    def gen():
        def sse(event, data):
            return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        # บรรทัดโค้ดของการค้นหารอบนี้ ประกอบ HTML เสร็จจากที่นี่ หน้าเว็บแค่วางต่อท้าย
        view = render.TraceView()
        try:
            for kind, payload in scan_iter(url, trace=True, **opts):
                if kind == "trace":
                    yield sse("trace", view.event(payload))
                elif kind == "ping":
                    yield ": ping\n\n"
                elif kind == "progress":
                    yield sse("progress", payload)
                elif kind == "result":
                    payload["ok"] = True
                    if payload.get("mode") == "api":
                        payload["count"] = (len(payload.get("secrets", [])) + len(payload.get("databases", []))
                                            + len(payload.get("doors", [])) + len(payload.get("endpoints", [])))
                        payload["summary"] = render.api_summary(payload)
                        payload["panel_html"] = render.api_panel(payload)
                        # ค่าคีย์จริงถูกปิดบังที่ apifind แล้ว ส่งออกเฉพาะ panel ที่ประกอบเสร็จ
                        for k in ("secrets", "databases", "doors", "endpoints"):
                            payload.pop(k, None)
                    else:
                        payload["count"] = len(payload["images"])
                        payload["summary"] = render.scan_summary(payload)
                    yield sse("result", payload)
        except ScrapeError as e:
            yield sse("failed", {"error": str(e)})
        except Exception:
            yield sse("failed", {"error": "เกิดข้อผิดพลาดระหว่างประมวลผลหน้าเว็บนี้"})

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache",
                             "X-Accel-Buffering": "no",
                             "Connection": "keep-alive"})


@app.post("/api/scan")
def api_scan():
    """สแกนแบบคำขอเดียว (สำรองกรณีเบราว์เซอร์ไม่รองรับ SSE)"""
    d = request.get_json(silent=True) or {}
    try:
        res = scan(
            d.get("url", ""),
            level=max(1, min(3, int(d.get("level", 2) or 2))),
            include_data_uri=bool(d.get("include_data_uri")),
            follow_pages=bool(d.get("follow_pages")),
            find_originals=bool(d.get("find_originals", True)),
            verify=bool(d.get("verify", True)),
        )
    except ScrapeError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception:
        return jsonify({"ok": False,
                        "error": "เกิดข้อผิดพลาดระหว่างประมวลผลหน้าเว็บนี้"}), 500
    res["ok"] = True
    res["count"] = len(res["images"])
    return jsonify(res)


@app.post("/api/inspect")
def api_inspect():
    d = request.get_json(silent=True) or {}
    urls = [u for u in (d.get("urls") or [])
            if isinstance(u, str) and u.startswith(("http://", "https://"))][:80]
    if not urls:
        return jsonify({"ok": True, "results": {}})
    with ThreadPoolExecutor(max_workers=12) as ex:
        results = dict(zip(urls, ex.map(head_info, urls)))
    return jsonify({"ok": True, "results": results})


@app.get("/api/proxy")
def api_proxy():
    """ส่งต่อรูปภาพเพื่อใช้แสดงตัวอย่าง (เลี่ยงการบล็อกลิงก์ข้ามเว็บ)"""
    url = request.args.get("url", "")
    if not url.startswith(("http://", "https://")):
        return "", 400
    try:
        r = requests.get(url, timeout=15, stream=True,
                         headers={"User-Agent": USER_AGENT, "Referer": _ascii_url(url)})
    except requests.exceptions.RequestException:
        return "", 502
    return Response(r.iter_content(65536),
                    content_type=r.headers.get("Content-Type", "application/octet-stream"),
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/api/download")
def api_download():
    url = request.args.get("url", "")
    if not url.startswith(("http://", "https://")):
        return "", 400
    try:
        r = requests.get(url, timeout=30,
                         headers={"User-Agent": USER_AGENT, "Referer": _ascii_url(url)})
        r.raise_for_status()
    except requests.exceptions.RequestException:
        return "", 502
    return send_file(io.BytesIO(r.content),
                     mimetype=r.headers.get("Content-Type", "application/octet-stream"),
                     as_attachment=True, download_name=_save_name(url, r.content))


@app.post("/api/download-zip")
def api_download_zip():
    d = request.get_json(silent=True) or {}
    urls = [u for u in (d.get("urls") or [])
            if isinstance(u, str) and u.startswith(("http://", "https://"))][:150]
    if not urls:
        return jsonify({"ok": False, "error": "ยังไม่ได้เลือกรายการ"}), 400

    def grab(u):
        try:
            r = requests.get(u, timeout=25,
                             headers={"User-Agent": USER_AGENT, "Referer": _ascii_url(u)})
            r.raise_for_status()
            return u, r.content
        except requests.exceptions.RequestException:
            return u, None

    with ThreadPoolExecutor(max_workers=8) as ex:
        fetched = list(ex.map(grab, urls))

    buf, used = io.BytesIO(), set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, (u, content) in enumerate(fetched, 1):
            if content is None:
                continue
            name = _save_name(u, content, f"image_{i}")
            base, ext = os.path.splitext(name)
            n, final = 1, name
            while final in used:
                final = f"{base}_{n}{ext}"
                n += 1
            used.add(final)
            zf.writestr(final, content)
        zf.writestr("_links.txt", "\n".join(urls))
    buf.seek(0)
    return send_file(buf, mimetype="application/zip",
                     as_attachment=True, download_name="images.zip")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    # บนโฮสต์ (Railway ตั้ง PORT ให้) ต้องเปิดรับจากภายนอกด้วย 0.0.0.0 ไม่งั้นพร็อกซีเข้าไม่ถึงแล้วขึ้น 502
    # รันในเครื่องตัวเองยังเปิดแค่ 127.0.0.1 เหมือนเดิม · ตั้ง HOST เองเพื่อบังคับค่าได้
    host = os.environ.get("HOST") or ("0.0.0.0" if "PORT" in os.environ else "127.0.0.1")
    print(f"\n  เปิดใช้งานที่  http://{host}:{port}\n")
    app.run(host=host, port=port, debug=False, threaded=True)
