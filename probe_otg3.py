#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
probe_otg3.py — 用 UI 自动化挖出 vivo OTG 开关的真实状态与置灰条件

同时用 /proc/bus/usb/devices 读 USB 设备拓扑（比 sysfs 可靠）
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


def sec(t):
    print(f"\n=== {t} ===")


def dump_ui(tag=""):
    sh("rm -f /sdcard/ui.xml")
    r = sh("uiautomator dump /sdcard/ui.xml")
    xml = sh("cat /sdcard/ui.xml")
    if not xml.startswith("<?xml"):
        print(f"  [{tag}] UI dump 失败: {r[:120]}")
        return ""
    return xml


def nodes(xml):
    out = []
    for m in re.finditer(r"<node[^>]*>", xml):
        n = m.group(0)
        d = {}
        for k in ("class", "text", "resource-id", "package", "enabled",
                  "checked", "clickable", "focusable", "selected", "bounds"):
            mm = re.search(rf'{k}="([^"]*)"', n)
            d[k] = mm.group(1) if mm else ""
        out.append(d)
    return out


def click_text(xml, want):
    """点按文本匹配的节点，返回是否成功"""
    for n in nodes(xml):
        if want in n["text"] and n["clickable"] == "true":
            b = re.findall(r"\d+", n["bounds"])
            if len(b) == 4:
                x = (int(b[0]) + int(b[2])) // 2
                y = (int(b[1]) + int(b[3])) // 2
                sh(f"input tap {x} {y}")
                return True
    return False


def main():
    sec("① /proc/bus/usb/devices — 真实 USB 拓扑")
    top = sh("cat /proc/bus/usb/devices")
    if top and "Permission" not in top:
        for blk in top.split("\n\n"):
            if blk.strip():
                vid = re.search(r"idVendor=([0-9a-fA-F]{4})", blk)
                pid = re.search(r"idProduct=([0-9a-fA-F]{4})", blk)
                nm = re.search(r"^\S+\s+(\S+)", blk)
                cls = re.findall(r"bDeviceClass=(\d+)", blk)
                print(f"  VID={vid.group(1) if vid else '?'} "
                      f"PID={pid.group(1) if pid else '?'} "
                      f"class={cls[0] if cls else '?'} "
                      f"{nm.group(1) if nm else ''}")
    else:
        print("  (无权限) ", top[:120])

    sec("② 打开 设置 → 其他网络与连接 → 找 OTG 开关")
    sh("am start -a android.settings.SETTINGS")
    time.sleep(2.5)
    xml = dump_ui("设置首页")
    # 先看能不能找到"其他网络与连接"
    labels = [n["text"] for n in nodes(xml) if n["text"]]
    print("  设置首页可见文本:", [l for l in labels if l][:25])

    if click_text(xml, "其他网络与连接"):
        time.sleep(2.5)
        xml = dump_ui("其他网络与连接")
        labels = [n["text"] for n in nodes(xml) if n["text"]]
        print("  页面文本:", [l for l in labels if l][:30])
        if click_text(xml, "OTG"):
            time.sleep(2.5)
            xml = dump_ui("OTG 页")
            print("  ✅ 进入 OTG 页")
        else:
            print("  ⚠ 未点中 OTG 入口")
    else:
        print("  ⚠ 未找到『其他网络与连接』，尝试直接找 OTG 文本")

    sec("③ OTG 页上所有 Switch 的状态")
    found = False
    for n in nodes(xml):
        if re.search(r"(Switch|CheckBox|ToggleButton)", n["class"]):
            found = True
            print(f"  enabled={n['enabled']:<5} checked={n['checked']:<5} "
                  f"id={n['resource-id'][-50:]:<50} text={n['text']}")
    if not found:
        print("  (没找到 Switch 控件 —— 当前页面可能不是 OTG 页)")
        print("  页面全部文本:", [n['text'] for n in nodes(xml) if n['text']][:30])

    sec("④ OTG 开关附近的节点（找置灰提示）")
    ns = nodes(xml)
    for i, n in enumerate(ns):
        if "OTG" in n["text"] or "otg" in n["resource-id"].lower():
            for m in ns[max(0, i - 2): i + 4]:
                print(f"    {m['class'].split('.')[-1]:<12} en={m['enabled']:<5} "
                      f"text={m['text'][:30]:<32} id={m['resource-id'][-40:]}")
            print("    ---")

    sec("⑤ 顺带确认：以太网/USB 网络共享入口是否存在")
    for kw in ("以太网", "USB 网络", "网络共享"):
        hits = [n["text"] for n in nodes(xml) if kw in n["text"]]
        print(f"  '{kw}' -> {hits if hits else '(未出现)'}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
