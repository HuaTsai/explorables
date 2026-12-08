#!/usr/bin/env python3
"""Stamp every page's link to assets/site.css and assets/site.js with ?v=<content hash>.

Usage (from anywhere):
  python3 tools/bump-assets.py

Why: the live site sits behind Cloudflare, which caches the shared CSS/JS (4 hours in
the browser, sometimes much longer at the edge) but not the HTML. A visitor could get a
new page with an old site.js, so a feature or a page relying on new shared code broke.
A new hash changes the URL, so every cache fetches the new file.

Run it after any change to assets/site.css or assets/site.js. Prints the files it
rewrote, or "ok" when every link already carries the current hash.
"""
import glob, hashlib, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def stamp(name):
    with open(os.path.join(ROOT, 'assets', name), 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()[:8]


versions = {name: stamp(name) for name in ('site.css', 'site.js')}
link = re.compile(r'(assets/(site\.(?:css|js)))(?:\?v=[0-9a-f]*)?(?=")')

changed = []
for path in sorted(glob.glob(os.path.join(ROOT, '**', '*.html'), recursive=True)):
    with open(path, encoding='utf-8') as f:
        text = f.read()
    new = link.sub(lambda m: f'{m.group(1)}?v={versions[m.group(2)]}', text)
    if new != text:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(new)
        changed.append(os.path.relpath(path, ROOT))

print('\n'.join(changed) if changed else 'ok')
