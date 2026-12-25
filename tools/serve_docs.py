#!/usr/bin/env python3
"""Lecture web locale et élégante du dépôt droneviewer, Python stdlib seul.

Usage : python3 tools/serve_docs.py [--host 0.0.0.0] [--port 8000]
Convertit le Markdown du dépôt (README + wiki/) en HTML avec feuille de
style intégrée, navigation latérale, tableaux, code et images.
Lecture seule, anti-traversée de répertoire, aucun paquet à installer.
"""
import argparse
import html
import mimetypes
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent

CSS = """
:root{--bg:#f7f7f5;--surface:#fff;--text:#1c1e21;--muted:#5b6068;--border:#e2e2dc;
--accent:#0b6e99;--code-bg:#f0f0ec;--th-bg:#eef3f6;--shadow:0 1px 4px rgba(0,0,0,.06)}
@media(prefers-color-scheme:dark){:root{--bg:#16181d;--surface:#1e2128;--text:#e6e8ec;
--muted:#9aa1ad;--border:#2e333d;--accent:#4db8e8;--code-bg:#262b34;--th-bg:#232a33;
--shadow:0 1px 4px rgba(0,0,0,.4)}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
font:16px/1.65 -apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
.layout{display:flex;max-width:1180px;margin:0 auto;min-height:100vh}
nav{width:250px;flex:0 0 250px;padding:28px 18px;position:sticky;top:0;height:100vh;
overflow-y:auto;border-right:1px solid var(--border)}
nav .brand{font-weight:700;font-size:1.15rem;margin-bottom:4px}
nav .brand a{color:var(--text);text-decoration:none}
nav .sub{color:var(--muted);font-size:.82rem;margin-bottom:20px}
nav h2{font-size:.78rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);
margin:20px 0 8px}
nav a.page{display:block;padding:6px 10px;border-radius:8px;color:var(--text);
text-decoration:none;font-size:.93rem}
nav a.page:hover{background:var(--code-bg)}
nav a.page.active{background:var(--th-bg);color:var(--accent);font-weight:600}
main{flex:1;min-width:0;padding:36px 44px 80px}
article{background:var(--surface);border:1px solid var(--border);border-radius:14px;
box-shadow:var(--shadow);padding:38px 46px;max-width:860px}
h1{font-size:1.9rem;line-height:1.25;margin:.1em 0 .6em}
h2{font-size:1.4rem;margin:1.6em 0 .55em;padding-bottom:.3em;border-bottom:1px solid var(--border)}
h3{font-size:1.15rem;margin:1.4em 0 .45em}
h4{font-size:1rem;margin:1.2em 0 .4em}
p{margin:.75em 0}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
code{background:var(--code-bg);border-radius:5px;padding:.12em .38em;
font:.88em ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
pre{background:var(--code-bg);border:1px solid var(--border);border-radius:10px;
padding:16px 18px;overflow-x:auto}
pre code{background:none;padding:0;font-size:.86rem;line-height:1.55}
blockquote{margin:1em 0;padding:.4em 1.1em;border-left:4px solid var(--accent);
color:var(--muted);background:var(--th-bg);border-radius:0 10px 10px 0}
ul,ol{padding-left:1.5em}
li{margin:.32em 0}
img{max-width:100%;height:auto;border-radius:10px;border:1px solid var(--border)}
.tablewrap{overflow-x:auto;margin:1em 0}
table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{border:1px solid var(--border);padding:8px 11px;text-align:left;vertical-align:top}
th{background:var(--th-bg);font-weight:600}
tr:nth-child(even) td{background:color-mix(in srgb,var(--surface) 55%,var(--bg))}
hr{border:none;border-top:1px solid var(--border);margin:2em 0}
footer{color:var(--muted);font-size:.85rem;margin-top:26px;max-width:860px}
@media(max-width:820px){.layout{flex-direction:column}
nav{width:auto;flex:none;height:auto;position:static;border-right:none;
border-bottom:1px solid var(--border)}
main{padding:20px 14px 50px}article{padding:24px 20px}}
"""

