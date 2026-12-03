#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
check_certified.py — 用 Google 官方公布的"已认证设备列表"核查设备型号/固件指纹

列表来源: https://storage.googleapis.com/play_public_v2/com.android.vending/current.json
用法:
    python check_certified.py begonia     # 小米 Note 8 Pro
    python check_certified.py JEF         # 华为 Nova 5
    python check_certified.py --fingerprint "xxx/yyy/..."   # 精确查某个指纹
"""
import json
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
URL = "https://storage.googleapis.com/play_public_v2/com.android.vending/current.json"
CACHE = "data/play_certified_devices.json"


def load():
    import os
    if os.path.exists(CACHE) and os.path.getsize(CACHE) > 1000000:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    proxy = urllib.request.ProxyHandler(
        {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"})
    opener = urllib.request.build_opener(proxy)
    print("下载 Google 已认证设备列表 (约 30MB)…", flush=True)
    raw = opener.open(URL, timeout=180).read()
    os.makedirs("data", exist_ok=True)
    with open(CACHE, "wb") as f:
        f.write(raw)
    return json.loads(raw.decode("utf-8", "replace"))


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    arg = sys.argv[1]
    data = load()
    print(f"列表条目: {len(data)}")

    if arg == "--fingerprint":
        fp = sys.argv[2]
        hit = [d for d in data if fp.lower() in d.get("fingerprint", "").lower()]
        print("✅ 已认证" if hit else "❌ 未在认证列表中")
        for h in hit[:3]:
            print("   ", h.get("fingerprint"), "|", h.get("model"))
        return 0 if hit else 1

    # 按型号/设备名匹配
    kw = arg.lower()
    hits = [d for d in data
            if kw in d.get("model", "").lower()
            or kw in d.get("fingerprint", "").lower()
            or kw in d.get("device", "").lower()]
    print(f"\n匹配 '{arg}' 的认证条目: {len(hits)}")
    seen = set()
    for h in hits:
        key = (h.get("model"), h.get("fingerprint", "")[:60])
        if key in seen:
            continue
        seen.add(key)
        print(f"  {h.get('model'):<28} | {h.get('fingerprint','')[:95]}")
        if len(seen) >= 25:
            break
    if not hits:
        print("  → 该型号没有已认证固件指纹（刷国际版也无法通过认证）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
