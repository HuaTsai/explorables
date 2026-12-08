#!/usr/bin/env python3
"""Turn one page into the plain text a reader sees, split at each <h2>.

Usage:
  python3 tools/page_text.py PAGE            # list the sections: number and title
  python3 tools/page_text.py PAGE N          # print section N (0 is the title and lead)
  python3 tools/page_text.py PAGE all        # print every section

PAGE is a directory (its index.html is read) or an .html file.

How things are rendered, so a reader without a browser sees what a browser reader sees:
  term tooltip   詞〔提示：定義〕
  side note      〔註：內容〕
  inline code    `code`
  figure (svg)   [圖：aria-label]
  workbench      [workbench：互動區，略過]
  table cell     | 分隔

Also imported by check-terms.py, which walks the same segments.
"""
import sys, os
from html.parser import HTMLParser

BLOCK = {'p', 'li', 'tr', 'pre', 'h1', 'h2', 'h3', 'ul', 'ol', 'table', 'details',
         'summary', 'div', 'header', 'section', 'thead', 'tbody'}
VOID = {'br', 'img', 'input', 'meta', 'link', 'hr', 'wbr', 'source'}


class Parser(HTMLParser):
    """Collects segments: (kind, text, info).

    kind is one of: 'h1', 'h2', 'text', 'code', 'term', 'def', 'sn', 'sn_end',
    'break', 'cell', 'figure', 'bench'.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.seg = []
        self.stack = []          # open tags: (tag, role)
        self.in_main = False
        self.skip = 0            # depth inside something we drop
        self.term = None         # [word parts, def] while inside a term span

    def role_of(self, tag, a):
        cls = (a.get('class') or '').split()
        if tag in ('script', 'style', 'template'):
            return 'drop'
        if tag == 'svg':
            self.seg.append(('figure', a.get('aria-label', ''), None))
            return 'drop'
        if tag == 'section' and 'bench' in cls:
            self.seg.append(('bench', '', None))
            return 'drop'
        if tag == 'div' and 'read-done' in cls:
            return 'drop'
        if tag == 'span' and 'term' in cls:
            self.term = [[], a.get('data-def', '')]
            return 'term'
        if tag == 'span' and 'sn' in cls:
            self.seg.append(('sn', '', None))
            return 'sn'
        if tag in ('code', 'pre'):
            return 'code'
        if tag in ('h1', 'h2'):
            return tag
        return ''

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'main':
            self.in_main = True
        if not self.in_main or tag in VOID:
            if tag == 'br' and self.in_main and not self.skip:
                self.seg.append(('break', '', None))
            return
        if self.skip:
            self.stack.append((tag, 'drop'))
            self.skip += 1
            return
        role = self.role_of(tag, a)
        self.stack.append((tag, role))
        if role == 'drop':
            self.skip += 1
        elif role in ('h1', 'h2'):
            self.seg.append((role, '', None))
        elif tag in ('td', 'th'):
            self.seg.append(('cell', '', None))
        elif tag in BLOCK:
            self.seg.append(('break', '', None))
        if tag == 'summary':
            self.seg.append(('text', '▸ 摺疊：', None))

    def handle_endtag(self, tag):
        if tag == 'main':
            self.in_main = False
        if not self.stack or tag in VOID:
            return
        # pop to the matching tag (tolerates sloppy nesting)
        while self.stack:
            t, role = self.stack.pop()
            if role == 'drop':
                self.skip -= 1
            elif role == 'term' and self.term is not None:
                word = ''.join(self.term[0]).strip()
                self.seg.append(('term', word, self.term[1]))
                self.term = None
            elif role == 'sn':
                self.seg.append(('sn_end', '', None))
            if t == tag:
                break
        if tag in BLOCK:
            self.seg.append(('break', '', None))

    def handle_data(self, data):
        if not self.in_main or self.skip:
            return
        if self.term is not None:
            self.term[0].append(data)
            return
        roles = [r for _, r in self.stack]
        if 'h1' in roles or 'h2' in roles:
            kind = 'h1' if 'h1' in roles else 'h2'
            # append to the heading opened last
            for i in range(len(self.seg) - 1, -1, -1):
                if self.seg[i][0] == kind:
                    k, t, info = self.seg[i]
                    self.seg[i] = (k, t + data, info)
                    break
            return
        kind = 'code' if 'code' in roles else 'text'
        self.seg.append((kind, data, 'pre' if any(t == 'pre' for t, _ in self.stack) else None))


def page_path(arg):
    return os.path.join(arg, 'index.html') if os.path.isdir(arg) else arg


def segments(path):
    p = Parser()
    p.feed(open(path, encoding='utf-8').read())
    return p.seg


def sections(path):
    """[(title, [segments])]; section 0 holds the h1 and everything before the first h2."""
    out = [['', []]]
    for s in segments(path):
        if s[0] == 'h1':
            out[0][0] = s[1].strip()
        elif s[0] == 'h2':
            out.append([s[1].strip(), []])
        else:
            out[-1][1].append(s)
    return out


def render(segs):
    buf = []
    for kind, text, info in segs:
        if kind == 'text':
            buf.append(text)
        elif kind == 'code':
            buf.append(text if info == 'pre' else f'`{text}`')
        elif kind == 'term':
            buf.append(f'{text}〔提示：{info}〕')
        elif kind == 'sn':
            buf.append('〔註：')
        elif kind == 'sn_end':
            buf.append('〕')
        elif kind == 'cell':
            buf.append(' | ')
        elif kind == 'break':
            buf.append('\n')
        elif kind == 'figure':
            buf.append(f'\n[圖：{text}]\n')
        elif kind == 'bench':
            buf.append('\n[workbench：逐步執行的互動區，略過]\n')
    lines = [' '.join(l.split()) if not l.startswith(' ') else l.rstrip() for l in ''.join(buf).split('\n')]
    out, blank = [], False
    for l in lines:
        if l.strip():
            out.append(l)
            blank = False
        elif not blank:
            out.append('')
            blank = True
    return '\n'.join(out).strip()


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    secs = sections(page_path(sys.argv[1]))
    if len(sys.argv) == 2:
        for i, (title, _) in enumerate(secs):
            print(f'{i}\t{title or "（標題與導言）"}')
        return
    which = range(len(secs)) if sys.argv[2] == 'all' else [int(sys.argv[2])]
    for i in which:
        title, segs = secs[i]
        print(f'## {i}. {title}\n' if i else f'# {title}\n')
        print(render(segs))
        print()


if __name__ == '__main__':
    main()