NAV = [
    ("Présentation", [("README", "Présentation du projet")]),
    ("Wiki", [
        ("wiki/Home", "Accueil du wiki"),
        ("wiki/Mode-d-emploi-spectateur", "Mode d'emploi spectateur"),
        ("wiki/Mode-d-emploi-organisateur", "Mode d'emploi organisateur"),
        ("wiki/Sur-le-terrain-en-mode-point-d-acces", "Sur le terrain, en AP"),
        ("wiki/Vous-sentez-vous-arme-pour-reproduire", "Armé pour reproduire ?"),
        ("wiki/Architecture-technique", "Architecture technique"),
        ("wiki/Matrice-materielle", "Matrice matérielle"),
        ("wiki/Reproduction-vibe-coding", "Reproduction : vibe coding"),
        ("wiki/Reproduction-Ansible", "Reproduction : Ansible"),
        ("wiki/Reproduction-scripting-systeme", "Reproduction : scripting"),
        ("wiki/Retour-d-experience", "Retour d'expérience"),
        ("wiki/Depannage-et-FAQ", "Dépannage et FAQ"),
        ("wiki/Avertissement-et-responsabilite", "Avertissement"),
    ]),
]


def rewrite_url(url, page_dir):
    """Réécrit un lien Markdown interne vers la page rendue / l'image servie."""
    if re.match(r"^(https?://|mailto:|#)", url):
        return url
    path, _, frag = url.partition("#")
    if not path:
        return url
    # Lien wiki sans extension, ex. (Matrice-materielle) depuis wiki/
    target = (ROOT / page_dir / path).resolve()
    if target.suffix == "" and (target.with_suffix(".md")).is_file():
        target = target.with_suffix(".md")
    if path.endswith("/"):
        target = (ROOT / path / "Home.md").resolve()
    try:
        rel = target.relative_to(ROOT)
    except ValueError:
        return url
    out = "/" + quote(str(rel))
    return out + ("#" + frag if frag else "")


def inline(text, page_dir):
    """Formatage en ligne : code, images, liens, gras, italique, <img> brut."""
    out, pos = [], 0
    token = re.compile(
        r"(`[^`]+`)"
        r"|(!\[[^\]]*\]\([^)]+\))"
        r"|(\[[^\]]+\]\([^)]+\))"
        r"|(<img\s[^>]+>)"
        r"|(\*\*[^*]+\*\*)"
        r"|(\*[^*\n]+\*)"
    )
    for m in token.finditer(text):
        out.append(html.escape(text[pos:m.start()]))
        tok = m.group(0)
        if tok.startswith("`"):
            out.append("<code>" + html.escape(tok[1:-1]) + "</code>")
        elif tok.startswith("!["):
            alt, url = re.match(r"!\[([^\]]*)\]\(([^)]+)\)", tok).groups()
            out.append(f'<img src="{html.escape(rewrite_url(url, page_dir), quote=True)}" '
                       f'alt="{html.escape(alt, quote=True)}">')
        elif tok.startswith("["):
            label, url = re.match(r"\[([^\]]+)\]\(([^)]+)\)", tok).groups()
            out.append(f'<a href="{html.escape(rewrite_url(url, page_dir), quote=True)}">'
                       f"{inline(label, page_dir)}</a>")
        elif tok.startswith("<img"):
            src = re.search(r'src="([^"]+)"', tok)
            if src:
                tok = tok.replace(src.group(1), rewrite_url(src.group(1), page_dir))
            out.append(tok)
        elif tok.startswith("**"):
            out.append("<strong>" + inline(tok[2:-2], page_dir) + "</strong>")
        else:
            out.append("<em>" + inline(tok[1:-1], page_dir) + "</em>")
        pos = m.end()
    out.append(html.escape(text[pos:]))
    return "".join(out)


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def render_markdown(md, page_dir):
    """Convertisseur Markdown maison, sous-ensemble suffisant pour ce dépôt."""
    lines, out, i = md.split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            buf = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                buf.append(lines[i]); i += 1
            i += 1
            out.append("<pre><code>" + html.escape("\n".join(buf)) + "</code></pre>")
        elif re.match(r"#{1,6}\s", line):
            level = len(line) - len(line.lstrip("#"))
            text = line[level:].strip()
            out.append(f'<h{level} id="{slug(text)}">{inline(text, page_dir)}</h{level}>')
            i += 1
        elif re.match(r"^\s*(-{3,}|\*{3,})\s*$", line):
            out.append("<hr>"); i += 1
        elif line.startswith("|") and i + 1 < len(lines) and \
                re.match(r"^\|[\s:|-]+\|$", lines[i + 1].strip()):
            def cells(row):
                return [c.strip() for c in row.strip().strip("|").split("|")]
            head = cells(line); i += 2; rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append(cells(lines[i])); i += 1
            t = ['<div class="tablewrap"><table><thead><tr>']
            t += [f"<th>{inline(c, page_dir)}</th>" for c in head]
            t.append("</tr></thead><tbody>")
            for row in rows:
                t.append("<tr>" + "".join(
                    f"<td>{inline(c, page_dir)}</td>" for c in row) + "</tr>")
            t.append("</tbody></table></div>")
            out.append("".join(t))
        elif line.startswith(">"):
            buf = []
            while i < len(lines) and lines[i].startswith(">"):
                buf.append(lines[i].lstrip("> ").rstrip()); i += 1
            out.append("<blockquote>" +
                       render_markdown("\n".join(buf), page_dir) + "</blockquote>")
        elif re.match(r"^\s*[-*+]\s", line) or re.match(r"^\s*\d+\.\s", line):
            ordered = bool(re.match(r"^\s*\d+\.\s", line))
            items = []
            while i < len(lines):
                m = re.match(r"^\s*(?:[-*+]|\d+\.)\s+(.*)$", lines[i])
                if m:
                    items.append(m.group(1)); i += 1
                elif lines[i].strip() and lines[i].startswith(("  ", "\t")) and items:
                    items[-1] += " " + lines[i].strip(); i += 1
                else:
                    break
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(
                f"<li>{inline(it, page_dir)}</li>" for it in items) + f"</{tag}>")
        elif not line.strip():
            i += 1
        else:
            buf = [line.strip()]; i += 1
            while i < len(lines) and lines[i].strip() and not re.match(
                    r"(#{1,6}\s|```|>|\||\s*[-*+]\s|\s*\d+\.\s)", lines[i]):
                buf.append(lines[i].strip()); i += 1
            out.append("<p>" + inline(" ".join(buf), page_dir) + "</p>")
    return "\n".join(out)


