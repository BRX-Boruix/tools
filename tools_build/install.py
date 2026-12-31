"""install 子命令：产出一个可交付给第三方的 sysroot（3P1-2）。

布局（<prefix> 由 --prefix 给定）：
    <prefix>/include/            C 头文件（libc/include/*.h + csrc/*.h）
    <prefix>/lib/libc.a          Rust 实现的 C 标准库（staticlib）
    <prefix>/lib/linker.ld       用户态链接脚本
    <prefix>/lib/user_main.o     C 入口桥接（_start -> user_main -> main）
    <prefix>/lib/                （预留：阶段 5 的共享库）
    <prefix>/bin/boruix-clang    C 驱动（一条命令编出可运行 ELF）
    <prefix>/boruix.json         目标定义（来自 sdk/boruix.json）
    <prefix>/cargo-config.toml   cargo 配置模板（3P1-3）

为什么 cargo-config.toml 与驱动脚本由本命令**生成**而不是直接拷贝：它们必须携带
<prefix> 的绝对路径（链接脚本、sysroot 根）。仓库里的源文件保持机器无关（S01），
机器相关的东西只出现在生成物里——这是 sysroot 这种产物的本分。
"""

import os
import shutil
import subprocess
import sys

from . import config
from .util import err, info

DRIVER_TEMPLATE = r'''#!/usr/bin/env python3
"""boruix-clang - 用本 sysroot 把一个 C 程序编成可运行的 BORUIX ELF。

用法:
    boruix-clang hello.c            # 产出 ./hello.elf（默认名取自源文件）
    boruix-clang hello.c -o out.elf

sysroot 由 `python tools/main.py install --prefix <dir>` 生成；本脚本通过自身路径
定位 sysroot（`<sysroot>/bin/boruix-clang`），因此**整个目录可以整体搬移**。

链接配方（为什么不是 crt0.o）：
  入口 `_start` 由 libc.a 内的 libsys 提供，它调用 `user_main`；C 程序的入口叫 `main`，
  由 <sysroot>/lib/user_main.o 桥接。crt0.S 自带强 `_start`，与 libc.a 的入口互斥
  （实测 duplicate symbol: _start），故 sysroot 不用它。
"""
import os
import shutil
import subprocess
import sys

SYSROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INCLUDE = os.path.join(SYSROOT, "include")
LIB = os.path.join(SYSROOT, "lib")

# 安装时探测到的宿主工具链（绝对路径）。环境变量可显式覆盖（S16：自动探测必须
# 同时提供手动覆盖手段）；两者都不可用时按 PATH 兜底，再不行如实报错。
DEFAULT_CLANG = r"__CLANG__"
DEFAULT_LLD = r"__LLD__"


def _pick(env_key, default, name):
    cand = os.environ.get(env_key) or default
    if not cand or not os.path.isfile(cand):
        cand = shutil.which(name)
    if not cand:
        sys.stderr.write("boruix-clang: cannot find " + name + " (set " + env_key + ")\n")
        sys.exit(1)
    return cand


def main(argv):
    srcs = [a for a in argv if not a.startswith("-") and a.endswith(".c")]
    if not srcs:
        sys.stderr.write(__doc__)
        return 1
    # 默认产物名取**第一个源文件**的名字（foo.c -> foo.elf）。此前写死 hello.elf，于是
    # `boruix-clang wclite.c` 会产出 hello.elf，容易被误当成别的程序。
    out = os.path.splitext(os.path.basename(srcs[0]))[0] + ".elf"
    if "-o" in argv:
        out = argv[argv.index("-o") + 1]
    clang = _pick("BORUIX_CLANG", DEFAULT_CLANG, "clang")
    lld = _pick("BORUIX_LLD", DEFAULT_LLD, "ld.lld")
    # **-shared**：产出可被 rtld 装载的动态库（需 -fPIC；可执行程序仍用 -fno-pic）。
    shared = "-shared" in argv
    # **链接了共享库就要 PIE**：程序会被 rtld 装到任意基址，绝对地址必须相对化。
    pie = (not shared) and any(a.endswith(".so") for a in argv)
    # **PIE 必须链共享 libc**：静态 libc.a 含绝对立即数重定位，动态链接器无法修正，
    # 程序被装到非链接基址后这些引用全部失效（实测：跳入口即崩）。
    libc_link = os.path.join(LIB, "libboruixc.so") if (pie and os.path.isfile(os.path.join(LIB, "libboruixc.so"))) else os.path.join(LIB, "libc.a")
    cc = [clang, "--target=x86_64-unknown-none", "-ffreestanding", "-fno-builtin",
          "-fno-stack-protector", ("-fPIC" if (shared or pie) else "-fno-pic"),
          ("-ftls-model=initial-exec" if shared else "-O2"), "-I", INCLUDE]
    # `-L<dir>` / `-l<name>`：透传给链接器，使程序产生正确的 DT_NEEDED。
    # 同时转发**直接的 `.so` 文件参数**——`-l` 解析在当前链接形态下不生效（实测），
    # 而把 `.so` 当输入文件交给 ld.lld 可以正确产生 DT_NEEDED。
    # **`-o` 后面的名字不是输入**（2026-12-24 实测）：`-o liblay1.so` 会让输出名也被当成
    # 输入 `.so`，于是 `liblay1.so` 里出现 `DT_NEEDED liblay1.so`（自己依赖自己）。
    out_operand = argv[argv.index("-o") + 1] if "-o" in argv else None
    libargs = [a for a in argv
               if (a.startswith("-L") or a.startswith("-l") or a.endswith(".so"))
               and a != out_operand]
    objs = []
    for s in srcs:
        o = os.path.splitext(s)[0] + ".o"
        r = subprocess.run(cc + ["-c", s, "-o", o])
        if r.returncode != 0:
            return r.returncode
        objs.append(o)
    if shared:
        # 动态库：不设入口、不链 user_main.o；带 SONAME 供 DT_NEEDED 匹配。
        soname = os.path.basename(out)
        # **必须用「不带 crt」的那份 libc**：带 crt 的 libc.a 里的 `_start` 引用
        # `user_main`，一旦被拉进来，`.so` 就留下 `UND user_main`。链接期看不出来
        # （exe 自己有），但 **dlopen 时会因急切解析失败而报「未定义符号 user_main」**
        # ——2026-12-23 实测。故 `-shared` 优先用 `libc_nocrt.a`（install 时一并产出）。
        nocrt = os.path.join(LIB, "libc_nocrt.a")
        crt_lib = nocrt if os.path.isfile(nocrt) else os.path.join(LIB, "libc.a")
        # **`-shared` 也要转发 `.so` 参数**（2026-12-24 实测缺它）：库依赖库是最常见的
        # 插件形态，而此前 `-shared` 分支把 `libargs` 漏了 ⇒ `liblay1.so` 里根本没有
        # `DT_NEEDED liblay2.so`，运行期只能靠调用方手工先 dlopen 一遍。
        shlink = [lld, "-shared", "-soname", soname, "-z", "norelro", "-o", out] + objs + libargs + [
            crt_lib, "-z", "noexecstack"]
        return subprocess.run(shlink).returncode
    # **`-u _start` 不能省**：链接了 .so 之后，`-e _start` 不再强制从 libc.a 拉入该符号，
    # 结果是 `_start` 保持 weak undefined、`e_entry` 为 0（实测），程序无法执行。
    link = [lld, "-o", out, "-e", "_start", "-u", "_start", "-nostdlib",
            ("-pie" if pie else "-no-pie"),
            "-T", os.path.join(LIB, ("linker-pie.ld" if pie else "linker.ld")),
            # **入口桥接用 argv 版**：本系统 argv[0] 是整条命令行，裸版会让 C 程序
            # 看不到任何参数（与 gcc/config/boruix.h 的 STARTFILE_SPEC 同一条理由）。
            os.path.join(LIB, "crt_start.o"), os.path.join(LIB, "user_main_argv.o")] + objs + [
            libc_link] + libargs + [
            "-z", "noexecstack",
            # **必须 norelro**：ld.lld 默认 -z relro，会为数据段生成 GNU_RELRO，把第一个
            # RW 段拆成两个**共享同一页**的 PT_LOAD（实测：0x445d68 落在 0x445000 页，
            # 与前一 LOAD 同页）→ 内核按页映射两次 → AlreadyExists(17)。静态 ET_EXEC 没有
            # 动态链接器去施加 RELRO，故它本无意义。
            "-z", "norelro",
# **--rosegment**：让只读段与可执行段各自成页。否则动态程序里 `.dynsym/.rela`
# 那一段会与 `.text` 共享同一页 → 内核按页映射两次 → AlreadyExists(17)（实测）。
            "--rosegment",
            ]
    r = subprocess.run(link)
    if r.returncode != 0:
        return r.returncode
    print("[boruix-clang] " + out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))'''

