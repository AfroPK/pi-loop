"""Display-width helpers. All layout math uses terminal cells, never len().

Wide (East Asian W/F) characters and emoji take 2 cells; combining marks, zero-width joiners and variation
selectors take 0. A variation selector 16 (U+FE0F) turns the character before it into a 2-cell emoji, as
terminals draw it. Text is never reordered or stripped (Arabic/RTL is left to the terminal)."""
import unicodedata

ZERO = {"​", "‌", "‍", "⁠", "︎"}
VS16 = "️"
ZWJ = "‍"


def char_width(ch):
    if ch in ZERO or ch == VS16:
        return 0
    if unicodedata.combining(ch):
        return 0
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me", "Cf"):
        return 0
    if cat == "Cc":
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def clusters(s):
    """Split into (text, width) display clusters: a base char plus its zero-width followers."""
    out = []
    for ch in s:
        w = char_width(ch)
        if out and (out[-1][0].endswith(ZWJ) or "🏻" <= ch <= "🏿"):
            text, cw = out[-1]                           # skin tone or the next part of a ZWJ emoji
            out[-1] = (text + ch, max(cw, 2))
        elif out and (w == 0):
            text, cw = out[-1]
            if ch == VS16 and cw == 1:
                cw = 2
            out[-1] = (text + ch, cw)
        else:
            out.append((ch, w))
    return out


def width(s):
    return sum(w for _, w in clusters(s))


def clip(s, w, ellipsis=True):
    """Cut s to at most w cells, on cluster boundaries. Adds … when something was cut (and ellipsis is on)."""
    if w <= 0:
        return ""
    if width(s) <= w:
        return s
    limit = w - 1 if ellipsis else w
    out, n = "", 0
    for text, cw in clusters(s):
        if n + cw > limit:
            break
        out += text
        n += cw
    return out + ("…" if ellipsis else "")


def pad(s, w):
    """Clip then pad with spaces to exactly w cells."""
    s = clip(s, w)
    return s + " " * (w - width(s))


def wrap(s, w, indent=0):
    """Word-wrap to w cells. Continuation lines get `indent` spaces. Long words are split on cluster boundaries."""
    if w <= indent + 4:
        return [clip(s, w)]
    lines, cur, n = [], "", 0
    first = True

    def room():
        return w if first else w - indent

    for word in _words(s):
        ww = width(word)
        if n + ww <= room():
            cur += word
            n += ww
            continue
        if word.isspace():
            lines.append(cur.rstrip())
            first = False
            cur, n = "", 0
            continue
        if cur.strip():
            lines.append(cur.rstrip())
            first = False
            cur, n = "", 0
        while width(word) > room():                      # a word longer than a line: hard split
            part = clip(word, room(), ellipsis=False)
            lines.append(part)
            first = False
            word = word[len(part):]
        cur, n = word, width(word)
    if cur or not lines:
        lines.append(cur.rstrip())
    return [lines[0]] + [" " * indent + l for l in lines[1:]]


def _words(s):
    """Split into alternating runs of spaces and non-spaces, keeping both."""
    out, cur, sp = [], "", None
    for ch in s:
        is_sp = ch == " "
        if sp is None or is_sp == sp:
            cur += ch
        else:
            out.append(cur)
            cur = ch
        sp = is_sp
    if cur:
        out.append(cur)
    return out
