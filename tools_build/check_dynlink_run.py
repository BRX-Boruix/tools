#!/usr/bin/env python3
"""check_dynlink_run.py —— 动态链接端到端门禁（D1/D2 判据）。

用法:
    python tools/tools_build/check_dynlink_run.py <串口日志路径>

设计要点：**只校验既有日志，不自己启动 QEMU**。

为什么不在脚本里跑机：一条 `main.py br` 要数分钟，门禁必须能快速反复执行。
运行留给调用方（或 CI 的上一步），本脚本只负责**判定**——判定标准写在这里，
单一来源，不散落到人工 checklist 里。

判据（来自 docs/TODO/dynamic-linking.md 的 D1/D2）：

  A. 出现 `dynamic image -> delegating to` 或 `[rtld]` banner   ⇒ 解释器被找到并启动
  B. 出现 `已应用 <N> 个重定位`（N > 0）                          ⇒ 重定位真的执行了
  C. 出现 `APP: hello from libgreet`                              ⇒ 跨模块调用返回正确值
  D. 出现 `APP: add(20,22)=42`                                    ⇒ 带参函数也正确（不是常量折叠）
  E. 退出码为 0                                                   ⇒ 程序正常结束而非崩溃

任一条不满足即非零退出，并把**缺了哪条**打出来（不做笼统的 "FAIL"）。
"""
import re
import sys


def _load(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8", "utf-16-le", "gbk"):
        try:
            return raw.decode(enc, errors="replace")
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def main(argv):
    want_d1 = "--d1" in argv
    argv = [a for a in argv if not a.startswith("--")]
    if len(argv) != 1:
        sys.stderr.write(__doc__)
        return 2
    text = _load(argv[0])

    checks = []

    # A：解释器被找到（两条路径任一）
    checks.append(("A 解释器启动", ("dynamic image -> delegating to" in text)
                   or ("[rtld] BORUIX 用户态动态链接器" in text)))

    # B：重定位数 > 0
    reloc = [int(m) for m in re.findall(r"已应用 (\d+) 个重定位", text)]
    checks.append(("B 重定位执行", any(n > 0 for n in reloc)))

    # C / D：跨模块调用结果
    checks.append(("C greet() 返回正确", "APP: hello from libgreet" in text))
    checks.append(("D add(20,22)=42", "APP: add(20,22)=42" in text))

    # E：退出码 0（取**最后一条** run exited，避免更早的中途行干扰）
    codes = re.findall(r"run exited with code (-?\d+)", text)
    checks.append(("E 退出码 0", bool(codes) and codes[-1] == "0"))

    if want_d1:
        deleg = re.findall(r"dynamic image -> delegating to (\S+)", text)
        checks.append(("F 解释器来自 ISO (/programs)", any("/programs/" in d for d in deleg)))
        if deleg:
            print("  info  解释器路径: " + ", ".join(sorted(set(deleg))))

    failed = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(("  PASS  " if ok else "  FAIL  ") + name)
    if reloc:
        print("  info  重定位计数: " + ", ".join(str(n) for n in reloc))
    if codes:
        print("  info  最后退出码: " + codes[-1])

    if failed:
        print("DYN-LINK GATE: FAIL（缺 " + ", ".join(failed) + "）")
        return 1
    print("DYN-LINK GATE: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
