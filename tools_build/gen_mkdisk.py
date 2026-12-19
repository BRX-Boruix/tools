#!/usr/bin/env python3
"""从 `tools_build/disk.py` 抽出**独立**的数据盘构建工具，产出 `sdk/tools/mkdisk.py`。

## 为什么是「抽取」而不是「手抄一份」

EXT2 写入逻辑（块分配、间接表、目录块、MBR）是**同一份语义**。第三方工具另写一份，
就等于给同一件事造第二个漂移源——本项目已为此吃过多次亏（`abi-exports.txt` 漂 31 个
符号、`libc-posix-surface.md` 的 MISSING 数字三处互不相同）。

故本脚本按**符号名**（不是行号）从真源抽取，产出物是**生成的**；
`tools/checks/dist/mkdisk_in_sync.py` 门禁重跑本脚本并比对，漂了就红。

## 抽取后做的替换（只有两处，都是「去掉仓库依赖」）

1. `generated.DATA_VOLUME_LABEL` → 字面量 `"BORUIX_DATA"`（独立工具不 import 仓库模块）；
2. `scan_diskfiles(src=DISKFILES_DIR)` → `scan_diskfiles(src)`（无仓库默认目录）。

用法：
    python tools/tools_build/gen_mkdisk.py            # 写 sdk/tools/mkdisk.py
    python tools/tools_build/gen_mkdisk.py --check    # 只比对，不一致非 0 退出
"""
import argparse
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SRC = os.path.join(HERE, "disk.py")
OUT = os.path.join(ROOT, "sdk", "tools", "mkdisk.py")

# 抽取根：从它出发**自动求依赖闭包**（手写清单漏一个常量就 NameError，见本项目教训）。
ROOTS = ["create_ext2_disk_image"]

# 不属于 disk.py 的顶层名：来自 import 或仓库模块（PROLOGUE 已提供或被替换掉）。
EXTERNAL = {"os", "struct", "sys", "uuid", "argparse", "config", "generated", "info", "err",
            "String", "BytesIO", "error", "subprocess", "shutil", "DEFAULT_LABEL"}

PROLOGUE = []
PROLOGUE.append('#!/usr/bin/env python3')
PROLOGUE.append('"""BORUIX 数据盘构建工具（独立版，**不依赖任何仓库文件**）。')
PROLOGUE.append('')
PROLOGUE.append('> **本文件是自动生成的，请勿手改。**')
PROLOGUE.append('> 源：`tools/tools_build/disk.py`；生成器：`tools/tools_build/gen_mkdisk.py`；')
PROLOGUE.append('> 门禁：`tools/checks/dist/mkdisk_in_sync.py`（重跑生成器并比对）。')
PROLOGUE.append('')
PROLOGUE.append('## 它解决什么')
PROLOGUE.append('')
PROLOGUE.append('给 BORUIX 写第三方程序的人，编出 ELF 之后需要**把程序放进数据盘**。')
PROLOGUE.append('在此之前这只能靠在系统源码树里改 `tools/diskfiles/` 再重建镜像 ——')
PROLOGUE.append('即「必须先拿到整个仓库」，这正是 3P 要消除的不便。')
PROLOGUE.append('')
PROLOGUE.append('## 用法')
PROLOGUE.append('')
PROLOGUE.append('    python mkdisk.py --src ./myapp --out data.img')
PROLOGUE.append('')
PROLOGUE.append('`--src` 的内容成为数据盘根（保持目录结构）。系统把它挂载在 `/volumes/<卷标>`；')
PROLOGUE.append('程序通常放在 `--src/3p/` 下，即 `/volumes/BORUIX_DATA/3p/`。')
PROLOGUE.append('')
PROLOGUE.append('## 产出物')
PROLOGUE.append('')
PROLOGUE.append('MBR（分区 1）+ EXT2，与系统自带数据盘**同一实现**（由生成器保证），')
PROLOGUE.append('故内核的 ext2 解析器可直接读写。')
PROLOGUE.append('"""')
PROLOGUE.append('import argparse')
PROLOGUE.append('import os')
PROLOGUE.append('import struct')
PROLOGUE.append('import sys')
PROLOGUE.append('import uuid')
PROLOGUE.append('')
PROLOGUE.append('')
PROLOGUE.append('def info(msg):')
PROLOGUE.append('    sys.stdout.write("[mkdisk] " + msg + "\\n")')
PROLOGUE.append('')
PROLOGUE.append('')
PROLOGUE.append('def err(msg):')
PROLOGUE.append('    sys.stderr.write("[mkdisk] ERROR: " + msg + "\\n")')
PROLOGUE.append('')
PROLOGUE.append('')

