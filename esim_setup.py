#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
esim_setup.py — 把 esim.gg 的 eSIM profile 写入实体 eUICC 卡（小白卡）的准备/体检工具

背景
----
国内手机不能直接安装海外 eSIM（ARA-M 证书不兼容），只能把 profile 写进实体
eUICC 卡（俗称「小白卡」）。Android 侧用 EasyEUICC（OpenEUICC）写卡。

本脚本做三件事：
  1. 把 EasyEUICC APK 装到手机（Play 商店在小米上闪退，只能靠 ADB 侧载）
  2. 体检：设备是否支持 OMAPI/eUICC、有没有识别到实体卡、当前 SIM 状态
  3. 输出写卡前的检查清单（含会「偷偷扣费」的坑）

用法
----
    python esim_setup.py              # 检查设备 + 打印清单
    python esim_setup.py --install    # 先装 EasyEUICC 再体检
    python esim_setup.py --slots      # 列出所有卡槽的 eUICC / 状态
"""
import argparse
import glob
import os
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")
APK_NAMES = ("app-unpriv-release.apk", "easyeuicc*.apk")


def sh(*args, timeout=60):
    try:
        r = subprocess.run([ADB] + list(args), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return (r.stdout or "") + (r.stderr or "")
    except Exception as e:  # noqa: BLE001
        return f"[命令失败] {e}"


def devices():
    out = sh("devices")
    result = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if line and "\t" in line:
            name, state = line.split("\t", 1)
            result.append((name.strip(), state.strip()))
    return result


def find_apk():
    roots = [os.path.join(os.path.expanduser("~"), "Downloads"),
             os.path.join(os.path.expanduser("~"), "Desktop"),
             os.getcwd()]
    for root in roots:
        for pat in APK_NAMES:
            for f in glob.glob(os.path.join(root, pat)):
                return f
    return None


def install_easyeuicc():
    apk = find_apk()
    if not apk:
        print("❌ 没找到 EasyEUICC APK")
        print("   下载地址: https://gitea.angry.im/PeterCxy/OpenEUICC/releases")
        print("   放到 Downloads 目录后重试")
        return False
    print(f"📦 安装 {os.path.basename(apk)} ({os.path.getsize(apk) // 1024} KB)")
    out = sh("install", "-r", apk, timeout=300)
    print("   " + out.strip().replace("\n", "\n   "))
    if "Success" in out:
        print("✅ EasyEUICC 安装成功")
        sh("shell", "monkey -p com.petercxy.openeuicc -c "
                    "android.intent.category.LAUNCHER 1")
        print("   已启动（若自动退出属正常，MIUI 后台限制）")
        return True
    return False


def check_omapi():
    print("\n=== OMAPI / eUICC 兼容性 ===")
    ok = False
    feats = sh("shell", "pm list features")
    for feat in ("android.hardware.telephony.euicc",
                 "android.software.device_id",
                 "android.hardware.se.omapi"):
        hit = feat in feats
        print(f"  {'✅' if hit else '❌'} {feat}")
        ok = ok or hit

    svc = sh("shell", "service list")
    has_euicc = "euicc" in svc.lower()
    print(f"  {'✅' if has_euicc else '⚠️ '} android.service.euicc.EuiccService "
          f"{'(存在)' if has_euicc else '(未发现 — 写卡可能失败)'}")

    props = sh("shell", "getprop")
    for p in ("ro.build.version.release", "ro.build.version.sdk",
              "ro.product.model"):
        for line in props.splitlines():
            if line.strip().startswith(f"[{p}]"):
                print(f"  {p} = {line.split(']:', 1)[1].strip()}")
                break
    return ok


def check_slots():
    print("\n=== 卡槽 / SIM 状态 ===")
    reg = sh("shell", "dumpsys telephony.registry")
    print("  --- SIM 状态 ---")
    for line in reg.splitlines():
        if "mSimState" in line or "mServiceState" in line or "mDataConnectionState" in line:
            s = line.strip()
            if len(s) < 160:
                print("   ", s)
    print("  --- 运营商 / 网络 ---")
    for p in ("gsm.sim.state", "gsm.operator.alpha", "gsm.operator.numeric",
              "gsm.version.baseband", "gsm.network.type"):
        out = sh("shell", f"getprop {p}").strip()
        if out:
            print(f"   {p} = {out}")
    print("  --- eUICC 卡槽 (需 root/euicc 命令, 多数为空) ---")
    print("   ", sh("shell", "dumpsys euicc 2>&1 | head -20").strip() or "(无输出)")


def checklist():
    print("\n=== 写卡前必看清单 ===")
    items = [
        "① 手机必须是 Android 且支持 OMAPI（小米/红米一般支持）",
        "② 小白卡插 SIM 槽 1（槽 2 常与 microSD 二选一，且部分机型槽 2 不支持写卡）",
        "③ 【省钱关键】关闭「查找设备 / Find device」——小米会因新卡自动发短信，"
        "esim.gg 按普通短信计费（约 0.24 欧/条）",
        "④ 关闭「移动数据漫游」和后台数据（避免漫游流量费），下载用 Wi-Fi",
        "⑤ 从 esim.gg 后台取激活串：我的线路 → 该号码 → Install eSIM → "
        "复制 SM-DP+ 地址 + 激活码，拼成 LPA:1$<地址>$<激活码>",
        "⑥ 若 esim.gg 给的是带确认码(confirmation code)的二维码，把确认码留好",
        "⑦ 写卡失败报「MatchingID refused」= profile 已被别处消耗，"
        "需找 esim.gg support 释放（可能要付费换新二维码）",
        "⑧ 新号首次驻网后，短信功能可能需约 24 小时才开通",
    ]
    for it in items:
        print("  " + it)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--install", action="store_true", help="先安装 EasyEUICC")
    ap.add_argument("--slots", action="store_true", help="打印卡槽状态")
    args = ap.parse_args()

    devs = devices()
    if not devs:
        print("❌ 没有检测到 ADB 设备")
        print("   1) 手机开机（不是 fastboot），USB 调试已开")
        print("   2) 数据线插好，手机上点「允许 USB 调试」")
        print("   3) 小米注意: fastboot 模式下 adb 看不到，需 fastboot reboot")
        return 1

    print(f"📱 检测到设备: {devs}")
    if args.install:
        install_easyeuicc()
        time.sleep(2)

    check_omapi()
    if args.slots:
        check_slots()
    else:
        check_slots()
    checklist()
    return 0


if __name__ == "__main__":
    sys.exit(main())
