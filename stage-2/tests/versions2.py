"""The version rules of stage 2 (spec "Versions"), written from the spec text.

`order(ecosystem, text)` returns a key that sorts as the ecosystem orders versions, and raises
ValueError for text that is not a version of the ecosystem. The tables below are explicit:
each entry of a chain is a group of spellings of one version, and the chains ascend.
"""
from __future__ import annotations

import re

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
LONGEST = 64
N = r"(?:0|[1-9][0-9]{0,8})"
_ID = r"[0-9A-Za-z-]+"
_PLAIN = re.compile(rf"({N})\.({N})\.({N})")
_WREN = re.compile(rf"({N})\.({N})\.({N})(?:-({_ID}(?:\.{_ID})*))?(?:\+{_ID}(?:\.{_ID})*)?")
_HERON = re.compile(rf"(?:({N})!)?({N}(?:\.{N}){{0,4}})(?:(a|b|rc)({N})|\.(post|dev)({N}))?")
_CRANE = re.compile(rf"(?:({N}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?")


def _plain(text):
    found = _PLAIN.fullmatch(text)
    if not found:
        raise ValueError(text)
    return tuple(int(p) for p in found.groups())


def _wren(text):
    found = _WREN.fullmatch(text)
    if not found:
        raise ValueError(text)
    core = tuple(int(p) for p in found.groups()[:3])
    if found[4] is None:
        return core, 1, ()
    ids = []
    for ident in found[4].split("."):
        if ident.isdigit():
            if not re.fullmatch(N, ident):
                raise ValueError(text)
            ids.append((1, int(ident)))      # a numeric identifier is newer than an alphanumeric
        else:
            ids.append((0, ident))
    return core, 0, tuple(ids)