CARGO_CONFIG_TEMPLATE = """# BORUIX 用户级 cargo 配置（由 install 生成，3P1-3）。
# 放在工程根 .cargo/config.toml 即可：目标定义、链接脚本与 TLS 模型都在这里固化，
# 工程本身因此不需要 build.rs，也不需要自带 linker.ld。
#
# 目标是**按规范三元组名**使用的（3P2-4）：RUST_TARGET_PATH 指向 sysroot，cargo 在那里
# 找到 x86_64-unknown-boruix.json。rustc 加载自定义目标规格要求 -Zunstable-options。

[build]
target = "x86_64-unknown-boruix"
rustflags = ["-Zunstable-options", "-Clink-arg=-T{ld}", "-Ztls-model=local-exec"]

[env]
RUST_TARGET_PATH = "{prefix}"

[unstable]
# 自定义目标没有预编译的 core/alloc，必须自己构建（内建 x86_64-unknown-none 才有）。
# alloc 是 libsys 的依赖 buddy_system_allocator 所必需——实测只列 core 会报
# "can't find crate for alloc"。
build-std = ["core", "alloc"]
"""


def _run(cmd, cwd=None, env=None):
    r = subprocess.run(cmd, cwd=cwd or config.PROJECT_ROOT, env=env)
    if r.returncode != 0:
        err("命令失败（%d）: %s" % (r.returncode, " ".join(cmd)))
    return r.returncode


