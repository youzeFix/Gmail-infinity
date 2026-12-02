#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
proxy_chain.py — 本地链式代理中继（节省住宅代理流量的同时绕过境内入口限制）

链路: 浏览器 → 127.0.0.1:8888 (本中继) → Clash(7897, SOCKS5) → us.ipwo.net:7878 → 目标
  * ipwo 网关看到的是 Clash 节点的境外 IP（满足其"境外环境"要求）
  * 目标网站看到的是 ipwo 的美国住宅 IP
  * 每条连接统计上下行字节数（监控住宅流量消耗）

用法: python proxy_chain.py
然后: semi_auto_test.py --proxy 127.0.0.1:8888 ...
"""
import asyncio
import base64
import json
import struct
import sys
import time
import urllib.parse

CLASH_ADDR = ("127.0.0.1", 7897)          # 备用（未使用）
UPSTREAM_ADDR = ("us.ipwo.net", 7878)     # ipwo 网关（SOCKS5 直连可用）
LISTEN_ADDR = ("127.0.0.1", 8888)

# ipwo 代理认证（sid 决定粘性会话/出口 IP，命令行 --sid 可换）
PROXY_USER_PREFIX = "regfac01_custom_zone_US_sid_"
PROXY_USER_SUFFIX = "_time_10"
PROXY_PASS = "regreg123"
DEFAULT_SID = "91848927"
CANDIDATE_NODES = ["日本03", "日本01", "日本02", "美国01", "美国02", "德国01"]

def _load_sid_pool(path="config/proxies.txt"):
    """从代理清单解析 sid 池（host:port:user:pass 的 user 含 sid_XXXX_time_N）"""
    import os
    pool = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or ":" not in line:
                    continue
                parts = line.split(":")
                if len(parts) < 4:
                    continue
                user = parts[2]
                import re
                m = re.search(r"sid_(\d+)_", user)
                if m:
                    pool.append(m.group(1))
    if not pool:
        pool = [DEFAULT_SID]
    return pool

SID_POOL = _load_sid_pool()
SID_IDX = {"i": 0}
good_sid = [None]
good_node = [None]
CLASH_GROUP = "宝妈云"
CLASH_CTRL = "http://127.0.0.1:9097"
CLASH_SECRET = "mysecret"
DEFAULT_SID = "91848927"
CANDIDATE_NODES = ["日本03", "日本01", "日本02", "美国01", "美国02", "德国01"]

def _load_sid_pool(path="config/proxies.txt"):
    """从代理清单解析 sid 池（host:port:user:pass 的 user 含 sid_XXXX_time_N）"""
    import os
    pool = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or ":" not in line:
                    continue
                parts = line.split(":")
                if len(parts) < 4:
                    continue
                user = parts[2]
                import re
                m = re.search(r"sid_(\d+)_", user)
                if m:
                    pool.append(m.group(1))
    if not pool:
        pool = [DEFAULT_SID]
    return pool

SID_POOL = _load_sid_pool()
SID_IDX = {"i": 0}
good_sid = [None]
good_node = [None]
CLASH_GROUP = "宝妈云"
CLASH_CTRL = "http://127.0.0.1:9097"
CLASH_SECRET = "mysecret"

total_up = 0
total_down = 0
conn_count = 0


def log(msg):
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


_switch_lock = asyncio.Lock()
_switch_state = {"node": None, "ts": 0.0}


async def _switch_node(node):
    """切换 Clash 主分组节点（动态发现分组名与节点名，适配订阅切换）"""
    import urllib.request
    async with _switch_lock:
        now = time.time()
        if _switch_state["node"] == node and now - _switch_state["ts"] < 30:
            return
        # 动态发现: 找成员最多的非 GLOBAL Selector 分组
        req = urllib.request.Request(f"{CLASH_CTRL}/proxies")
        req.add_header("Authorization", f"Bearer {CLASH_SECRET}")
        data = json.loads(urllib.request.urlopen(req, timeout=10).read().decode())
        proxies = data["proxies"]
        gname, group = max(
            ((n, p) for n, p in proxies.items()
             if p["type"] == "Selector" and n != "GLOBAL"),
            key=lambda kv: len(kv[1].get("all", [])),
            default=(None, None))
        if not gname:
            raise RuntimeError("Clash 未找到可用 Selector 分组")
        # 节点名解析: 别名映射（日本01 → 当前订阅的日本节点）或直接用原名
        target = node if node in group.get("all", []) else None
        if target is None:
            # 别名匹配: 取关键词（日本/美国/香港/德国/新加坡…）
            import re
            key = re.split(r"[0-9]", node)[0]
            for cand in group.get("all", []):
                if key and key in cand:
                    target = cand
                    break
        if target is None:
            # 兜底: 第一个非 DIRECT/REJECT 成员
            target = next((x for x in group.get("all", [])
                           if x not in ("DIRECT", "REJECT")), None)
        if target is None:
            raise RuntimeError("Clash 分组内没有可用节点")
        req2 = urllib.request.Request(
            f"{CLASH_CTRL}/proxies/{urllib.parse.quote(gname)}", method="PUT")
        req2.add_header("Authorization", f"Bearer {CLASH_SECRET}")
        req2.add_header("Content-Type", "application/json")
        urllib.request.urlopen(
            req2, data=json.dumps({"name": target}).encode(), timeout=10)
        _switch_state["node"] = target
        _switch_state["ts"] = now
        log(f"Clash 节点已切换: {target} (分组 {gname})")


async def socks5_connect(reader, writer, host, port, user=None, password=None):
    """SOCKS5 连接（user/password 可选：ipwo 带认证；API 提取代理走白名单免认证）"""
    # 握手
    if user and password:
        writer.write(b"\x05\x02\x00\x02")
    else:
        writer.write(b"\x05\x01\x00")
    await writer.drain()
    resp = await reader.readexactly(2)
    if resp[1] == 2:
        # RFC 1929 用户名密码认证
        writer.write(b"\x01" + bytes([len(user)]) + user.encode()
                     + bytes([len(password)]) + password.encode())
        await writer.drain()
        resp = await reader.readexactly(2)
        if resp[1] != 0:
            raise RuntimeError("SOCKS5 认证失败")
    elif resp[1] != 0:
        raise RuntimeError(f"SOCKS5 方法协商失败: {resp.hex()}")

    # CONNECT（域名方式）
    addr = host.encode()
    writer.write(b"\x05\x01\x00\x03" + bytes([len(addr)]) + addr
                 + struct.pack(">H", port))
    await writer.drain()
    resp = await reader.readexactly(4)
    if resp[1] != 0:
        raise RuntimeError(f"Clash SOCKS5 CONNECT 失败: {resp.hex()}")
    # 跳过 BND.ADDR
    atyp = resp[3]
    if atyp == 1:
        await reader.readexactly(4 + 2)
    elif atyp == 3:
        n = (await reader.readexactly(1))[0]
        await reader.readexactly(n + 2)
    elif atyp == 4:
        await reader.readexactly(16 + 2)


async def pump(r, w, direction):
    global total_up, total_down
    try:
        while True:
            data = await r.read(65536)
            if not data:
                break
            if direction == "up":
                total_up += len(data)
            else:
                total_down += len(data)
            w.write(data)
            await w.drain()
    except Exception:
        pass
    finally:
        try:
            w.close()
        except Exception:
            pass


IPWO_API_URL = ("https://www.ipwo.net/api/proxy/get_proxy_ip?num=20"
                "&regions=US&protocol=http&return_type=txt&lb=1&sb=")
API_POOL = {"list": [], "ts": 0.0}
API_POOL_IDX = {"i": 0}


async def _load_api_pool(force=False):
    """拉取/缓存 ipwo API 提取的 ip:port 列表"""
    import time as _t
    import urllib.request as _u
    now = _t.time()
    if not force and API_POOL["list"] and now - API_POOL["ts"] < 300:
        return API_POOL["list"]
    req = _u.Request(IPWO_API_URL)
    req.add_header("User-Agent", "curl/8.0.1")
    body = _u.urlopen(req, timeout=20).read().decode("utf-8", "replace")
    plist = []
    for line in body.splitlines():
        line = line.strip()
        if line and ":" in line and line[0].isdigit():
            h, _, p = line.partition(":")
            try:
                plist.append((h, int(p)))
            except ValueError:
                continue
    API_POOL["list"] = plist
    API_POOL["ts"] = now
    log(f"API 代理池已刷新: {len(plist)} 条")
    return plist


async def handle(reader, writer):
    global conn_count
    conn_count += 1
    cid = conn_count
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except Exception:
        writer.close()
        return
    line = head.split(b"\r\n")[0].decode("latin1")
    parts = line.split()
    if len(parts) < 2 or parts[0] != "CONNECT":
        writer.write(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
        await writer.drain()
        writer.close()
        return
    target = parts[1]
    host, _, port = target.partition(":")
    port = int(port or 443)

    up_reader = up_writer = None
    established = False
    last_err = None
    try:
        pool = await _load_api_pool()
        if not pool:
            raise RuntimeError("API 代理池为空")
        for attempt in range(min(8, len(pool) * 2)):
            pidx = API_POOL_IDX["i"] % len(pool)
            phost, pport = pool[pidx]
            API_POOL_IDX["i"] += 1
            cur_sid = SID_POOL[SID_IDX["i"]]
            try:
                await _switch_node(CANDIDATE_NODES[0])
                if up_writer:
                    try:
                        up_writer.close()
                    except Exception:
                        pass
                up_reader, up_writer = await asyncio.open_connection(*CLASH_ADDR)
                await socks5_connect(up_reader, up_writer, phost, pport)
                auth_token = base64.b64encode(
                    f"{PROXY_USER_PREFIX}{cur_sid}{PROXY_USER_SUFFIX}:{PROXY_PASS}".encode()).decode()
                req = (f"CONNECT {host}:{port} HTTP/1.1\r\n"
                       f"Host: {host}:{port}\r\n"
                       f"Proxy-Authorization: Basic {auth_token}\r\n"
                       f"User-Agent: curl/8.0.1\r\n"
                       f"Proxy-Connection: close\r\n\r\n").encode()
                up_writer.write(req)
                await up_writer.drain()
                status_line = b""
                while b"\r\n" not in status_line:
                    chunk = await up_reader.read(1)
                    if not chunk:
                        raise RuntimeError("代理无响应(连接断开)")
                    status_line += chunk
                # 读完剩余响应头（到 \r\n\r\n），否则会被当成目标数据
                while not status_line.endswith(b"\r\n\r\n"):
                    chunk = await up_reader.read(1)
                    if not chunk:
                        raise RuntimeError("代理无响应(连接断开)")
                    status_line += chunk
                code = int(status_line.split()[1])
                if code != 200:
                    raise RuntimeError(f"CONNECT {code}: "
                                       f"{status_line.decode('latin1').strip()}")
                established = True
                break
            except Exception as e:
                last_err = e
                log(f"[{cid}] 代理 {phost}:{pport} 失败: {e}")
                await asyncio.sleep(1)
        if not established:
            log(f"[{cid}] 代理池全部失败，强制刷新 API 池重试")
            await _load_api_pool(force=True)
            pool = await _load_api_pool()
            for attempt in range(min(6, len(pool))):
                pidx = API_POOL_IDX["i"] % len(pool)
                phost, pport = pool[pidx]
                API_POOL_IDX["i"] += 1
                cur_sid = SID_POOL[SID_IDX["i"]]
                try:
                    await _switch_node(CANDIDATE_NODES[0])
                    up_reader, up_writer = await asyncio.open_connection(
                        *CLASH_ADDR)
                    await socks5_connect(up_reader, up_writer, phost, pport)
                    auth_token = base64.b64encode(
                        f"{PROXY_USER_PREFIX}{cur_sid}{PROXY_USER_SUFFIX}:{PROXY_PASS}".encode()).decode()
                    req = (f"CONNECT {host}:{port} HTTP/1.1\r\n"
                           f"Host: {host}:{port}\r\n"
                           f"Proxy-Authorization: Basic {auth_token}\r\n"
                           f"User-Agent: curl/8.0.1\r\n"
                           f"Proxy-Connection: close\r\n\r\n").encode()
                    up_writer.write(req)
                    await up_writer.drain()
                    status_line = b""
                    while b"\r\n" not in status_line:
                        chunk = await up_reader.read(1)
                        if not chunk:
                            raise RuntimeError("代理无响应")
                        status_line += chunk
                    code = int(status_line.split()[1])
                    if code != 200:
                        raise RuntimeError(f"CONNECT {code}")
                    established = True
                    break
                except Exception as e:
                    last_err = e
                    log(f"[{cid}] 刷新后代理 {phost}:{pport} 失败: {e}")
                    await asyncio.sleep(1)
        if not established:
            log(f"[{cid}] 全部代理失败: {last_err}")
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            await writer.drain()
            writer.close()
            return

        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await writer.drain()
        log(f"[{cid}] 链路建立: {host}:{port} (经 {phost}:{pport})")

        await asyncio.gather(
            pump(reader, up_writer, "up"),
            pump(up_reader, writer, "down"),
        )
        log(f"[{cid}] 结束 {host} "
            f"(累计 ↑{total_up // 1024}KB ↓{total_down // 1024}KB)")
    except Exception as e:
        log(f"[{cid}] 链路错误 ({host}): {e}")
        try:
            writer.close()
        except Exception:
            pass


async def main(sid):
    global SID
    SID = sid
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    server = await asyncio.start_server(handle, *LISTEN_ADDR)
    log(f"链式代理中继已启动: {LISTEN_ADDR[0]}:{LISTEN_ADDR[1]} "
        f"(sid 池 {len(SID_POOL)} 条, 当前 {SID_POOL[0]})")
    log.info = log
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    import argparse
    _p = argparse.ArgumentParser()
    _p.add_argument("--sid", default=DEFAULT_SID,
                    help="ipwo 粘性会话 id（决定出口 IP）")
    _args = _p.parse_args()
    asyncio.run(main(_args.sid))
