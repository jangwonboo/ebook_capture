"""Deploy the reader app to Vercel: `python reader/deploy.py` (add --preview for a non-production deployment).

Only the files listed in APP_FILES are uploaded. They are copied to a temporary folder and deployed from
there, so nothing else in reader/ (the library's books, notes files, config.local.js) can go along, whatever
.vercelignore says. After the upload the deployment's file list is read back and checked; if anything
unexpected is there the deployment is removed.

Needs the Vercel CLI signed in (`vercel login`) and reader/.vercel/project.json (`vercel link`).
Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

READER = Path(__file__).resolve().parent
APP_FILES = [
    "index.html", "styles.css", "app.js", "notes.js", "editor.js", "epub.js", "math.js", "google.js", "export.js", "library.js",
    "config.example.js", "robots.txt", "vercel.json",
]
VERCEL = "vercel.cmd" if os.name == "nt" else "vercel"


def run(args: list[str], cwd: Path, stdout_only: bool = False) -> str:
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    done = subprocess.run([VERCEL, *args], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return (done.stdout or "") if stdout_only else (done.stdout or "") + (done.stderr or "")


def first_json(text: str):
    """The first JSON value in `text` (the CLI prints banners around it)."""
    decoder = json.JSONDecoder()
    for start, char in enumerate(text):
        if char in "[{":
            try:
                return decoder.raw_decode(text, start)[0]
            except ValueError:
                continue
    raise ValueError("no JSON in output")


def file_names(tree: list[dict], prefix: str = "") -> list[str]:
    names: list[str] = []
    for node in tree:
        path = prefix + node["name"]
        if node.get("type") == "directory":
            names += file_names(node.get("children", []), path + "/")
        else:
            names.append(path)
    return names


def main() -> None:
    link = READER / ".vercel" / "project.json"
    if not link.is_file():
        sys.exit("reader/.vercel/project.json 이 없습니다. reader 폴더에서 `vercel link`를 먼저 하세요.")
    missing = [name for name in APP_FILES if not (READER / name).is_file()]
    if missing:
        sys.exit(f"앱 파일이 없습니다: {missing}")

    with tempfile.TemporaryDirectory(prefix="reader-deploy-", ignore_cleanup_errors=True) as tmp:
        stage = Path(tmp)
        for name in APP_FILES:
            shutil.copy2(READER / name, stage / name)
        (stage / ".vercel").mkdir()
        shutil.copy2(link, stage / ".vercel" / "project.json")

        args = ["deploy", "--yes"] + ([] if "--preview" in sys.argv else ["--prod"])
        out = run(args, stage)
        urls = re.findall(r"https://[a-z0-9.-]+\.vercel\.app", out)
        if not urls:
            sys.exit("배포하지 못했습니다:\n" + out[-1500:])
        deployment = next((u for u in urls if re.search(r"-[a-z0-9]{9}-", u)), urls[0])

        # Read the uploaded file list back and compare it with the allowlist.
        ident = re.search(r"dpl_[A-Za-z0-9]+", run(["inspect", deployment], stage))
        listing = run(["api", f"/v6/deployments/{ident.group(0)}/files"], stage, stdout_only=True) if ident else ""
        try:
            data = first_json(listing)
            uploaded = sorted(n.split("/", 1)[1] if n.startswith("src/") else n for n in file_names(data if isinstance(data, list) else data.get("files", [])))
        except (ValueError, KeyError):
            sys.exit(f"배포는 됐지만 파일 목록을 확인하지 못했습니다: {deployment}\n`vercel inspect`로 직접 확인하세요.")
        extra = [name for name in uploaded if name not in APP_FILES]
        if extra:
            run(["remove", deployment, "--yes"], stage)
            sys.exit(f"허용하지 않은 파일이 올라가 배포를 삭제했습니다: {extra}")

    aliases = sorted(set(urls) - {deployment})
    print(f"배포 완료: {deployment}")
    for alias in aliases:
        print(f"  주소: {alias}")
    print(f"  올라간 파일 {len(uploaded)}개: {', '.join(uploaded)}")


if __name__ == "__main__":
    main()
