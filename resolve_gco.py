#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
resolve_gco.py — 解析 g.co/verify 短链的真实跳转目标

g.co/verify/XXXX → 302 → accounts.google.com/shorturl?ns=1&sc=XXXX
短url 页是 HTML 中转页，里面藏着真正的 devicephoneverification/begin URL
（含 plt 令牌）。本脚本把它挖出来，用于 ADB 直触 GMS。
"""
import re
import sys
import urllib.request
import urllib.parse

sys.stdout.reconfigure(encoding="utf-8")
PROXY = "http://127.0.0.1:7897"


def fetch(url, timeout=30):
    op = urllib.request.build_opener(urllib.request.ProxyHandler(
        {"http": PROXY, "https": PROXY}))
    r = op.open(urllib.request.Request(
        url, headers={"User-Agent":
                      "Mozilla/5.0 (Linux; Android 14) Chrome/120 Mobile"}),
        timeout=timeout)
    return r.geturl(), r.read().decode("utf-8", "replace")


def resolve_gco(short_url):
    """跟随 302 链 + 从 HTML 中挖跳转目标，返回 (final_url, begin_url)"""
    cur = short_url
    for hop in range(6):
        final, body = fetch(cur)
        # 页面里找 devicephoneverification/begin 或 gds 链接
        for pat in (r'https://accounts\.google\.com/[^\s"\'<>]*'
                    r'devicephoneverification/begin[^\s"\'<>]*',
                    r'https://accounts\.google\.com/[^\s"\'<>]*begin'
                    r'[^\s"\'<>]*',
                    r'https://gds\.google\.com[^\s"\'<>]*',
                    r'location\.href\s*=\s*"([^"]+)"',
                    r'location\.replace\("([^"]+)"',
                    r'url=([^">\s]+)[">]'):
            hits = re.findall(pat, body, re.I)
            for h in hits:
                if "shorturl" in h or "gstatic" in h or "google.com/images":
                    continue
                h = h.replace("\\u003d", "=").replace("\\u0026", "&")
                h = h.replace("\\/", "/")
                if h.startswith("http"):
                    return final, h
        # meta refresh
        m = re.search(r'url=([^">\s]+)', body, re.I)
        if m and m.group(1).startswith("http"):
            cur = m.group(1)
            continue
        break
    return final, None


def main():
    short = sys.argv[1] if len(sys.argv) > 1 else None
    if not short:
        # 从保存的 intent URL 里抠 g.co 短链
        try:
            raw = open("data/gms_intent_url.txt", encoding="utf-8").read()
            m = re.search(r"intent://([^#]+)#", raw)
            if m:
                short = "https://" + m.group(1)
        except Exception:
            pass
    if not short:
        print("用法: python resolve_gco.py https://g.co/verify/XXXX")
        return 1
    print("短链:", short)
    final, begin = resolve_gco(short)
    print("最终页面:", final[:140])
    if begin:
        print("\n✅ 挖到设备流 begin URL:")
        print("  ", begin[:250])
        intent = ("intent://" + begin.split("://", 1)[1]
                  + "#Intent;scheme=https;package=com.google.android.gms"
                    ";action=android.intent.action.VIEW;end")
        print("\nADB 命令:")
        print("  am start -a android.intent.action.VIEW"
              " -c android.intent.category.BROWSABLE"
              f" -d '{begin}' -p com.google.android.gms")
        with open("data/gms_begin_resolved.txt", "w", encoding="utf-8") as f:
            f.write(begin)
        print("\n(已保存 data/gms_begin_resolved.txt)")
    else:
        print("\n❌ 未能从页面里挖出 begin URL（可能需要浏览器 cookie）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
