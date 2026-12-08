#!/usr/bin/env python3
"""Local dev server: serves the site like `python3 -m http.server`, plus in-browser editing.

Usage (from the repo root):
  python3 tools/dev-server.py            # http://127.0.0.1:8765/
  python3 tools/dev-server.py 9000
  python3 tools/dev-server.py 8765 --log edits.jsonl   # also append every save (old and new source) to a file

Every HTML page it serves gets a small editor injected on the way out; the files on
disk are never touched by that. Click 「編輯」 at the bottom left, then click a paragraph,
list item, heading, table cell or code block: a box opens with that element's source
HTML, its own tags included, so one <p> can become a <p> plus a <ul>. Saving replaces
exactly that span of the file, runs tools/check-punct.py, and
reloads the page.

The homepage also gets a 「草稿」 section listing _draft/*/index.html. GitHub Pages
(Jekyll) never publishes folders that start with "_", so drafts are seen only here.

The deployed site is the plain files, so it never sees any of this.

Safety: listens on 127.0.0.1 only; saves need a same-origin request with an
X-Dev-Edit header, a path inside the repo, and a file that has not changed since the
page was loaded (otherwise the save is refused and the page asks you to reload).
"""
import sys, os, re, glob, json, hashlib, subprocess, time
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = None
EDITABLE = {'p', 'li', 'h1', 'h2', 'h3', 'summary', 'td', 'th', 'pre'}
SKIP = {'script', 'style', 'svg', 'template'}


class Spans(HTMLParser):
    """Finds the span [a, b) of every editable element inside <main>, start tag to end tag."""

    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.text = text
        self.line_start = [0]
        for i, ch in enumerate(text):
            if ch == '\n':
                self.line_start.append(i + 1)
        self.stack = []          # (tag, start, start_tag_close, editable, dropped)
        self.spans = []          # (insert_at, a, b)
        self.in_main = False
        self.skip = 0

    def off(self):
        line, col = self.getpos()
        return self.line_start[line - 1] + col

    def handle_starttag(self, tag, attrs):
        start = self.off()
        raw = self.get_starttag_text()
        end = start + len(raw)
        if tag == 'main':
            self.in_main = True
        cls = (dict(attrs).get('class') or '').split()
        drop = tag in SKIP or (tag == 'section' and 'bench' in cls)
        if drop or self.skip:
            self.skip += 1
            self.stack.append((tag, start, None, False, True))
            return
        if tag in ('br', 'img', 'input', 'meta', 'link', 'hr', 'wbr'):
            return
        editable = self.in_main and tag in EDITABLE
        close = end - (2 if raw.endswith('/>') else 1)
        self.stack.append((tag, start, close, editable, False))

    def handle_endtag(self, tag):
        if tag == 'main':
            self.in_main = False
        pos = self.off()
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                popped = self.stack[i:]
                del self.stack[i:]
                for t, _, _, _, dropped in popped:
                    if dropped:
                        self.skip -= 1
                t, start, close, editable, dropped = popped[0]
                if editable and not dropped:
                    self.spans.append((close, start, self.text.index('>', pos) + 1))
                return


def version(text):
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:16]


def inject(text, urlpath):
    p = Spans(text)
    p.feed(text)
    out = text
    for close, a, b in sorted(p.spans, reverse=True):
        out = out[:close] + f' data-edit="{a}:{b}"' + out[close:]
    cfg = json.dumps({'path': urlpath, 'ver': version(text)})
    tail = f'<script>window.__DEV_EDIT = {cfg};</script>\n<script src="/__dev/edit.js"></script>\n'
    i = out.rfind('</body>')
    return out[:i] + tail + out[i:] if i >= 0 else out + tail


def add_drafts(html):
    """Homepage only: append a section linking every _draft/<name>/index.html."""
    rows = []
    for path in sorted(glob.glob(os.path.join(ROOT, '_draft', '*', 'index.html'))):
        text = open(path, encoding='utf-8').read()
        title = re.search(r'<title>(.*?)</title>', text, re.S)
        desc = re.search(r'<meta name="description" content="([^"]*)"', text)
        href = os.path.relpath(os.path.dirname(path), ROOT) + '/'
        rows.append(f'<li><a class="entry" href="{href}"><div class="text">'
                    f'<h3>{title.group(1) if title else href}</h3>'
                    f'<p>{desc.group(1) if desc else ""}</p></div></a></li>')
    i = html.rfind('</main>')
    if not rows or i < 0:
        return html
    section = ('<section>\n<h2>草稿 <span class="badge outline">只在本機</span></h2>\n'
               '<ul class="entries">' + ''.join(rows) + '</ul>\n</section>\n')
    return html[:i] + section + html[i:]