_SUFFIX = {"dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, "post": 5}


def _heron(text):
    found = _HERON.fullmatch(text)
    if not found:
        raise ValueError(text)
    epoch, release, pre, pre_n, other, other_n = found.groups()
    numbers = [int(p) for p in release.split(".")]
    while numbers and numbers[-1] == 0:          # the shorter release is followed by zeros
        numbers.pop()
    kind, n = (pre, pre_n) if pre else (other, other_n)
    return int(epoch or 0), tuple(numbers), _SUFFIX[kind], int(n or 0)


def _char(c):
    """`~` is older than the end of a run, which is older than any letter; letters are older
    than `.`, which is older than `+`."""
    if c == "~":
        return (0, 0)
    if c == ".":
        return (3, 0)
    if c == "+":
        return (4, 0)
    return (2, ord(c))


_END = (1, 0)


def _crane_part(text):
    runs = []
    for letters, digits in re.findall(r"([^0-9]*)([0-9]*)", text):
        if letters or digits:
            runs.append((tuple(_char(c) for c in letters) + (_END,), int(digits or 0)))
    runs.append(((_END,), 0))                    # whatever is missing is an empty run: 0
    return tuple(runs)


def _crane(text):
    found = _CRANE.fullmatch(text)
    if not found or re.search(r"[0-9]{10,}", text):
        raise ValueError(text)
    epoch, upstream, revision = found.groups()
    return int(epoch or 0), _crane_part(upstream), _crane_part(revision or "0")


_ORDERS = {"plain": _plain, "wren": _wren, "heron": _heron, "crane": _crane}


def order(ecosystem: str, text: str):
    if ecosystem not in _ORDERS or not isinstance(text, str) or len(text) > LONGEST \
            or not text.isascii():
        raise ValueError(text)
    return _ORDERS[ecosystem](text)


def valid(ecosystem: str, text) -> bool:
    try:
        order(ecosystem, text)
        return True
    except ValueError:
        return False


def same(ecosystem: str, a: str, b: str) -> bool:
    return order(ecosystem, a) == order(ecosystem, b)


def inside(ecosystem: str, v: str, ranges) -> bool:
    at = order(ecosystem, v)
    return any((r["introduced"] is None or at >= order(ecosystem, r["introduced"]))
               and (r["fixed"] is None or at < order(ecosystem, r["fixed"])) for r in ranges)


# --- tables ---------------------------------------------------------------------------------
# CHAINS[ecosystem] ascends strictly between groups; the spellings in a group are one version.

CHAINS = {
    "plain": [
        ["0.0.0"], ["0.0.1"], ["0.1.0"], ["1.0.0"], ["1.2.9"], ["1.2.10"], ["1.9.0"],
        ["1.10.0"], ["9.0.0"], ["10.0.0"], ["99999999.0.0"], ["100000000.0.0"],
        ["999999999.999999999.999999999"]],
    "wren": [
        ["1.3.9"],
        ["1.4.0--"], ["1.4.0-0A"], ["1.4.0-Beta"], ["1.4.0-alpha"], ["1.4.0-alpha.beta"],
        ["1.4.0-alpha.1"], ["1.4.0-alpha.1.1"], ["1.4.0-alpha.2"], ["1.4.0-alpha.10"],
        ["1.4.0-beta"], ["1.4.0-rc.1"], ["1.4.0-rc.1.x"],
        ["1.4.0-rc.2", "1.4.0-rc.2+exp.7", "1.4.0-rc.2+x"],
        ["1.4.0-0"], ["1.4.0-1"], ["1.4.0-1.0"], ["1.4.0-2"], ["1.4.0-10"],
        ["1.4.0", "1.4.0+exp.7", "1.4.0+001", "1.4.0+-"],
        ["1.4.1-alpha"], ["1.4.1"], ["1.5.0"], ["2.0.0-rc.1"], ["2.0.0"], ["10.0.0"]],
    "heron": [
        ["0"], ["0.9"], ["1.0.dev0", "1.dev0", "1.0.0.dev0"], ["1.0.dev1"], ["1.0.dev10"],
        ["1.0a0", "1a0", "1.0.0a0"], ["1.0a1"], ["1.0a10"], ["1.0b0"], ["1.0b1"],
        ["1.0rc0"], ["1.0rc1", "1.0.0rc1"],
        ["1.0", "1", "1.0.0", "0!1.0", "1.0.0.0.0", "0!1"], ["1.0.post0"], ["1.0.post1"],
        ["1.0.post10"], ["1.0.0.1.dev0"], ["1.0.0.1"], ["1.0.1.dev0"], ["1.0.1"], ["1.1"],
        ["1.9"], ["1.10"], ["2.0", "2", "2.0.0"], ["99999.0"], ["1!0.1", "1!0.1.0"],
        ["1!0.1.post1"], ["2!0", "2!0.0"]],
    "crane": [
        ["0.9"], ["1.0~~"], ["1.0~"], ["1.0~a"], ["1.0~rc1"], ["1.0~rc2"], ["1.0~rc10"],
        ["1.0", "1.00", "0:1.0", "1.0-0", "1.0-00", "0:1.0-0"], ["1.0-1", "1.0-01"],
        ["1.0-2"], ["1.0-10"], ["1.0-a"], ["1.0Z"], ["1.0a", "1.0a0", "1.00a"], ["1.0a1"],
        ["1.0ab"], ["1.0b"], ["1.0.0"], ["1.0.1"], ["1.0+dfsg", "1.0+dfsg0"],
        ["1.0+dfsg.1"], ["1.1"], ["1.2", "1.2-0"], ["1.2-3"], ["1.10", "1.010"],
        ["1.10+dfsg.1"], ["2.0"], ["1:0.1", "1:0.1-0"], ["1:0.1-1"], ["2:0.9~rc1-1"],
        ["2:0.9-1"]],
}

INVALID = {
    "plain": ["1", "1.0", "1.0.0.0", "01.0.0", "1.0.0-rc1", "1.0.0 ", "1.0.0\n", "v1.0.0",
              "1.0.0+b", "1234567890.0.0", "1:1.0.0", "1.0.0a", "1.0.0.post1", ""],
    "wren": ["1.0", "1.0.0-", "1.0.0-rc..1", "1.0.0-rc.", "1.0.0-.rc", "1.0.0-01",
             "1.0.0-1234567890", "1.0.0+", "1.0.0+a..b", "1.0.0-rc_1", "01.0.0",
             "1.0.0-rc.1+", "1.0.0 ", "v1.0.0", "1.0.0-a b", "1.0.0\n", "1.0.0-rc.01",
             "1.0.0-é", "1.0.0.0", "1.0.0-rc.1+exp+7", "1.0.0--rc+", "", "1.0.0a"],
    "heron": ["", "1.2.3.4.5.6", "1!", "!1", "1.0.dev", "1.0rc", "1.0.rc1", "1.0.a1", "1.0post1",
              "1.0dev1", "1.0-1", "1.0rc1.post1", "01.0", "1..0", "v1.0", "1.0.0a",
              "1.0a1b2", "1!2!3", "1.0.post", "1.0.post01", "1.0rc01", "01!1.0", "1.0+local",
              "1.0 ", "1.0\n", "1.0.", ".1", "a1", "1.0c1", "1.0.alpha1", "1.0.0.0.0.0"],
    "crane": ["", "a1.0", ":1.0", "1:", "1.0-", "-1", "1.0-1-2", "1_0", "1.0 ", "1:2:3",
              "x:1.0", "1234567890", "1.0-1234567890", "2:1234567890.0", "01:1.0", "1.0\n",
              "1.0é", "~1.0", ".1", "1:~1.0", "1.0:1", "1.0-1:2", "-", "1.0--1"],
}



def of_length(ecosystem: str, n: int) -> str:
    """A version of the ecosystem written with exactly `n` characters (n from 14 to 70)."""
    if ecosystem == "wren":
        return "1.0.0-" + "a" * (n - 6)
    if ecosystem == "crane":
        return "1." + "a" * (n - 2)
    if ecosystem == "heron":
        sizes = [1] * 7                       # epoch, five release numbers, suffix number
        extra = n - 14
        for i in range(7):
            take = min(8, extra)
            sizes[i] += take
            extra -= take
        assert extra == 0
        epoch, *release, suffix = ("1" * k for k in sizes)
        return f"{epoch}!{'.'.join(release)}rc{suffix}"
    raise ValueError(ecosystem)
