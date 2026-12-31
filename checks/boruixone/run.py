#!/usr/bin/env python3
"""boruixone 原生 SDK 回归：构建（Rust 例 + C 例）→ 铺盘 → 起机 → 判红绿，退出码即结论。

为什么需要它：P0 的验收是「用原生 SDK 写一个 coreutils 小工具并跑通」+「1:1 包装真的能用」。
手工敲 cargo-boruix / boruix-clang、拷数据盘、起 QEMU、翻日志——那不是验收，是记性。

用法:
    python tools/checks/boruixone/run.py                  # 全流程（缺 sysroot 时现场 install）
    python tools/checks/boruixone/run.py --sysroot <dir>  # 复用已有 sysroot
    python tools/checks/boruixone/run.py --log-only <log> # 只判既有日志（秒级）

判据：
  - Rust 例 boruixone-selftest：pass=22 fail=0
  - C 例 boruixone-c-selftest：pass=26 fail=0
  - coreutils 小工具 boruixone-ls：列得出 / 且 total 行在
  - 反向断言：日志里不得出现「  FAIL 」/ 用户态致命异常
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(os.path.dirname(HERE))          # tools/
ROOT = os.path.dirname(TOOLS)                            # 工作区根
SDK = os.path.join(ROOT, "boruixone")
STAGE = os.path.join(TOOLS, "diskfiles", "3p")
PY = sys.executable

# Rust 例（cargo-boruix 产物 → 铺到数据盘的固定名字）
RUST_EXAMPLES = [
    ("examples/selftest", "boruixone-selftest", "boruixone-selftest.elf"),
    ("examples/ls", "boruixone-ls", "boruixone-ls.elf"),
]
# C 例：源文件 + 产物名
C_EXAMPLES = [
    (["c-examples/selftest.c", "c/boruixone.c"], "boruixone-c-selftest.elf"),
    (["c-examples/cat.c", "c/boruixone.c"], "boruixone-cat.elf"),
]

# (程序名, 参数)：参数可为空串。
RUN_ORDER = [
    ("boruixone-selftest.elf", ""),
    ("boruixone-c-selftest.elf", ""),
    ("boruixone-ls.elf", ""),
    ("boruixone-cat.elf", "/volumes/BORUIX_DATA/welcome.txt"),
]

EXPECT = [
    ("Rust 自测", ["BORUIXONE-SELFTEST pass=28 fail=0", "SELFTEST-CHILD ran"]),
    ("C 自测", ["BORUIXONE-C-SELFTEST pass=31 fail=0", "C-SELFTEST-CHILD ran"]),
    ("coreutils 小工具 ls", ["/:", "total "]),
    ("C cat 例", ["Welcome to BORUIX Real Ext2 Filesystem!"]),
]

NEGATIVE = [
    ("任何 FAIL 行", "  FAIL "),
    ("用户态致命异常", "[fatal] user exception"),
    ("宿主内存不足导致 QEMU 起不来", "allocate 1073741824 bytes for jit buffer"),
]

SENTINEL = "===DONE==="


def run(cmd, cwd=None, env=None, quiet=False):
    r = subprocess.run(cmd, cwd=cwd, env=env)
    if r.returncode != 0 and not quiet:
        print("  [FAIL] %s (rc=%d)" % (" ".join(cmd), r.returncode))
    return r.returncode


def ensure_sysroot(explicit):
    if explicit:
        return os.path.abspath(explicit)
    env = os.environ.get("BORUIX_SYSROOT")
    if env:
        return os.path.abspath(env)
    work = tempfile.mkdtemp(prefix="boruix-boruixone-sysroot-")
    prefix = os.path.join(work, "sysroot")
    print("[boruixone] 安装 sysroot -> " + prefix)
    rc = run([PY, os.path.join(TOOLS, "main.py"), "install", "--prefix", prefix], cwd=ROOT)
    if rc != 0:
        sys.exit("[boruixone] sysroot 安装失败；也可以改用 --sysroot <已装好的目录>")
    return prefix


def cargo_boruix():
    exe = os.path.join(ROOT, "sdk", "boruix_std", "target", "debug", "cargo-boruix")
    for cand in (exe, exe + ".exe"):
        if os.path.isfile(cand):
            return cand
    print("[boruixone] 未找到 cargo-boruix，先构建它（宿主侧）")
    run(["cargo", "build", "--manifest-path",
         os.path.join(ROOT, "sdk", "boruix_std", "cargo-boruix", "Cargo.toml")])
    for cand in (exe, exe + ".exe"):
        if os.path.isfile(cand):
            return cand
    sys.exit("[boruixone] 构建后仍未找到 cargo-boruix")


def install_header(sysroot):
    """把 <boruixone.h> 放进 sysroot/include（C 例靠 -I <sysroot>/include 找它）。"""
    src = os.path.join(SDK, "include", "boruixone.h")
    dst = os.path.join(sysroot, "include", "boruixone.h")
    if not os.path.isfile(src):
        sys.exit("[boruixone] 缺头文件：%s" % src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)


def build_rust(sysroot):
    cb = cargo_boruix()
    env = dict(os.environ)
    env["BORUIX_SYSROOT"] = sysroot
    for rel, binname, outname in RUST_EXAMPLES:
        crate = os.path.join(SDK, rel)
        print("[boruixone] cargo boruix build %s" % rel)
        rc = run([cb, "build"], cwd=crate, env=env)
        built = os.path.join(crate, "target", "x86_64-unknown-boruix", "debug", binname)
        if rc != 0 or not os.path.isfile(built):
            sys.exit("[boruixone] Rust 例构建失败：%s（rc=%d）" % (rel, rc))
        shutil.copyfile(built, os.path.join(STAGE, outname))


def build_c(sysroot):
    driver = os.path.join(sysroot, "bin", "boruix-clang.cmd")
    if not os.path.isfile(driver):
        driver = os.path.join(sysroot, "bin", "boruix-clang")
    if not os.path.isfile(driver):
        sys.exit("[boruixone] sysroot 里没有 bin/boruix-clang：%s" % sysroot)
    for srcs, outname in C_EXAMPLES:
        print("[boruixone] boruix-clang %s" % outname)
        rc = run([driver] + srcs + ["-o", outname], cwd=SDK)
        produced = os.path.join(SDK, outname)
        if rc != 0 or not os.path.isfile(produced):
            sys.exit("[boruixone] C 例构建失败：%s（rc=%d）" % (outname, rc))
        shutil.copyfile(produced, os.path.join(STAGE, outname))


def _kill_tree(proc):
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            proc.kill()
    except Exception:
        pass


def _raw(log_path):
    try:
        with open(log_path, "rb") as g:
            return g.read()
    except OSError:
        return b""


def boot(log_path, timeout_s, kernel_build=True):
    parts = []
    for prog, args in RUN_ORDER:
        cmd = "/volumes/BORUIX_DATA/3p/" + prog + ((" " + args) if args else "")
        parts.append(cmd)
        parts.append("echo ===%s===" % prog)
    parts.append("echo " + SENTINEL)
    env = dict(os.environ)
    env["BORUIX_INIT_RUN"] = " ; ".join(parts)
    # main.py 的 stdout 落在文件里（非 tty）会块缓冲，与 QEMU 的串口写同一 fd 会打架
    env["PYTHONUNBUFFERED"] = "1"
    sub = "br" if kernel_build else "run"
    print("[boruixone] 起机（main.py %s；见到 %s 即收工，串口有界等待 %d 秒）…" % (sub, SENTINEL, timeout_s))
    with open(log_path, "wb") as f:
        proc = subprocess.Popen(
            [PY, os.path.join(TOOLS, "main.py"), sub, "--serial", "--mem", "512M", "--ahci", "--redisk"],
            cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT)
        # **构建时间不算进起机等待**：br 会重建内核/用户程序/ISO，实测十几分钟；
        # 把这段时间算进去会让等待在 QEMU 刚启动时正好用尽（实测：日志停在「启动 QEMU」）。
        # 先等到 QEMU 真的起来了（日志里出现 qemu-system），再从这一刻起算起机超时。
        hard = time.time() + 3600
        while time.time() < hard:
            time.sleep(2)
            if proc.poll() is not None:
                break
            if b"qemu-system" in _raw(log_path):
                break
        deadline = time.time() + timeout_s
        seen = False
        while time.time() < deadline:
            time.sleep(2)
            if proc.poll() is not None:
                break
            if any(ln.strip() == SENTINEL for ln in _raw(log_path).decode("utf-8", "replace").splitlines()):
                seen = True
                time.sleep(2)
                break
        _kill_tree(proc)
    if not seen:
        print("[boruixone] 警告：%d 秒内没看到 %s —— 起机可能失败或链没跑完（判定会如实报缺）"
              % (timeout_s, SENTINEL))
    return seen


def judge(text):
    rows = []
    for name, needles in EXPECT:
        missing = [n for n in needles if n not in text]
        rows.append((name, not missing, "缺: " + ", ".join(missing) if missing else ""))
    for name, bad in NEGATIVE:
        rows.append((name + "（反向断言）", bad not in text, ("出现了: " + bad) if bad in text else ""))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sysroot", default=None)
    ap.add_argument("--log-only", default=None, metavar="LOG")
    ap.add_argument("--keep-log", default=None, metavar="PATH")
    ap.add_argument("--boot-timeout", type=int, default=600)
    ap.add_argument("--no-kernel-build", action="store_true",
                    help="用 main.py run 起机（不重建内核/ISO；SDK 例照样现编）——迭代用")
    a = ap.parse_args()

    if a.log_only:
        with open(a.log_only, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    else:
        sysroot = ensure_sysroot(a.sysroot)
        install_header(sysroot)
        os.makedirs(STAGE, exist_ok=True)
        build_rust(sysroot)
        build_c(sysroot)
        log = a.keep_log or os.path.join(tempfile.mkdtemp(prefix="boruix-boruixone-log-"), "serial.log")
        boot(log, a.boot_timeout, kernel_build=not a.no_kernel_build)
        print("[boruixone] 串口日志：" + log)
        with open(log, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()

    rows = judge(text)
    bad = 0
    for name, ok, why in rows:
        print("  %s %s%s" % ("[PASS]" if ok else "[FAIL]", name, (" — " + why) if why else ""))
        if not ok:
            bad += 1
    if bad:
        print("[boruixone] 判定：%d 项未过" % bad)
        return 1
    print("[boruixone] 判定：全过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
