"""Build web/index.html: one self-contained page = template + sample files + users + rag_core.js + app_ui.js.

  python tools/build_web.py
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
sources = {p.name: p.read_text() for p in sorted((ROOT / "data" / "sources").iterdir())}
users = json.loads((ROOT / "config" / "users.json").read_text())


def js_safe(obj) -> str:
    return json.dumps(obj).replace("</", "<\\/")   # never let embedded data close the <script> tag


html = (WEB / "template.html").read_text()
html = html.replace("/*SOURCES_AND_USERS*/", f"const SOURCES = {js_safe(sources)};\nconst USERS = {js_safe(users)};")
html = html.replace("/*RAG_CORE*/", (WEB / "rag_core.js").read_text())
html = html.replace("/*APP_UI*/", (WEB / "app_ui.js").read_text())
(WEB / "index.html").write_text(html)
print(f"wrote {WEB / 'index.html'} ({len(html) // 1024} KB)")
