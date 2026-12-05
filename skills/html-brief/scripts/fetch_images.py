# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow"]
# ///
"""R파일의 매체 후보를 받아 사진·영상 조각을 만든다.

usage: uv run <skill>/scripts/fetch_images.py <작업폴더>
_raw/*.md 안 두 절을 읽는다.
  "## 이미지 후보": `- 이미지URL — 페이지URL — 설명` → _img/ + _img/manifest.json
  "## 영상 후보":   `- 영상URL — 페이지URL — 설명 [— 시작초-끝초]` → _media/manifest.json (+ 붙여 넣을 <figure> 조각)
     YouTube·Vimeo: 내려받지 않고 youtube-nocookie·player.vimeo 임베드(시작·끝 초) + 썸네일을 _img/에 포스터로 둔다.
     mp4·webm·mov·gif 직링크: 받아서 ffmpeg로 잘라(기본 앞 20초, 가로 960 이하, H.264, 소리 없음) _media/V*.mp4 + 포스터 jpg.
이미 받은 파일은 건너뛴다. 사진은 20KB 미만·가로 400px 미만·이미지 아닌 응답은 버린다.
"""
from __future__ import annotations

import io
import sys
import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import shutil
import subprocess
import tempfile
from urllib.parse import parse_qs, urlparse

from PIL import Image

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
IMG = ROOT / "_img"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"
LINE = re.compile(r"^\s*-?\s*(https?://\S+?)\s+[—-]+\s+(https?://\S+?)\s+[—-]+\s+(.+)$")


def candidates() -> list[dict]:
    out = []
    for p in sorted((ROOT / "_raw").glob("*.md")):
        src = p.read_text(encoding="utf-8", errors="ignore")
        i = src.find("## 이미지 후보")
        if i < 0:
            continue
        j = src.find("\n## ", i + 5)
        for ln in src[i:j if j > 0 else None].splitlines():
            m = LINE.match(ln)
            if m:
                out.append({"lane": re.sub(r"\W", "", p.stem)[:12], "img": m.group(1).strip("<>()"), "page": m.group(2).strip("<>()"), "desc": m.group(3).strip()})
    return out


def fetch(c: dict, n: int) -> dict | None:
    ext = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
    for f in IMG.glob(f"L{c['lane']}_{n:03d}.*"):
        return {**c, "file": f"_img/{f.name}", "bytes": f.stat().st_size}
    try:
        req = urllib.request.Request(c["img"], headers={"User-Agent": UA, "Referer": c["page"]})
        data = urllib.request.urlopen(req, timeout=25).read()
        im = Image.open(io.BytesIO(data))
        if len(data) < 20_000 or im.width < 400 or im.format not in ext:
            return None
    except Exception:
        return None
    name = f"L{c['lane']}_{n:03d}.{ext[im.format]}"
    (IMG / name).write_bytes(data)
    return {**c, "file": f"_img/{name}", "bytes": len(data)}


MEDIA = ROOT / "_media"
VLINE = re.compile(r"^\s*-?\s*(https?://\S+?)\s+[—-]+\s+(https?://\S+?)\s+[—-]+\s+(.+?)(?:\s+[—-]+\s+(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?))?\s*$")


def vcandidates() -> list[dict]:
    out = []
    for p in sorted((ROOT / "_raw").glob("*.md")):
        src = p.read_text(encoding="utf-8", errors="ignore")
        i = src.find("## 영상 후보")
        if i < 0:
            continue
        j = src.find("\n## ", i + 5)
        for ln in src[i:j if j > 0 else None].splitlines():
            m = VLINE.match(ln)
            if m:
                out.append({"lane": re.sub(r"\W", "", p.stem)[:12], "url": m.group(1).strip("<>()"), "page": m.group(2).strip("<>()"),
                            "desc": m.group(3).strip(), "t0": float(m.group(4) or 0), "t1": float(m.group(5)) if m.group(5) else None})
    return out


def yt_id(u: str) -> str | None:
    q = urlparse(u)
    if q.netloc.endswith("youtu.be"):
        return q.path.strip("/").split("/")[0] or None
    if "youtube" in q.netloc:
        if q.path == "/watch":
            return (parse_qs(q.query).get("v") or [None])[0]
        m = re.match(r"/(?:embed|shorts|live)/([\w-]{6,})", q.path)
        return m.group(1) if m else None
    return None


def vimeo_id(u: str) -> str | None:
    m = re.search(r"vimeo\.com/(?:video/)?(\d+)", u)
    return m.group(1) if m else None


def cap(c: dict) -> str:
    host = urlparse(c["page"]).netloc.replace("www.", "")
    when = f" ({int(c['t0'])}초부터)" if c["t0"] else ""
    return f"{c['desc']}{when}. 출처: <a href=\"{c['page']}\">{host}</a>"


