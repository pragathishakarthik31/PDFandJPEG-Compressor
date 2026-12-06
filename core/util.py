import re


def _tok(t, n):
    t = t.strip().lower()
    if t in ("last", "end"):
        return n
    if not t.isdigit():
        raise ValueError(f"Bad page token: '{t}'")
    return int(t)


def parse_pages(spec, n):
    """'1-3,5,8-,last,5-3' -> 0-based list in the order typed. Validates range."""
    out = []
    for part in re.split(r"[,;\s]+", (spec or "").strip()):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a = _tok(a, n) if a.strip() else 1
            b = _tok(b, n) if b.strip() else n
            rng = range(a, b + 1) if a <= b else range(a, b - 1, -1)
            nums = list(rng)
        else:
            nums = [_tok(part, n)]
        for x in nums:
            if x < 1 or x > n:
                raise ValueError(f"Page {x} is outside 1-{n}")
            out.append(x - 1)
    if not out:
        raise ValueError("No pages selected")
    return out


def parse_groups(spec, n):
    """Each comma-separated part becomes its own group of pages."""
    groups = []
    for part in re.split(r"[,;]+", (spec or "").strip()):
        if part.strip():
            groups.append(parse_pages(part, n))
    if not groups:
        raise ValueError("No pages selected")
    return groups


def kb(n):
    return f"{n/1024:.1f} KB" if n < 1024 * 1024 else f"{n/1024/1024:.2f} MB"
