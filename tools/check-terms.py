#!/usr/bin/env python3
"""Find terms a page uses before it explains them.

Usage:
  python3 tools/check-terms.py PAGE...      # PAGE is a directory or an .html file
  python3 tools/check-terms.py              # every index.html in the repo

A term is any word wrapped in <span class="term">. For each one, this reports the
places where the same word shows up in body text before its first tooltip: a reader
going top to bottom meets the word there with no explanation yet.

Counted as body text: prose, table cells, side notes, and tooltip text of other
terms (marked "在提示裡"). Not counted: the <h1>, <code>, <pre>, and the workbench.
ASCII terms match as whole words, ignoring case; others match as substrings.

It cannot see words that are never marked as a term at all. That gap is for the
cold read in .claude/skills/reader-check.
Exit status is 1 when anything is reported.
"""
import sys, os, re, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from page_text import page_path, sections


def pattern(word):
    if re.fullmatch(r'[\x00-\x7f]+', word):
        return re.compile(r'(?<![A-Za-z0-9_])' + re.escape(word) + r'(?![A-Za-z0-9_])', re.I)
    return re.compile(re.escape(word))


def check(path):
    secs = sections(path)
    # first tooltip of each word: (section index, order)
    first_def, order = {}, 0
    for si, (_, segs) in enumerate(secs):
        for kind, text, _ in segs:
            order += 1
            if kind == 'term' and text and text not in first_def:
                first_def[text] = (si, order)
    pats = {w: pattern(w) for w in first_def}

    found = {}
    order = 0
    for si, (title, segs) in enumerate(secs):
        for kind, text, info in segs:
            order += 1
            hay = []
            if kind == 'text':
                hay.append((text, ''))
            elif kind == 'term':
                hay.append((info or '', '在提示裡'))
            for t, where in hay:
                for w, pat in pats.items():
                    if order >= first_def[w][1] or w in found:
                        continue
                    m = pat.search(t)
                    if m:
                        a, b = max(0, m.start() - 18), m.end() + 18
                        snip = ' '.join(t[a:b].split())
                        found[w] = (si, title, where, snip)
    out = []
    for w, (si, title, where, snip) in sorted(found.items(), key=lambda x: x[1][0]):
        dsi = first_def[w][0]
        tag = f'（{where}）' if where else ''
        out.append(f'  「{w}」第 {si} 節〈{title or "導言"}〉先用了{tag}：…{snip}…\n'
                   f'      提示在第 {dsi} 節〈{secs[dsi][0] or "導言"}〉')
    return out


def main():
    args = sys.argv[1:]
    paths = [page_path(a) for a in args] if args else sorted(glob.glob('**/index.html', recursive=True))
    bad = False
    for p in paths:
        out = check(p)
        if out:
            bad = True
            print(p)
            print('\n'.join(out))
    if not bad:
        print('ok: every term is explained at or before its first use')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