def _toolchain():
    """向 csrc/build_c.py 索取已验证可用的 clang/lld（不在本仓重复探测逻辑）。"""
    out = subprocess.run(
        [sys.executable, os.path.join(config.PROJECT_ROOT, "csrc", "build_c.py"),
         "--print-toolchain"],
        capture_output=True, text=True, cwd=os.path.join(config.PROJECT_ROOT, "csrc"),
    )
    if out.returncode != 0:
        return None, None
    clang = lld = None
    for line in out.stdout.splitlines():
        if line.startswith("CLANG="):
            clang = line[len("CLANG="):].strip()
        elif line.startswith("LLD="):
            lld = line[len("LLD="):].strip()
    return clang, lld


def cmd(args) -> int:
    prefix = os.path.abspath(args.prefix)
    profile = "debug" if args.debug else "release"
    lib_dir = os.path.join(prefix, "lib")
    inc_dir = os.path.join(prefix, "include")
    bin_dir = os.path.join(prefix, "bin")
    for d in (lib_dir, inc_dir, bin_dir):
        os.makedirs(d, exist_ok=True)

    # **必须用用户态目标构建 libc.a**：C 程序由 clang 按**硬件 SSE 浮点 ABI** 编译；若库用内核的
    # soft-float 目标（x86_64-unknown-none，`-sse...+soft-float`）构建，则任何跨 C↔Rust 边界的
    # double 都是坏的——实测 sqrt/floor/ceil/fabs/pow 与 printf("%.1f") 全部 FAIL，而同程序的
    # ctype/string/stdlib 全过（是 ABI 不是符号缺失）。
    target_name = "x86_64-unknown-boruix"
    target_dir = os.path.join(config.PROJECT_ROOT, "sdk")
    if not os.path.isfile(os.path.join(target_dir, target_name + ".json")):
        err("未找到用户态目标规格: " + os.path.join(target_dir, target_name + ".json"))
        return 1
    env = dict(os.environ)
    env["RUST_TARGET_PATH"] = target_dir
    # 目标域 rustflags：自定义目标要 -Zunstable-options；TLS 模型是本系统正确性的硬要求。
    env["CARGO_TARGET_X86_64_UNKNOWN_BORUIX_RUSTFLAGS"] = (
        "-Zunstable-options -Ztls-model=local-exec"
    )
    info("编译 libc.a (%s, 目标 %s)" % (profile, target_name))
    rc = _run(["cargo", "build",
               "--manifest-path", os.path.join(config.PROJECT_ROOT, "libc", "Cargo.toml"),
               "-Z", "build-std=core,alloc",
               "--target", target_name] + (["--release"] if profile == "release" else []),
              env=env)
    if rc != 0:
        return rc
    src_a = os.path.join(config.PROJECT_ROOT, "libc", "target", target_name, profile, "liblibc.a")
    if not os.path.isfile(src_a):
        err("未找到 liblibc.a: " + src_a)
        return 1
    shutil.copy(src_a, os.path.join(lib_dir, "libc.a"))

    # **共享 libc 也铺一份**（`libboruixc.so`）：`-pie` 程序链的是它，缺了它任何
    # 「链接了 .so 的 C 程序」都链不出来。它是 `build_so.py` 的产物，此处只**搬运**：
    # 存在就拷（顺带保证 sysroot 自洽），不存在就给出可操作指引，而不是让下游报
    # 「没有 lib/libboruixc.so」这种看不出该做什么的错。
    so_src = os.path.join(config.PROJECT_ROOT, "libc", "target", target_name, profile, "libboruixc.so.1")
    if os.path.isfile(so_src):
        shutil.copy(so_src, os.path.join(lib_dir, "libboruixc.so"))
        info("共享 libc 已就位：lib/libboruixc.so")
    else:
        info("提示：未找到 %s —— 需要先跑 python tools/tools_build/build_so.py，" % so_src)
        info("      否则 -pie 程序（任何链接了 .so 的 C 程序）无法链接。")

    # **再产一份「不带进程入口」的 libc**（`libc_nocrt.a`），专供 `-shared`。
    #
    # 为什么必须有：默认构建带 `crt` feature，里面的 `_start` 会引用 `user_main`；
    # 只要有一个归档成员被拉进来，`_start` 就跟着进来，于是 `.so` 里留下
    # `UND user_main`。链接期看不出来（exe 自己就有 user_main），但 **dlopen 时就炸**：
    #
    #     dlopen: .../libgreet.so 重定位失败: 未定义符号 user_main
    #
    # （2026-12-23 实测。rtld 是**急切**解析，不会替你忽略未定义符号。）
    # 产物落在**独立的 target 目录**：两次构建产出同名 `liblibc.a`，同一路径会互相
    # 覆盖——那是「静默取错东西」的典型坑，必须物理隔开。
    info("编译 libc_nocrt.a (--no-default-features, 目标 %s)" % target_name)
    nocrt_dir = os.path.join(config.PROJECT_ROOT, "libc", "target-nocrt")
    rc = _run(["cargo", "build",
               "--manifest-path", os.path.join(config.PROJECT_ROOT, "libc", "Cargo.toml"),
               "--no-default-features",
               "-Z", "build-std=core,alloc",
               "--target", target_name,
               "--target-dir", nocrt_dir] + (["--release"] if profile == "release" else []),
              env=env)
    if rc != 0:
        return rc
    src_nocrt = os.path.join(nocrt_dir, target_name, profile, "liblibc.a")
    if not os.path.isfile(src_nocrt):
        err("未找到 libc_nocrt.a: " + src_nocrt)
        return 1
    shutil.copy(src_nocrt, os.path.join(lib_dir, "libc_nocrt.a"))

    info("编译 C 运行时对象 (user_main.o)")
    rc = _run([sys.executable, os.path.join(config.PROJECT_ROOT, "csrc", "build_c.py"),
               "--rt-only", lib_dir], cwd=os.path.join(config.PROJECT_ROOT, "csrc"))
    if rc != 0:
        return rc

    # 头文件：**只取 libc/include/**（与 lib/libc.a 配套的那一套）。
    #
    # 为什么不连 csrc/*.h 一起拷：两个目录存在**同名但内容不同**的文件（实测：
    # csrc/boruix.h 是 freestanding 运行时的 int 0x80 声明，libc/include/boruix.h 是
    # POSIX 聚合头）。合并进同一个 include/ 会静默覆盖其一——宁可少给一份，也不给错的一份。
    # freestanding C 运行时（crtrt.c 那一族）由 csrc/build_c.py 自带 -I 使用，不经 sysroot。
    inc_src = os.path.join(config.PROJECT_ROOT, "libc", "include")
    # **递归**拷贝：POSIX 头有 sys/ 子目录（sys/mman.h、sys/stat.h、sys/types.h）；
    # 此前只 listdir 一层，子目录会被静默漏掉——那种「库在、头不在」的缺口最难查。
    shutil.copytree(inc_src, inc_dir, dirs_exist_ok=True)

    # **同一套 C 头再铺一份到 <prefix>/usr/include**。
    #
    # 为什么必须有两处：GCC 的 `NATIVE_SYSTEM_HEADER_DIR` 默认是 `/usr/include`，
    # 而它被拼成 `CROSS_SYSTEM_HEADER_DIR = $(TARGET_SYSTEM_ROOT)/usr/include`——
    # 于是装好的 `x86_64-boruix-g++` 在只有 `<sysroot>/include` 的 sysroot 里
    # **找不到 `stdio.h`**（实测：`cstdio:42: fatal error: stdio.h: No such file or directory`）。
    #
    # 另一条路是 configure 加 `--with-native-system-header-dir=/include`，但：
    #   ① 它必须是**绝对路径**（传相对路径时顶层 configure 接受、子 configure 硬报错，
    #      实测 `argument include must be an absolute directory`）；
    #   ② 在 MSYS2 下 `/include` 会被**参数改写**成 `include`（同样报上面那个错），
    #      得再套 `MSYS2_ARG_CONV_EXCL` 才能过。
    # 而本处这条路是 **sysroot 侧的自洽选择**：对**任何**编译器都成立——包括将来系统内的
    # 原生 GCC（那时不会有 configure 旗标可加）。两份由**同一次 install、同一个源目录**写出，
    # 不存在漂移（不是"两份实现"，是同一份的两处落点）。
    shutil.copytree(inc_src, os.path.join(prefix, "usr", "include"), dirs_exist_ok=True)
    # **boruixone 的 C 头**（原生 API SDK，独立仓）：有就铺进两处 include。
    # 它不是 libc 的头，但 C 程序经 `-I <sysroot>/include` 找 `<boruixone.h>`，故与 libc 头同处。
    sdk_inc = os.path.join(config.PROJECT_ROOT, "boruixone", "include", "boruixone.h")
    if os.path.isfile(sdk_inc):
        shutil.copy(sdk_inc, os.path.join(inc_dir, "boruixone.h"))
        shutil.copy(sdk_inc, os.path.join(prefix, "usr", "include", "boruixone.h"))
    shutil.copy(os.path.join(config.PROJECT_ROOT, "csrc", "linker.ld"),
                os.path.join(lib_dir, "linker.ld"))
    # **PIE 的链接脚本也必须有**（2026-12-24 补）：驱动在「链接了 .so」时用
    # `-T linker-pie.ld`，此前它同样**只靠手工拷进过 sysroot** ⇒ 新装的 sysroot
    # 一链 PIE 就报 `cannot find linker script .../linker-pie.ld`。
    shutil.copy(os.path.join(config.PROJECT_ROOT, "csrc", "linker-pie.ld"),
                os.path.join(lib_dir, "linker-pie.ld"))

    # libm.a：**本系统没有单独的 libm**——数学函数就在 libc.a 里（libc/src/math_core*.rs
    # 经 math_exports.rs 导出）。但 g++ 的链接规格会给 C++ 程序加 `-lm`，缺它就直接失败：
    #     ld.lld: error: unable to find library -lm
    # 故放一个**空归档**（8 字节 `!<arch>\n`）：所有数学符号都由随后必然出现的 `-lc` 满足
    # （见 gcc/config/boruix.h 的 LIB_SPEC）。这不是伪造一个库——它就是「libm 是 libc 的一部分」
    # 这一事实的空壳（musl 等系统同样把 libm 并入 libc）。
    with open(os.path.join(lib_dir, "libm.a"), "wb") as f:
        f.write(b"!<arch>\n")

    # 目标规格以**规范三元组名**落在 sysroot 根：这样 RUST_TARGET_PATH=<prefix> 即可按名使用
    # （3P2-4 端点 B 的本地 Tier-3 形态），不再依赖 --target <path.json>。
    # ---- std 用的 C ABI 兼容层（rust-std-boruix/compat）----
    #
    # 与 lib/libc.a **分开放**：std 的 musl 目标会自动加 `-lc`，若 compat 也叫 libc.a 且
    # 在 sysroot/lib，会与 C 程序用的真 libc（含 Rust 运行时）混用 -> 重复定义。
    # 故放 libstd-compat/，由 cargo-boruix 先 `-L` 它。
    compat_script = os.path.join(config.PROJECT_ROOT, "rust-std-boruix", "scripts", "build_compat.py")
    compat_dir = os.path.join(prefix, "libstd-compat")
    if os.path.isfile(compat_script):
        clang_bin, _lld_bin = _toolchain()
        ar_bin = os.path.join(os.path.dirname(clang_bin or ""), "llvm-ar")
        info("编译 std 兼容层 (libstd-compat)")
        rc = _run([sys.executable, compat_script,
                   "--out", compat_dir,
                   "--clang", clang_bin or "clang",
                   "--ar", ar_bin], cwd=config.PROJECT_ROOT)
        if rc != 0:
            return rc
    else:
        info("跳过 std 兼容层：未找到 rust-std-boruix（std 构建将不可用）")

    shutil.copy(os.path.join(config.PROJECT_ROOT, "sdk", "x86_64-unknown-boruix.json"),
                os.path.join(prefix, "x86_64-unknown-boruix.json"))

    # **std 用的兼容目标**：os=linux + env=musl + family=unix，让上游 std 零 fork 可用。
    # 与 native 目标 x86_64-unknown-boruix.json 并存（后者给 C/no_std 用），互不影响。
    compat_json = os.path.join(config.PROJECT_ROOT, "rust-std-boruix", "target",
                               "x86_64-unknown-boruix-std.json")
    if os.path.isfile(compat_json):
        shutil.copy(compat_json, os.path.join(prefix, "x86_64-unknown-boruix-std.json"))
    else:
        info("跳过 std 兼容目标：未找到 rust-std-boruix/target/x86_64-unknown-boruix-std.json")

    with open(os.path.join(prefix, "cargo-config.toml"), "w", encoding="utf-8") as f:
        f.write(CARGO_CONFIG_TEMPLATE.format(
            prefix=prefix.replace(os.sep, "/"),
            ld=os.path.join(lib_dir, "linker.ld").replace(os.sep, "/"),
        ))

    clang, lld = _toolchain()
    driver = DRIVER_TEMPLATE.replace("__CLANG__", clang or "").replace("__LLD__", lld or "")
    drv = os.path.join(bin_dir, "boruix-clang")
    with open(drv, "w", encoding="utf-8", newline="\n") as f:
        f.write(driver)
    if os.name == "nt":
        with open(drv + ".cmd", "w", encoding="utf-8", newline="\r\n") as f:
            f.write("@echo off\r\npython \"%~dp0boruix-clang\" %*\r\n")

    # ---- cargo-boruix 一并装进 <prefix>/bin ----
    #
    # 第三方不该为了拿到这个包装器而先装一套 Rust 工具链去 `cargo install`。
    # 它只依赖 sdk 源码（第三方本来就有），产物直接随 sysroot 下发最省事。
    cb_src = os.path.join(config.PROJECT_ROOT, "sdk", "boruix_std", "cargo-boruix")
    if os.path.isdir(cb_src):
        info("编译 cargo-boruix")
        rc = _run(["cargo", "build", "--release", "--manifest-path",
                   os.path.join(cb_src, "Cargo.toml")], cwd=cb_src)
        if rc != 0:
            return rc
        cb_out = os.path.join(config.PROJECT_ROOT, "sdk", "boruix_std", "target", "release")
        for exe in ("cargo-boruix", "cargo-boruix.exe"):
            src = os.path.join(cb_out, exe)
            if os.path.isfile(src):
                shutil.copy(src, os.path.join(bin_dir, exe))
                break
    else:
        info("跳过 cargo-boruix：未找到 sdk/boruix_std/cargo-boruix")

    info("sysroot 就绪: " + prefix)
    for root, _dirs, files in os.walk(prefix):
        for name in sorted(files):
            rel = os.path.relpath(os.path.join(root, name), prefix)
            print("  " + rel.replace(os.sep, "/"))
    return 0