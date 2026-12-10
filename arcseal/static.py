from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
MIME = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}
ASSETS = {"/": "index.html", **{
    f"/ui/{path.name}": path.name for path in WEB.iterdir()
    if path.is_file() and path.suffix in (".css", ".js")
}}


def resolve(path):
    if path not in ASSETS:
        return None
    file = WEB / ASSETS[path]
    return MIME[file.suffix], file.read_bytes()