def resolve(urlpath):
    """URL path of a page -> file on disk, or None if it is outside the repo."""
    rel = urlpath.lstrip('/')
    if rel == '' or rel.endswith('/'):
        rel += 'index.html'
    full = os.path.realpath(os.path.join(ROOT, rel))
    if not full.startswith(ROOT + os.sep) or not full.endswith('.html'):
        return None
    return full


def punct(full):
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'check-punct.py')],
                       cwd=ROOT, capture_output=True, text=True)
    rel = os.path.relpath(full, ROOT)
    lines = [l for l in r.stdout.splitlines() if l.startswith(rel + ':')]
    return '\n'.join(lines)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=ROOT, **kw)

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def send_body(self, code, body, ctype):
        data = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def json(self, code, obj):
        self.send_body(code, json.dumps(obj, ensure_ascii=False), 'application/json; charset=utf-8')

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == '/__dev/edit.js':
            return self.send_body(200, EDIT_JS, 'text/javascript; charset=utf-8')
        fs = self.translate_path(url.path)
        if os.path.isdir(fs):
            if not url.path.endswith('/'):
                return super().do_GET()          # let it redirect to the slash form
            fs = os.path.join(fs, 'index.html')
        if fs.endswith('.html') and os.path.isfile(fs):
            text = open(fs, encoding='utf-8').read()
            page = url.path if url.path.endswith('.html') else url.path + 'index.html'
            body = inject(text, page)
            if page == '/index.html':
                body = add_drafts(body)
            return self.send_body(200, body, 'text/html; charset=utf-8')
        return super().do_GET()

    def guard(self):
        host = self.headers.get('Host', '')
        origin = self.headers.get('Origin')
        if self.headers.get('X-Dev-Edit') != '1':
            return '缺少 X-Dev-Edit 標頭'
        if origin is not None and origin != f'http://{host}':
            return f'來源不符：{origin}'
        return None

    def do_POST(self):
        url = urlparse(self.path)
        if url.path not in ('/__dev/src', '/__dev/save'):
            return self.json(404, {'error': 'not found'})
        bad = self.guard()
        if bad:
            return self.json(403, {'error': bad})
        req = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
        full = resolve(req.get('path', ''))
        if not full or not os.path.isfile(full):
            return self.json(400, {'error': '路徑不在網站裡'})
        text = open(full, encoding='utf-8').read()
        if version(text) != req.get('ver'):
            return self.json(409, {'error': '檔案在你載入頁面之後改過了，請重新載入再編輯。'})
        a, b = (int(x) for x in req.get('range', '0:0').split(':'))
        if not (0 <= a <= b <= len(text)):
            return self.json(400, {'error': '範圍不對'})
        if url.path == '/__dev/src':
            return self.json(200, {'src': text[a:b]})
        if text[a:b] != req.get('old'):
            return self.json(409, {'error': '這一段在你開啟之後改過了，請重新載入再編輯。'})
        new = req.get('new', '')
        out = text[:a] + new + text[b:]
        with open(full, 'w', encoding='utf-8') as f:
            f.write(out)
        self.log_message('saved %s [%d:%d] %d -> %d chars', os.path.relpath(full, ROOT), a, b, b - a, len(new))
        if LOG:
            with open(LOG, 'a', encoding='utf-8') as f:
                f.write(json.dumps({'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'file': os.path.relpath(full, ROOT),
                                    'old': text[a:b], 'new': new}, ensure_ascii=False) + '\n')
        return self.json(200, {'ok': True, 'punct': punct(full)})


