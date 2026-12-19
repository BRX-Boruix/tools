#!/usr/bin/env python3
"""门禁：**日志正文只许 ASCII**。

## 为什么

framebuffer 终端字体没有 CJK 字形，中文日志打到屏幕上就是方块。串口看着正常
（它字节透明），所以「在串口上验过」并不能证明屏幕上是好的——这是
**验证通道与被验证通道不同**造成的盲区。

## 判据（只管日志正文，不管注释与文档）

扫 Rust 源码里 info! / warn! / error! / debug! 的**格式字符串字面量**，
含非 ASCII（CJK）即报。注释、文档注释、assert! 的说明文字**不在口径内**——
那些不上屏幕。

## 基线（为什么不是「一次清干净」）

存量违规是历史包袱，一次改完会把本轮变成大范围无关改动（S39：不夹带）。
故采用项目既有范式（同 audit_posix_surface.py 的 TRIAGED）：
**存量入基线清单，新增即失败**。基线由 --write-baseline 生成；只许减小。

用法：
    python tools/checks/dist/log_ascii.py                   # 门禁
    python tools/checks/dist/log_ascii.py --list            # 列全部
    python tools/checks/dist/log_ascii.py --write-baseline  # 重写基线
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

SCAN_ROOTS = ("kernel/crates", "libsys/src", "libc/src", "shell/src",
              "init/src", "login/src", "rtld/src", "audiod/src", "intel-hda/src")

BASELINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "log_ascii_baseline.txt")

MACROS = ("info!", "warn!", "error!", "debug!")


def is_cjk(ch):
    o = ord(ch)
    return 0x4E00 <= o <= 0x9FFF or 0x3000 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF


def iter_rs():
    for base in SCAN_ROOTS:
        d = os.path.join(ROOT, base)
        if not os.path.isdir(d):
            continue
        for dirpath, dirnames, filenames in os.walk(d):
            dirnames[:] = [n for n in dirnames if n not in ("target", ".git")]
            for fn in filenames:
                if fn.endswith(".rs"):
                    yield os.path.join(dirpath, fn)


def find_macro_calls(src):
    """产出 (偏移, 宏名)；只认词元边界（挡掉 xinfo! 之类）。"""
    out = []
    for m in MACROS:
        start = 0
        while True:
            i = src.find(m, start)
            if i < 0:
                break
            start = i + 1
            prev = src[i - 1] if i > 0 else " "
            if prev.isalnum() or prev == "_":
                continue
            out.append((i, m))
    out.sort()
    return out


def string_literals_in(src, open_idx):
    """从 ( 开始配对，返回该宏调用内全部字符串字面量的 (偏移, 文本)。

    只处理普通字面量；原样串 r"..." 跳过——日志里极少用，且误判代价是
    「多报一次让人眼看」，不是漏报。
    """
    depth = 0
    i = open_idx
    n = len(src)
    lits = []
    while i < n:
        c = src[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return lits
        elif c == '"':
            j = i + 1
            buf = []
            while j < n:
                if src[j] == "\\" and j + 1 < n:
                    buf.append(src[j:j + 2])
                    j += 2
                    continue
                if src[j] == '"':
                    break
                buf.append(src[j])
                j += 1
            lits.append((i, "".join(buf)))
            i = j
        i += 1
    return lits


def scan():
    bad = []
    for path in iter_rs():
        try:
            with open(path, encoding="utf-8") as f:
                src = f.read()
        except (UnicodeDecodeError, OSError):
            continue
        for pos, macro in find_macro_calls(src):
            paren = src.find("(", pos + len(macro))
            if paren < 0 or paren > pos + len(macro) + 3:
                continue
            for lit_pos, text in string_literals_in(src, paren):
                if not any(is_cjk(ch) for ch in text):
                    continue
                line = src.count("\n", 0, lit_pos) + 1
                rel = os.path.relpath(path, ROOT).replace("\\", "/")
                bad.append((rel, line, text.strip()[:60]))
    bad.sort()
    return bad


def load_baseline():
    if not os.path.isfile(BASELINE):
        return set()
    with open(BASELINE, encoding="utf-8") as f:
        return {ln.strip() for ln in f if ln.strip() and not ln.startswith("#")}


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="列出全部违规（不过滤基线）")
    ap.add_argument("--write-baseline", action="store_true", help="重写基线文件")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    bad = scan()

    if args.write_baseline:
        with open(BASELINE, "w", encoding="utf-8", newline="\n") as f:
            f.write("# 日志正文非 ASCII 的**存量**清单（门禁只拦新增）。\n")
            f.write("# 由 log_ascii.py --write-baseline 生成；只许减小，不许增大。\n")
            for rel, line, _ in bad:
                f.write("%s:%d\n" % (rel, line))
        print("[log-ascii] 基线已写入 %d 条: %s" % (len(bad), BASELINE))
        return 0

    if args.list:
        for rel, line, text in bad:
            print("  %s:%d  %s" % (rel, line, text))
        print("[log-ascii] 全部违规 %d 条" % len(bad))
        return 0 if not bad else 1

    base = load_baseline()
    have = {"%s:%d" % (r, l) for r, l, _ in bad}
    new = [b for b in bad if "%s:%d" % (b[0], b[1]) not in base]
    stale = sorted(base - have)

    if not args.quiet:
        print("[log-ascii] 扫描到日志正文非 ASCII %d 条；基线 %d 条" % (len(bad), len(base)))
        for rel, line, text in new:
            print("  新增违规 %s:%d  %s" % (rel, line, text))
        if stale:
            print("  基线里 %d 条已不存在（可删，说明清干净了）:" % len(stale))
            for s in stale[:10]:
                print("    " + s)

    if new:
        print("[log-ascii] 失败：日志正文只许 ASCII（屏幕字体无 CJK，中文上屏即方块）")
        print("[log-ascii] 改法：日志正文改英文；注释/文档仍可用中文。")
        return 1
    print("[log-ascii] OK：无新增中文日志")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