def page_html(title, body, active):
    nav = ['<div class="brand"><a href="/">droneviewer</a></div>',
           '<div class="sub">Lecture locale du dépôt</div>']
    for section, pages in NAV:
        nav.append(f"<h2>{html.escape(section)}</h2>")
        for path, label in pages:
            cls = "page active" if path == active else "page"
            nav.append(f'<a class="{cls}" href="/{path}.md">{html.escape(label)}</a>')
    return ("<!DOCTYPE html>\n<html lang=\"fr\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{html.escape(title)} — droneviewer</title>"
            f"<style>{CSS}</style></head><body><div class=\"layout\">"
            f"<nav>{''.join(nav)}</nav><main><article>{body}</article>"
            "<footer>Projet personnel partagé tel quel, sans support ni garantie. "
            "Voir la page Avertissement.</footer></main></div></body></html>")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def send_bytes(self, data, ctype, status=200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path in ("/", "/index.html"):
            path = "/README.md"
        target = (ROOT / path.lstrip("/")).resolve()
        if ROOT not in target.parents and target != ROOT:
            return self.send_bytes(b"403", "text/plain", 403)
        if target.is_dir():
            home = target / "Home.md"
            if home.is_file():
                target = home
            else:
                return self.send_bytes(b"404", "text/plain", 404)
        if not target.is_file():
            return self.send_bytes(b"404", "text/plain", 404)
        if target.suffix == ".md":
            md = target.read_text(encoding="utf-8")
            rel = str(target.relative_to(ROOT))[:-3]
            title = next((l.lstrip("# ").strip() for l in md.split("\n")
                          if l.startswith("# ")), rel)
            body = render_markdown(md, str(target.parent.relative_to(ROOT))
                                   if target.parent != ROOT else "")
            return self.send_bytes(page_html(title, body, rel).encode(),
                                   "text/html; charset=utf-8")
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        return self.send_bytes(target.read_bytes(), ctype)

    do_HEAD = do_GET


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"droneviewer docs : http://{args.host}:{args.port}/  (racine {ROOT})",
          flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