def get(url: str, ref: str, limit: int) -> bytes | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": ref})
        with urllib.request.urlopen(req, timeout=40) as r:
            data = r.read(limit + 1)
        return None if len(data) > limit else data
    except Exception:
        return None


def fetch_video(c: dict, n: int) -> dict | None:
    name = f"V{c['lane']}_{n:03d}"
    t0, t1 = c["t0"], c["t1"]
    if (vid := yt_id(c["url"])):
        q = f"?start={int(t0)}" + (f"&end={int(t1)}" if t1 else "") + "&rel=0"
        poster = IMG / f"{name}.jpg"
        if not poster.exists() and (b := get(f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", c["page"], 2_000_000)):
            poster.write_bytes(b)
        html = (f'<figure class="fig vid"><div class="vwrap"><iframe src="https://www.youtube-nocookie.com/embed/{vid}{q}" title="{c["desc"]}" '
                f'loading="lazy" referrerpolicy="strict-origin-when-cross-origin" allow="encrypted-media; picture-in-picture; fullscreen" allowfullscreen></iframe></div><figcaption>{cap(c)}</figcaption></figure>')
        return {**c, "kind": "youtube", "id": vid, "poster": f"_img/{poster.name}" if poster.exists() else None, "html": html}
    if (vid := vimeo_id(c["url"])):
        html = (f'<figure class="fig vid"><div class="vwrap"><iframe src="https://player.vimeo.com/video/{vid}#t={int(t0)}s" title="{c["desc"]}" '
                f'loading="lazy" allow="fullscreen; picture-in-picture" allowfullscreen></iframe></div><figcaption>{cap(c)}</figcaption></figure>')
        return {**c, "kind": "vimeo", "id": vid, "html": html}
    if not re.search(r"\.(mp4|webm|mov|m4v|gif)(\?|$)", c["url"], re.I) or not shutil.which("ffmpeg"):
        return None
    out, poster = MEDIA / f"{name}.mp4", MEDIA / f"{name}.jpg"
    if not out.exists():
        data = get(c["url"], c["page"], 200_000_000)
        if not data:
            return None
        with tempfile.NamedTemporaryFile(suffix=Path(urlparse(c["url"]).path).suffix or ".mp4") as tmp:
            tmp.write(data); tmp.flush()
            dur = (t1 - t0) if t1 else 20
            r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(t0), "-i", tmp.name, "-t", str(dur), "-an",
                                "-vf", "scale='min(960,iw)':-2,fps=30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                                "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)], capture_output=True)
            if r.returncode or not out.exists():
                return None
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "1", "-i", str(out), "-frames:v", "1", "-q:v", "4", str(poster)], capture_output=True)
    html = (f'<figure class="fig vid"><video src="_media/{out.name}"' + (f' poster="_media/{poster.name}"' if poster.exists() else "")
            + f' controls muted loop playsinline preload="metadata"></video><figcaption>{cap(c)}</figcaption></figure>')
    return {**c, "kind": "file", "file": f"_media/{out.name}", "bytes": out.stat().st_size, "html": html}


def main() -> None:
    IMG.mkdir(exist_ok=True)
    cs = candidates()
    with ThreadPoolExecutor(12) as ex:
        got = [r for r in ex.map(fetch, cs, range(1, len(cs) + 1)) if r]
    (IMG / "manifest.json").write_text(json.dumps(got, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = ["# 이미지 출처", ""] + [f"- {r['file']} — {r['desc']} — 페이지 {r['page']} — 원본 {r['img']}" for r in got]
    (IMG / "SOURCES.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    vs = vcandidates()
    vgot = []
    if vs:
        MEDIA.mkdir(exist_ok=True)
        with ThreadPoolExecutor(4) as ex:
            vgot = [r for r in ex.map(fetch_video, vs, range(1, len(vs) + 1)) if r]
        (MEDIA / "manifest.json").write_text(json.dumps(vgot, ensure_ascii=False, indent=1), encoding="utf-8")
        (MEDIA / "SNIPPETS.html").write_text("\n\n".join(f"<!-- {r['desc']} -->\n{r['html']}" for r in vgot) + "\n", encoding="utf-8")
    print(f"사진 후보 {len(cs)}  받음 {len(got)}  ·  영상 후보 {len(vs)}  준비 {len(vgot)}"
          + ("  (조각: _media/SNIPPETS.html)" if vgot else "  (영상 후보 0: _raw에 '## 영상 후보' 절을 넣으면 공식 데모 영상을 붙일 수 있다)"))


if __name__ == "__main__":
    main()
