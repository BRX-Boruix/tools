#!/usr/bin/env python3
"""门禁：`sdk/tools/mkdisk.py`（独立数据盘工具）必须与 `tools_build/disk.py` **同源**。

两层检查：

1. **源同步**：重跑 `gen_mkdisk.py --check`，产出物必须与按符号抽取的结果逐字节相同。
2. **行为等价**：用同一份内容目录，分别由两个实现造盘，要求两镜像**除 16 字节外逐字节相同**。

   为什么允许 16 字节差异：`_write_ext2_filesystem` 把 `uuid.uuid4()` 写进 superblock 的
   `s_uuid`（偏移 104..120）——**随机**。所以（a）两次构建本就不可能逐字节相同；
   （b）这 16 字节是唯一允许的差异。若差异字节数不等于 16，说明两份实现真的分叉了。

   顺带记录一个既有事实（不在本门禁的修复范围）：因为有随机 UUID，`disk.img` 的构建**不是
   可重复的**——这与 `disk.py` 模块文档里「重复构建的结果只取决于 diskfiles 的内容」相悖。
   属文档与实现的表述差异，已记入 docs/TODO/3p.md。
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
GEN = os.path.join(ROOT, "tools", "tools_build", "gen_mkdisk.py")
MKDISK = os.path.join(ROOT, "sdk", "tools", "mkdisk.py")


def fail(msg):
    print("[mkdisk-sync] FAIL: " + msg)
    return 1


def check_source_sync():
    # **显式 utf-8 + errors="replace"**（2026-12-24 修）：`text=True` 走的是本机默认编码
    # （本机 GBK），子进程输出里只要有一个字节解不出来，读线程就抛 UnicodeDecodeError、
    # `r.stdout` 变成 None ⇒ 本脚本在 `sys.stdout.write(None)` 处**崩在输出阶段**，
    # 看起来像「检查失败」而其实是检查器自己坏了（本仓库别处已按同一纪律处理过）。
    r = subprocess.run([sys.executable, GEN, "--check"], capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    sys.stdout.write(r.stdout or "")
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
        return 1
    return 0


def build_fixture(tmp):
    src = os.path.join(tmp, "src")
    os.makedirs(os.path.join(src, "3p"), exist_ok=True)
    with open(os.path.join(src, "3p", "hello.txt"), "wb") as f:
        f.write(b"hello from the fixture\n")
    with open(os.path.join(src, "readme.bin"), "wb") as f:
        f.write(bytes(range(256)) * 40)
    return src


def check_behavior(tmp, src):
    a = os.path.join(tmp, "a.img")
    b = os.path.join(tmp, "b.img")

    # 独立工具
    r = subprocess.run([sys.executable, MKDISK, "--src", src, "--out", a],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        return fail("独立工具造盘失败")

    # 仓库实现
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    from tools_build import disk as repo_disk  # noqa: E402
    if not repo_disk.create_ext2_disk_image(b, src=src):
        return fail("仓库实现造盘失败")

    da = open(a, "rb").read()
    db = open(b, "rb").read()
    if len(da) != len(db):
        return fail("镜像大小不同: %d vs %d" % (len(da), len(db)))
    diff = [i for i in range(len(da)) if da[i] != db[i]]
    if len(diff) != 16:
        return fail("差异字节数 %d != 16（期望恰好是 superblock 的随机 uuid）" % len(diff))
    if diff[-1] - diff[0] != 15:
        return fail("差异字节不连续: %d..%d" % (diff[0], diff[-1]))
    print("[mkdisk-sync] 行为等价：%d 字节中仅 superblock uuid 16 字节不同（offset %d）"
          % (len(da), diff[0]))
    return 0


def main():
    if check_source_sync() != 0:
        return 1
    tmp = tempfile.mkdtemp(prefix="mkdisk-sync-")
    try:
        src = build_fixture(tmp)
        return check_behavior(tmp, src)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
