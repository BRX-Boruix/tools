#!/usr/bin/env python3
"""动态链接回归：一条命令跑完「编译夹具 -> 起机 -> 判红绿」，退出码即结论。

为什么需要它：此前每验一次都得手工敲 boruix-clang、拷到数据盘、起 QEMU、再人肉翻日志找
`CHAIN ok=1` 这类字串。门禁只判 5 条且依赖「这一轮到底跑了哪几个程序」——那是靠人记得住，
不是靠系统保证。

用法:
    python tools/checks/dynlink/run.py                    # 全流程（先装 sysroot，再起机，约 10 分钟）
    python tools/checks/dynlink/run.py --sysroot <dir>     # 复用已有 sysroot（快，约 5 分钟）
    python tools/checks/dynlink/run.py --log-only <log>    # 只判既有日志（秒级，迭代用）

判据（每一条都必须出现；另有三条反向断言，见 NEGATIVE）：
  - D2 基本链：写库 -> 链接 -> 直接运行 -> 跨模块调用返回值正确
  - D3 TLS：初始镜像、写入、两个 .so 里同名变量互不覆盖
  - D3 派生线程 TLS：线程有自己的块，且主线程不受影响
  - D4 dlopen/dlsym、dlopen 带 PT_TLS 的库、依赖自动装载与递归卸载
  - D4 dlclose 真正归还地址空间（反复装载落回同一基址）
  - rtld 并发：多线程同时 dlopen/dlsym/dlclose 不出错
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
CASES = os.path.join(HERE, "cases")
STAGE = os.path.join(TOOLS, "diskfiles", "3p")
PY = sys.executable

# 产物 -> boruix-clang 参数。顺序即依赖顺序（库先于用它的程序）。
def build_plan(sysso):
    return [
        ("libgreet.so", ["-shared", "greet.c", "-o", "libgreet.so"]),
        ("libtlsdemo.so", ["-shared", "tls.c", "-o", "libtlsdemo.so"]),
        ("libtlsmini.so", ["-shared", "tlsmini.c", "-o", "libtlsmini.so"]),
        ("liblay2.so", ["-shared", "lay2.c", "-o", "liblay2.so"]),
        ("liblay1.so", ["-shared", "lay1.c", "./liblay2.so", "-o", "liblay1.so"]),
        ("app.elf", ["app.c", "./libgreet.so", "-o", "app.elf"]),
        ("tlsapp4.elf", ["tlsapp4.c", "./libtlsmini.so", "./libtlsdemo.so", "-o", "tlsapp4.elf"]),
        ("tlsthreadapp.elf", ["tlsthreadapp.c", "./libtlsdemo.so", "-o", "tlsthreadapp.elf"]),
        ("dlapp.elf", ["dlapp.c", sysso, "-o", "dlapp.elf"]),
        ("dltlsapp.elf", ["dltlsapp.c", sysso, "-o", "dltlsapp.elf"]),
        ("dlchain.elf", ["dlchain.c", sysso, "-o", "dlchain.elf"]),
        ("dlcloseloop.elf", ["dlcloseloop.c", sysso, "-o", "dlcloseloop.elf"]),
        ("mtapp.elf", ["mtapp.c", sysso, "-o", "mtapp.elf"]),
    ]

# 起机执行顺序（每个程序后面跟一个可搜的标记，便于定位是哪一段失败）。
RUN_ORDER = [
    "app.elf",
    "tlsapp4.elf",
    "tlsthreadapp.elf",
    "dlapp.elf",
    "dltlsapp.elf",
    "dlchain.elf",
    "dlcloseloop.elf",
    "mtapp.elf",
]

# 正向判据：(用例名, [必须出现的子串])
EXPECT = [
    ("D2 基本链", ["APP: hello from libgreet", "APP: add(20,22)=42", "APP-done"]),
    ("D3 TLS 初始镜像/多模块", ["T1:7", "T2:42", "F1:0", "F2:99", "T3:42"]),
    ("D3 派生线程 TLS", ["TLSTHREAD ok=1"]),
    ("D4 dlopen/dlsym", ["DL-done ok=1"]),
    ("D4 dlopen 带 TLS 的库", ["DLTLS initial=7", "DLTLS after=85", "DLTLS ok=1"]),
    (
        "D4 依赖自动装载 + 递归卸载",
        [
            "CHAIN after-dlopen: l1=1 l2=1",
            "CHAIN lay1_val=42",
            "CHAIN after-dlclose: l1=0 l2=0",
            "CHAIN ok=1",
        ],
    ),
    ("D4 dlclose 归还映射", ["DLCLOSE rounds=30 ok=1"]),
    ("rtld 并发 dlopen", ["MT threads=4 rounds=10 errors=0", "MT ok=1"]),
]

# 反向判据：出现任一即 FAIL（这些是「静默坏掉」的信号）。
NEGATIVE = [
    ("用户态致命异常", "[fatal] user exception"),
    ("装载自检不一致", "**不一致**"),
    ("宿主内存不足导致 QEMU 起不来", "allocate 1073741824 bytes for jit buffer"),
]


def run(cmd, cwd=None, env=None, quiet=False):
    r = subprocess.run(cmd, cwd=cwd, env=env)
    if r.returncode != 0 and not quiet:
        print("  [FAIL] %s (rc=%d)" % (" ".join(cmd), r.returncode))
    return r.returncode


def preflight():
    """先把「工具在不在」查清楚：缺 LLVM 时 build_so/install 会以晦涩的方式失败。"""
    missing = [t for t in ("clang", "ld.lld", "llvm-nm") if shutil.which(t) is None]
    if missing:
        sys.exit(
            "[dynlink] 找不到工具：%s\n"
             "          把 LLVM 的 bin 目录加进 PATH（或设 BORUIX_CLANG/BORUIX_LLD/BORUIX_NM 指向绝对路径）。"
            % ", ".join(missing)
        )


def ensure_sysroot(explicit):
    if explicit:
        return os.path.abspath(explicit)
    env = os.environ.get("BORUIX_SYSROOT")
    if env:
        return os.path.abspath(env)
    # **共享 libc 必须先生成**：`install` 只搬运它，不构建它。顺序不能反。
    print("[dynlink] 构建共享 libc（build_so.py，约 2 分钟）")
    rc = run([PY, os.path.join(TOOLS, "tools_build", "build_so.py"), "--no-stage"], cwd=ROOT)
    if rc != 0:
        sys.exit("[dynlink] 共享 libc 构建失败")
    work = tempfile.mkdtemp(prefix="boruix-dynlink-sysroot-")
    prefix = os.path.join(work, "sysroot")
    print("[dynlink] 安装 sysroot -> " + prefix)
    rc = run([PY, os.path.join(TOOLS, "main.py"), "install", "--prefix", prefix], cwd=ROOT)
    if rc != 0:
        sys.exit("[dynlink] sysroot 安装失败；也可以改用 --sysroot <已装好的目录>")
    return prefix


def build_cases(sysroot):
    driver = os.path.join(sysroot, "bin", "boruix-clang.cmd")
    if not os.path.isfile(driver):
        driver = os.path.join(sysroot, "bin", "boruix-clang")
    sysso = os.path.join(sysroot, "lib", "libboruixc.so")
    if not os.path.isfile(driver):
        sys.exit("[dynlink] sysroot 里没有 bin/boruix-clang：%s" % sysroot)
    if not os.path.isfile(sysso):
        sys.exit("[dynlink] sysroot 里没有 lib/libboruixc.so：%s" % sysroot)
    os.makedirs(STAGE, exist_ok=True)
    print("[dynlink] 编译夹具（%d 个产物）" % len(build_plan(sysso)))
    for out, args in build_plan(sysso):
        rc = run([driver] + args, cwd=CASES, quiet=True)
        produced = os.path.join(CASES, out)
        if rc != 0 or not os.path.isfile(produced):
            sys.exit("[dynlink] 编译失败：%s（rc=%d）" % (out, rc))
        shutil.copy(produced, os.path.join(STAGE, out))
    print("[dynlink] 已铺到数据盘：" + STAGE)


SENTINEL = "===DONE==="


def _kill_tree(proc):
    """连同子进程一起杀掉（Windows 上 QEMU 是 main.py 的子进程，单杀 python 不够）。"""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True)
        else:
            proc.kill()
    except Exception:
        pass


def boot(log_path, timeout_s):
    # 链尾追加一个哨兵：判「整条链跑完」而不是「最后一个程序打印了」。
    parts = []
    for prog in RUN_ORDER:
        parts.append("/volumes/BORUIX_DATA/3p/" + prog)
        parts.append("echo ===%s===" % prog)
    parts.append("echo " + SENTINEL)
    env = dict(os.environ)
    env["BORUIX_INIT_RUN"] = " ; ".join(parts)
    print("[dynlink] 起机（有界等待 %d 秒，见到 %s 即收工）…" % (timeout_s, SENTINEL))
    with open(log_path, "w", encoding="utf-8", errors="replace") as f:
        proc = subprocess.Popen(
            [PY, os.path.join(TOOLS, "main.py"), "br", "--serial", "--mem", "512M", "--ahci", "--redisk"],
            cwd=ROOT,
            env=env,
            stdout=f,
            stderr=subprocess.STDOUT,
        )
        deadline = time.time() + timeout_s
        seen = False
        while time.time() < deadline:
            time.sleep(2)
            if proc.poll() is not None:
                break
            # **必须按「整行等于哨兵」判**：init 会把整条命令行原样打到串口，
            # 于是 `===DONE===` 在**命令回显**里就出现过一次（实测：立刻被判成「跑完了」，
            # 2 秒后杀掉 QEMU，日志几乎是空的）。shell 的 `echo` 输出是**单独一行**，
            # 用整行相等就能把两者分开。
            try:
                with open(log_path, "r", encoding="utf-8", errors="replace") as g:
                    lines = g.readlines()
            except OSError:
                lines = []
            if any(ln.strip() == SENTINEL for ln in lines):
                seen = True
                time.sleep(2)  # 给最后几行输出一点落盘时间
                break
        _kill_tree(proc)
    if not seen:
        print("[dynlink] 警告：%d 秒内没看到 %s —— 起机可能失败或链没跑完（判定会如实报缺）"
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
    ap.add_argument("--sysroot", default=None, help="复用已有 sysroot（缺省则现场 install 一个到临时目录）")
    ap.add_argument("--log-only", default=None, metavar="LOG", help="只判定既有日志，不起机")
    ap.add_argument("--keep-log", default=None, metavar="PATH", help="把这次的串口日志留到这里")
    ap.add_argument("--boot-timeout", type=int, default=600,
                    help="起机的有界等待秒数（默认 600；见到 ===DONE=== 会提前收工）")
    a = ap.parse_args()

    if a.log_only:
        with open(a.log_only, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
        rows = judge(text)
    else:
        preflight()
        sysroot = ensure_sysroot(a.sysroot)
        build_cases(sysroot)
        log_path = a.keep_log or os.path.join(tempfile.mkdtemp(prefix="boruix-dynlink-log-"), "run.log")
        boot(log_path, a.boot_timeout)
        print("[dynlink] 日志: " + log_path)
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
        rows = judge(text)

    print()
    ok_all = True
    for name, ok, detail in rows:
        print("  %-6s %s%s" % ("PASS" if ok else "FAIL", name, "" if ok else "    " + detail))
        ok_all = ok_all and ok
    print()
    if ok_all:
        print("DYN-LINK REGRESSION: PASS")
        return 0
    print("DYN-LINK REGRESSION: FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
