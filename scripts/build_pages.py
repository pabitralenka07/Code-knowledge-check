"""Build a static GitHub Pages bundle from the Flask templates and assets."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
OUT_DIR = ROOT / "dist"


def build() -> None:
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Copy static assets (CSS + JS including static-adapter.js)
    shutil.copytree(APP_DIR / "static", OUT_DIR / "static")

    # Copy quiz JSON files and generate a discovery manifest
    quizzes_src = APP_DIR / "data" / "quizzes"
    quizzes_dst = OUT_DIR / "data" / "quizzes"
    quizzes_dst.mkdir(parents=True, exist_ok=True)

    quiz_files = sorted(p.name for p in quizzes_src.glob("*.json"))
    if not quiz_files:
        raise RuntimeError(f"No quiz JSON files found in {quizzes_src}")

    for filename in quiz_files:
        shutil.copy2(quizzes_src / filename, quizzes_dst / filename)

    (quizzes_dst / "index.json").write_text(
        json.dumps(quiz_files, indent=2) + "\n",
        encoding="utf-8",
    )

    # Render index.html with relative paths and inject static-adapter.js before app.js
    template_html = (APP_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    css_tag_src = '{{ url_for(\'static\', filename=\'css/styles.css\') }}'
    js_tag_src = '<script src="{{ url_for(\'static\', filename=\'js/app.js\') }}" defer></script>'

    if css_tag_src not in template_html or js_tag_src not in template_html:
        raise RuntimeError("Expected Flask url_for tags were not found in app/templates/index.html")

    static_html = template_html.replace(css_tag_src, "./static/css/styles.css").replace(
        js_tag_src,
        '  <script src="./static/js/static-adapter.js" defer></script>\n'
        '  <script src="./static/js/app.js" defer></script>'.lstrip(),
    )

    (OUT_DIR / "index.html").write_text(static_html, encoding="utf-8")
    (OUT_DIR / ".nojekyll").write_text("", encoding="utf-8")

    print(f"Built static GitHub Pages bundle at {OUT_DIR} ({len(quiz_files)} quizzes).")


if __name__ == "__main__":
    build()