EDIT_JS = r'''
(() => {
  const cfg = window.__DEV_EDIT;
  const KEY = 'dev-edit-on';
  const css = document.createElement('style');
  css.textContent = `
    .dev-toggle { position: fixed; left: 12px; bottom: 12px; z-index: 9999; font: 13px system-ui, sans-serif;
      padding: 6px 12px; border-radius: 6px; border: 1px solid var(--line, #888); background: var(--surface, #fff);
      color: var(--ink, #111); cursor: pointer; }
    .dev-toggle.on { background: var(--mark-soft, #fff3c4); border-color: var(--mark, #c90); }
    body.dev-editing [data-edit]:hover { outline: 2px dashed var(--mark, #c90); outline-offset: 2px; cursor: text; }
    .dev-panel { position: fixed; left: 0; right: 0; bottom: 0; z-index: 10000; background: var(--surface, #fff);
      color: var(--ink, #111); border-top: 2px solid var(--mark, #c90); padding: 10px 14px; box-shadow: 0 -4px 16px #0003;
      font: 13px system-ui, sans-serif; }
    .dev-panel textarea { width: 100%; box-sizing: border-box; height: 34vh; font: 13px/1.5 ui-monospace, monospace;
      background: var(--bg, #fafafa); color: var(--ink, #111); border: 1px solid var(--line, #888); border-radius: 4px; padding: 8px; }
    .dev-panel .bar { display: flex; gap: 8px; align-items: center; margin-top: 8px; flex-wrap: wrap; }
    .dev-panel .msg { flex: 1; white-space: pre-wrap; color: var(--muted, #666); }
    .dev-panel .msg.err { color: var(--miss, #b00); }
    .dev-panel button { font: inherit; padding: 4px 12px; cursor: pointer; }
    [data-edit].dev-current { outline: 2px solid var(--mark, #c90); outline-offset: 2px; }`;
  document.head.appendChild(css);

  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'dev-toggle';
  document.body.appendChild(toggle);
  let on = sessionStorage.getItem(KEY) === '1';
  const paint = () => {
    toggle.textContent = on ? '編輯中（點段落）' : '編輯';
    toggle.classList.toggle('on', on);
    document.body.classList.toggle('dev-editing', on);
  };
  toggle.onclick = () => { on = !on; sessionStorage.setItem(KEY, on ? '1' : '0'); paint(); };
  paint();

  const call = async (url, body) => {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Dev-Edit': '1' },
      body: JSON.stringify({ path: cfg.path, ver: cfg.ver, ...body }) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.status);
    return j;
  };

  let panel = null;
  const close = () => {
    if (!panel) return;
    panel.el.remove();
    panel.target.classList.remove('dev-current');
    panel = null;
  };

  const open = async target => {
    close();
    const range = target.dataset.edit;
    let src;
    try { src = (await call('/__dev/src', { range })).src; }
    catch (e) { alert(e.message); return; }
    const el = document.createElement('div');
    el.className = 'dev-panel';
    el.innerHTML = `<textarea spellcheck="false"></textarea>
      <div class="bar"><span class="msg">&lt;${target.tagName.toLowerCase()}&gt; 的原始碼。Ctrl+Enter 儲存，Esc 取消。</span>
      <button type="button" data-a="cancel">取消</button><button type="button" data-a="save">儲存</button></div>`;
    const ta = el.querySelector('textarea');
    const msg = el.querySelector('.msg');
    ta.value = src;
    document.body.appendChild(el);
    target.classList.add('dev-current');
    panel = { el, target };
    ta.focus();
    const save = async () => {
      if (ta.value === src) { close(); return; }
      msg.className = 'msg'; msg.textContent = '儲存中…';
      try {
        const r = await call('/__dev/save', { range, old: src, new: ta.value });
        sessionStorage.setItem('dev-edit-scroll', String(scrollY));
        if (r.punct) sessionStorage.setItem('dev-edit-punct', r.punct);
        location.reload();
      } catch (e) { msg.className = 'msg err'; msg.textContent = e.message; }
    };
    el.querySelector('[data-a=save]').onclick = save;
    el.querySelector('[data-a=cancel]').onclick = close;
    ta.addEventListener('keydown', e => {
      if (e.key === 'Escape') close();
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); }
    });
  };

  document.addEventListener('click', e => {
    if (!on || e.target.closest('.dev-panel, .dev-toggle')) return;
    const t = e.target.closest('[data-edit]');
    if (!t) return;
    e.preventDefault();
    e.stopPropagation();
    open(t);
  }, true);

  const y = sessionStorage.getItem('dev-edit-scroll');
  if (y !== null) { sessionStorage.removeItem('dev-edit-scroll'); addEventListener('load', () => scrollTo(0, +y)); }
  const p = sessionStorage.getItem('dev-edit-punct');
  if (p) {
    sessionStorage.removeItem('dev-edit-punct');
    const el = document.createElement('div');
    el.className = 'dev-panel';
    el.innerHTML = '<div class="bar"><span class="msg err"></span><button type="button">關閉</button></div>';
    el.querySelector('.msg').textContent = '已儲存，但 check-punct 有意見（可以再改，或之後跑 --fix）：\n' + p;
    el.querySelector('button').onclick = () => el.remove();
    document.body.appendChild(el);
  }
})();
'''


def main():
    global LOG
    args = sys.argv[1:]
    if '--log' in args:
        i = args.index('--log')
        LOG = os.path.abspath(args[i + 1])
        del args[i:i + 2]
    port = int(args[0]) if args else 8765
    srv = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    print(f'serving {ROOT} at http://127.0.0.1:{port}/ (in-browser editing on)')
    srv.serve_forever()


if __name__ == '__main__':
    main()