EPILOGUE = []
EPILOGUE.append('')
EPILOGUE.append('')
EPILOGUE.append('def main(argv):')
EPILOGUE.append('    ap = argparse.ArgumentParser(description="把目录内容打成 BORUIX 数据盘（MBR + EXT2）")')
EPILOGUE.append('    ap.add_argument("--src", required=True, help="内容目录（其内容成为盘根）")')
EPILOGUE.append('    ap.add_argument("--out", required=True, help="输出镜像路径")')
EPILOGUE.append('    ap.add_argument("--size-mb", type=int, default=None, help="容量（MB）；默认按内容推算")')
EPILOGUE.append('    ap.add_argument("--label", default="BORUIX_DATA", help="卷标（默认 BORUIX_DATA）")')
EPILOGUE.append('    ah = ap.parse_args(argv)')
EPILOGUE.append('')
EPILOGUE.append('    if not os.path.isdir(ah.src):')
EPILOGUE.append('        err("--src 不是目录: " + ah.src)')
EPILOGUE.append('        return 2')
EPILOGUE.append('    ok = create_ext2_disk_image(ah.out, size_mb=ah.size_mb, label=ah.label, src=ah.src)')
EPILOGUE.append('    return 0 if ok else 1')
EPILOGUE.append('')
EPILOGUE.append('')
EPILOGUE.append('if __name__ == "__main__":')
EPILOGUE.append('    sys.exit(main(sys.argv[1:]))')
EPILOGUE.append('')


def extract_body():
    src_text = open(SRC, encoding="utf-8").read()
    tree = ast.parse(src_text)
    lines = src_text.splitlines(keepends=True)

    # 顶层 名 -> (node, 源码文本)
    defs = {}
    for node in tree.body:
        name = None
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            name = node.name
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    name = t.id
                    break
        if name:
            defs[name] = node

    def loads(node):
        """该节点里**被读取**的顶层名（排除属性名、形参、局部赋值目标）。"""
        out = set()
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                out.add(n.id)
        return out

    need = set(ROOTS)
    todo = list(ROOTS)
    while todo:
        name = todo.pop()
        if name not in defs:
            continue
        for dep in loads(defs[name]):
            if dep in defs and dep not in need:
                need.add(dep)
                todo.append(dep)

    missing_roots = [r for r in ROOTS if r not in defs]
    if missing_roots:
        raise SystemExit("[gen-mkdisk] 源里缺少入口: " + ", ".join(missing_roots))

    # 按**源码行号**排序：模块顶层代码必须「先定义后使用」，按行号即天然满足。
    selected = sorted(need, key=lambda n: defs[n].lineno)

    # 逐个节点取源码并做「去仓库依赖」的替换；随后**丢弃仍依赖仓库模块的节点**
    # （如 `DISKFILES_DIR = os.path.join(config.TOOLS_DIR, ...)`——它的使用点已被
    #  上一行替换掉，故本体不再需要）。若入口自身仍依赖仓库，则如实报错。
    chunks = []
    kept = []
    for name in selected:
        node = defs[name]
        text = "".join(lines[node.lineno - 1:node.end_lineno]).rstrip()
        text = text.replace("generated.DATA_VOLUME_LABEL", chr(34) + "BORUIX_DATA" + chr(34))
        text = text.replace("def scan_diskfiles(src=DISKFILES_DIR):", "def scan_diskfiles(src):")
        if "config." in text or "generated." in text:
            if name in ROOTS:
                raise SystemExit("[gen-mkdisk] 入口仍依赖仓库模块: " + name)
            continue  # 仓库路径常量：使用点已替换，本体不需要
        chunks.append(text)
        kept.append(name)

    body = "\n\n\n".join(chunks)
    return body, kept

def build():
    parts = []
    parts.extend(PROLOGUE)
    parts.append("")
    parts.append("")
    parts.append("# ===== 以下符号由 gen_mkdisk.py 从 tools_build/disk.py 抽取 =====")
    parts.append("")
    body, names = extract_body()
    parts.append("# 抽取符号: " + ", ".join(names))
    parts.append(body)
    parts.append("")
    parts.extend(EPILOGUE)
    return "\n".join(parts)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ah = ap.parse_args(argv)
    text = build()
    if ah.check:
        if not os.path.isfile(OUT):
            print("[gen-mkdisk] 产出物不存在: " + OUT)
            return 1
        with open(OUT, encoding="utf-8") as f:
            cur = f.read()
        if cur != text:
            print("[gen-mkdisk] 产出物已过期，请运行: python tools/tools_build/gen_mkdisk.py")
            return 1
        print("[gen-mkdisk] OK：sdk/tools/mkdisk.py 与 disk.py 一致")
        return 0
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print("[gen-mkdisk] 已生成: " + OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
