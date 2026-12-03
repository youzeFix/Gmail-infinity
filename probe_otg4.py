#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
probe_otg4.py — 进入 vivo『更多连接』页，读取 OTG 开关真实状态

vivo OriginOS 4 的入口是 设置 → 更多连接 → OTG
"""
import re
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")


def sh(cmd, timeout=60):
    try:
        r = subprocess.run([ADB, "shell", cmd], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:  # noqa: BLE001
        return f"[ERR {e}]"


def dump_ui():
    sh("rm -f /sdcard/ui.xml")
    sh("uiautomator dump /sdcard/ui.xml")
    return sh("cat /sdcard/ui.xml")


def nodes(xml):
    out = []
    for m in re.finditer(r"<node[^>]*>", xml):
        n = m.group(0)
        d = {}
        for k in ("class", "text", "resource-id", "package", "enabled",
                  "checked", "clickable", "bounds"):
            mm = re.search(rf'{k}="([^"]*)"', n)
            d[k] = mm.group(1) if mm else ""
        out.append(d)
    return out


def click_text(xml, want):
    for n in nodes(xml):
        if want in n["text"]:
            b = re.findall(r"\d+", n["bounds"])
            if len(b) == 4:
                x = (int(b[0]) + int(b[2])) // 2
                y = (int(b[1]) + int(b[3])) // 2
                sh(f"input tap {x} {y}")
                return True
    return False


def main():
    print("=== 打开 设置 → 更多连接 ===")
    sh("am start -a android.settings.SETTINGS")
    time.sleep(2.5)
    xml = dump_ui()
    if not click_text(xml, "更多连接"):
        print("  ⚠ 点不到『更多连接』")
        return 1
    time.sleep(3)
    xml = dump_ui()
    ns = nodes(xml)
    print("  页面文本:", [n["text"] for n in ns if n["text"]][:35])

    print("\n=== 该页所有 Switch ===")
    for n in ns:
        if re.search(r"(Switch|CheckBox|ToggleButton)", n["class"]):
            print(f"  enabled={n['enabled']:<5} checked={n['checked']:<5} "
                  f"text={n['text']:<12} id={n['resource-id'][-45:]}")

    print("\n=== 找 OTG 行（连同其 enabled/提示）===")
    for i, n in enumerate(ns):
        if "OTG" in n["text"] or "otg" in n["resource-id"].lower():
            print(f"  >>> 命中: text='{n['text']}' enabled={n['enabled']} "
                  f"class={n['class']}")
            for m in ns[max(0, i - 3): i + 5]:
                print(f"      {m['class'].split('.')[-1]:<14} en={m['enabled']:<5} "
                      f"click={m['clickable']:<5} text={m['text'][:28]:<30} "
                      f"id={m['resource-id'][-38:]}")
            print("      ---")

    print("\n=== 以太网 / USB 共享 相关入口 ===")
    for kw in ("以太网", "USB", "共享", "网络"):
        hits = [(n["text"], n["enabled"]) for n in ns if kw in n["text"]]
        if hits:
            print(f"  '{kw}': {hits}")

    print("\n=== 点进 OTG 子页 (若存在) ===")
    if click_text(xml, "OTG"):
        time.sleep(2.5)
        xml2 = dump_ui()
        ns2 = nodes(xml2)
        print("  OTG 页文本:", [n["text"] for n in ns2 if n["text"]][:25])
        for n in ns2:
            if re.search(r"(Switch|CheckBox|ToggleButton)", n["class"]):
                print(f"  enabled={n['enabled']:<5} checked={n['checked']:<5} "
                      f"text={n['text']:<10} id={n['resource-id'][-45:]}")
    else:
        print("  (本页无 OTG 入口)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
