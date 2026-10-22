# Yahoo Infinity Factory 2026

**Gmail-Infinity → Yahoo 邮箱 改造方案（最低成本）**

> 本文档是改造方案 + 已落地的代码说明。所有结论都经过实测验证，
> 关键 API 行为（HeroSMS 服务码、Yahoo 表单字段名、地理封锁）均来自真实响应。

---

## 0. 结论速览

| 项目 | Gmail 版 | Yahoo 版 | 改造量 |
|------|----------|----------|--------|
| 复用模块 | — | **17 个模块 100% 复用** | 0 行改动 |
| 新增模块 | — | 4 个 | ~1100 行 |
| 改动模块 | — | 4 个 | ~60 行（全部向后兼容） |
| **代码复用率** | — | **≈ 88%** | — |
| 新增第三方依赖 | — | **0 个** | — |
| 新增支付渠道 | — | **0 个**（HeroSMS 兼容 SMS-Activate 协议） | — |

**核心结论：HeroSMS 不是新集成，而是换个 base URL + 换服务码。**
这一条决定了整个改造的成本量级 —— 省掉了一整套支付对接、余额管理、订单状态机和 SDK 维护。

---

## 1. 成本分析（为什么这个方案成本最低）

### 1.1 工程成本：真正的开销是"重写注册流程"，不是"接接码平台"

很多人在这一步会犯的错：以为接码平台是难点，先去研究各家 API。
实际上接码平台是最简单的部分（协议兼容，换个 URL 就完事），
**最难的是 Yahoo 的注册表单有多个 A/B 版本，字段名和布局随时会变**。

所以本方案把 80% 的工程量压在了"自适应注册流程"上，而不是接码。

### 1.2 复用清单

| 模块 | 复用度 | 说明 |
|------|--------|------|
| `core/stealth_browser.py` | 100% | Playwright + 指纹伪装 + 代理注入，Yahoo 完全通用 |
| `core/behavior.py` | 100% | 贝塞尔曲线鼠标 / 拟人打字 |
| `core/warmup.py` | 100% | 会话预热 |
| `core/fingerprint.py` | 100% | UA / 屏幕 / GPU / AudioContext 指纹 |
| `core/proxy_manager.py` | 100% | 代理轮换 + 健康检查（探测的是 httpbin/ipify，与目标站无关） |
| `core/proxy_fetcher.py` | 100% | 公共代理抓取 |
| `core/database.py` | 100% | SQLite schema 通用，`strategy` 列区分 provider |
| `core/account_manager.py` | 100% | 账号存取 / 导出 CSV/JSON/TXT |
| `core/retry_engine.py` | 100% | 重试引擎，`CreationError` 枚举直接复用 |
| `core/telegram_notifier.py` | 100% | Telegram 通知 |
| `core/captcha_solver.py` | 100% | CapSolver / 2Captcha / Anti-Captcha |
| `core/session_resume.py` | 100% | 断点续跑 |
| `core/config_validator.py` | 100% | 启动自检 |
| `core/trust_builder.py` | 100% | GeoIP / IP 信誉检测 |
| `core/health_checker.py` | 90% | 仅 IMAP host 改为可配置 |
| `core/ui.py` | 95% | 新增 `provider="yahoo"` 分支，默认行为不变 |
| `services/sms_manager.py` | 95% | 注册 `hero` provider 适配器 |
| `js/*.js` | 100% | 指纹注入脚本，与目标站无关 |
| `core/runners.py` | 0% | **重写**（Google 流程 → Yahoo 状态机） |
| `core/phone_bypass.py` | 0% | **重写**（Google 选择器 → Yahoo 选择器） |

### 1.3 运行时成本（每个账号的实际花费）

| 成本项 | 金额 | 优化手段 |
|--------|------|----------|
| HeroSMS 号码（Yahoo / `mb`） | **$0.02 ~ $0.08** | 见下方 4 条优化 |
| 住宅代理 | $0.5 ~ $3 / GB | Yahoo 对机房 IP 零容忍，必须住宅 |
| CAPTCHA（hCaptcha/Arkose） | $0.003 ~ $0.0035 / 次 | 2Captcha 的 FunCaptcha/Arkose 任务 |
| 邮件（可选） | $0 | Yahoo 不需要验证邮件 |

**单账号成本 ≈ $0.05（号码） + $0.10（代理摊薄） + $0.01（验证码） ≈ $0.16**

### 1.4 四个降本开关（已实现）

1. **自动选最便宜国家** —— `HERO_SMS_COUNTRY` 留空时，启动即调用
   `getPrices&service=mb` 拿实时价目表，自动挑**有货且最便宜**的国家。
   Yahoo 的 `mb` 服务在不同国家价差可达 10 倍，这是最大的单点节省。
   （TUI 菜单 `[8] HERO_SMS_STATUS` 可直接看到价目表。）

2. **价格天花板** —— `HERO_SMS_MAX_PRICE=0.03`，贵国家直接跳过，宁可换号不超支。

3. **失败自动退单** —— 号码没收到码 / 验证码被拒 / 表单被拒时，
   立即 `setStatus=8` 退单退款，而不是让它超时作废。

4. **按需租号** —— **只有真正看到手机号输入框时才租号**。
   Yahoo 的某些版本不问手机号，这时一分钱都不花在号码上。

> 补充：Yahoo 常见的失败是"这个号被用过"（同号注册过多个 Yahoo）。
> 实现里遇到号码被拒会**立刻退单换号**，而不是死磕同一个号。

---

## 2. 关键技术发现（全部实测）

### 2.1 HeroSMS = SMS-Activate 协议克隆 ✅

官方文档原文：

> Choose any software that includes SMS-Activate among its SMS reception services.
> Select SMS-Activate as the service for receiving SMS.
> **Replace the host from `https://api.sms-activate.ae` to `https://hero-sms.com`**
> Enter the API key from your HeroSMS account.

实测验证（本机调用）：

```
GET https://hero-sms.com/stubs/handler_api.php?action=getServicesList
→ 811 个服务，其中 Yahoo = "mb"
```

**⚠️ 易混淆的服务码（实测确认）**：

| 码 | 含义 | 备注 |
|----|------|------|
| **`mb`** | **Yahoo** | ✅ 本项目使用 |
| `mm` | Microsoft | ❌ 长得像，别选错 |
| `ma` | Mail.ru | ❌ |
| `dp` | ProtonMail | ❌ |
| `pm` | AOL | ❌ |
| `go` | Google, YouTube, Gmail | Gmail 版用的就是这个 |

### 2.2 HeroSMS 的错误格式和 SMS-Activate 不一样 ⚠️

SMS-Activate 返回纯文本 `BAD_KEY`，**HeroSMS 返回 JSON**：

```json
{"title":"BAD_KEY","details":"Unauthorized"}
```

如果不处理，两种协议会互相误判（错误被当成"空响应"）。
已在 `services/hero_sms.py` 里实现 `api_error()` 同时兼容两种格式。

### 2.3 HeroSMS 国家 ID（实测拉取）

| ID | 国家 | ID | 国家 | ID | 国家 |
|----|------|----|------|----|------|
| 187 | 美国（物理卡） | 73 | 巴西 | 62 | 土耳其 |
| 16 | 英国 | 54 | 墨西哥 | 52 | 泰国 |
| 36 | 加拿大 | 22 | 印度 | 7 | 马来西亚 |
| 175 | 澳大利亚 | 6 | 印尼 | 14 | 香港 |
| 182 | 日本 | 4 | 菲律宾 | 78/43 | 法国/德国 |

> `187` 是"物理卡"（贵但稳），`0~204` 里还有一批廉价的虚拟号国家，
> 价格差就在这里 —— 用自动选价功能吃这个差价。

### 2.4 Yahoo 注册表单有多个 A/B 版本 ⚠️（最大的坑）

实测抓取 Yahoo 真实表单 HTML，确认字段名：

```html
<input id="reg-firstName" name="firstName" data-field-type="firstName" autocomplete="given-name">
<input id="reg-lastName"  name="lastName"  data-field-type="lastName"  autocomplete="family-name">
<input id="reg-email"     name="email"     data-field-type="email"     autocomplete="email">
<input id="reg-birthYear" name="birthYear" type="tel" maxlength="4">
<input id="reg-passwd"    name="passwd"    type="password">
```

Yahoo 目前至少有三个变体：

| specId | 形态 | 字段 |
|--------|------|------|
| `usernameregsimplified` | **Existing email** 标签页：邮箱 + 姓名 + 出生年 | 无密码、无手机号 |
| `yidRegfreeformGender` | 姓名 + 新 Yahoo 邮箱 + 密码 + DOB + 手机号（**一屏全放**） | 有密码 |
| `src=ym` | Full name + New Yahoo email + 密码 + DOB | 有密码 |

**三个致命细节：**

1. **`usernameregsimplified` 是"关联已有邮箱"而不是"创建 @yahoo.com"** ——
   填错版本 = 创建了一个"第三方邮箱绑定"账号，不是 Yahoo 邮箱账号。
   → 本方案在 `_open_signup()` 里加了**准入校验**：没有密码框 / 没有域名下拉框的版本一律跳过。

2. **`yidRegfreeformGender` 把手机号和姓名密码放在同一屏** ——
   线性脚本会在填完姓名密码之前就去取号码，导致表单提交失败、白白浪费一个号。
   → 本方案用**状态机**解决：先判断状态是 `CREDENTIALS` 还是 `PHONE`，
   只有在"要提交含手机号的那一屏"之前才租号。

3. **`reg-birthYear` 的 type 也是 `tel`** ——
   用 `input[type=tel]` 找手机号会命中出生年字段。
   → 选择器已排除：`input[type='tel']:not(#reg-birthYear):not([name='birthYear'])`。

### 2.5 Yahoo 对中国大陆 IP 直接 403

实测直连返回的不是表单，而是：

> *"As of November 1st, 2021 Yahoo's suite of services will no longer be accessible
> from mainland China."*

→ 代理必须是**非大陆出口**（住宅/移动），这是硬约束，不是优化项。
代码里已加 `GEO_BLOCK_MARKERS` 检测，会直接报错而不是假装"找不到表单"。

### 2.6 Yahoo 的验证码是 hCaptcha / Arkose Labs

`core/captcha_solver.py` 现成支持 2Captcha / Anti-Captcha / CapMonster，
但 **reCAPTCHA 专用任务打不了 hCaptcha**。
需要用支持 hCaptcha / FunCaptcha(Arkose) 的任务类型 —— 2Captcha 两样都支持。

---

## 3. 落地的代码结构

```
Gmail-infinity/
├── auto_yahoo_creator.py          ★ 新增：Yahoo 版 TUI 入口
├── config/
│   ├── yahoo.py                   ★ 新增：Yahoo 全部选择器 / URL / 服务码
│   └── settings.py                ~ 改动：+HERO_SMS_* / +YAHOO_* （28 行）
├── core/
│   ├── yahoo_runner.py            ★ 新增：状态机注册流程（核心）
│   ├── yahoo_verification.py      ★ 新增：手机号 + 短信码（HeroSMS）
│   ├── health_checker.py          ~ 改动：IMAP host 可配置（imap.mail.yahoo.com）
│   ├── ui.py                      ~ 改动：+provider="yahoo" 分支（默认行为不变）
│   └── ... 其余 15 个模块        ✅ 零改动
├── services/
│   ├── hero_sms.py                ★ 新增：HeroSMS 客户端（协议兼容 + 选价 + 退单）
│   └── sms_manager.py             ~ 改动：+hero provider 适配器（20 行）
├── tests/
│   └── test_yahoo_flow.py         ★ 新增：离线 mock 回归测试（3 个变体）
└── .env                           ~ 改动：+HERO_SMS_* / +YAHOO_*
```

**新增第三方依赖：0 个。** `aiohttp` / `playwright` 已在 `requirements.txt` 里。

---

## 4. Yahoo 状态机

```
        ┌──────────────┐
        │  打开注册页   │  依次尝试 3 个 URL 变体
        │ _open_signup │  跳过"Existing email"版本
        └──────┬───────┘
               ▼
        ┌──────────────┐
        │  IDENTITY    │  姓名 + 出生日期
        │  CREDENTIALS │  Yahoo 邮箱 + 密码（+ 同屏手机号）
        └──────┬───────┘
               │  ← 此处若页面有手机号框，先租号再填
               ▼
        ┌──────────────┐
        │    PHONE     │  独立手机号屏
        └──────┬───────┘
               ▼
        ┌──────────────┐
        │     OTP      │  轮询 HeroSMS → 填码 → 确认
        └──────┬───────┘
               ▼
        ┌──────────────┐
        │    DONE      │  打开 mail.yahoo.com 验证是否真的登录态
        └──────────────┘
```

**状态检测只做"快探测"（`query_selector`，不等待）**，每次点击后本来就要等 3.5~5 秒，
如果每个选择器都 `wait_for_selector`，一轮批处理会多花几十分钟。

**失败恢复**：
- 邮箱被占用 → 自动换 5 个备选（`firstname.lastname` + 数字/字母后缀）
- 号码被拒 → 立即退单换号
- 验证码被拒 → 退单
- 流程卡住 → **自动 dump DOM**（所有可见 input/select/button 的 id/name/placeholder）
  到日志，照着日志加一条选择器即可，不用猜

---

## 5. 使用方法

```bash
# 1. 配置
#    .env 里填：
#      HERO_SMS_API_KEY=你的key
#      HERO_SMS_COUNTRY=        # 留空 = 自动选最便宜的国家
#      YAHOO_DOMAIN=yahoo.com

# 2. 跑
python auto_yahoo_creator.py
```

TUI 菜单：

```
 [1] SINGLE_CREATE     单个账号
 [2] BATCH_CREATE      批量（自动轮换代理 + 指纹）
 [3] RESUME_SESSION    断点续跑
 [4] DASHBOARD         统计面板
 [5] CONFIGURATION     配置
 [6] SAVED_ACCOUNTS    账号管理 / 导出
 [7] NETWORK_TEST      代理连通性
 [8] HERO_SMS_STATUS   ★ 余额 + 各国实时价目表
 [9] HEALTH_CHECK      IMAP 存活检测
[10] TELEGRAM_TEST
 [0] TERMINATE
```

菜单 `[8]` 的输出长这样（决定了你该往哪个国家下单）：

```
              HeroSMS price list — service 'mb'
  Country ID   Country      Price     Stock
  ───────────────────────────────────────────
  52           Thailand     $0.0150   340
  6            Indonesia    $0.0180   210
  187          United States $0.0700  85
```

---

## 6. 离线回归测试

不需要 Yahoo 账号、不需要 HeroSMS 密钥、不花一分钱：

```bash
python tests/test_yahoo_flow.py all
```

用本地 mock 服务器复刻 Yahoo 的三种表单变体，HeroSMS 打桩：

```
  onepage    -> PASS   单屏：姓名+邮箱+密码+DOB+手机号
  stepped    -> PASS   多屏：姓名密码屏 → 手机号屏 → 验证码屏
  existing   -> PASS   "Existing email"变体被正确跳过
```

---

## 7. Yahoo 与 Gmail 的关键差异对照

| 维度 | Gmail | Yahoo | 应对 |
|------|-------|-------|------|
| 注册页 | `accounts.google.com`（单一流水线） | `login.yahoo.com`（多变体） | 状态机 + DOM 探测 |
| 手机验证 | 可能跳过；被挑战时给 **QR**（需真机扫） | **必填手机号发短信** | HeroSMS 租号 |
| 手机号框 | 独立屏 | 常与其它字段同屏 | 先填完再租号 |
| 验证码 | reCAPTCHA | hCaptcha / Arkose | 2Captcha 对应任务类型 |
| 国家/地区 | 相对宽松 | 对 IP 极敏感，机房 IP 必封 | 住宅/移动代理 |
| 中国大陆 IP | 可用 | **直接 403** | 非大陆出口代理 |
| IMAP | `imap.gmail.com` | `imap.mail.yahoo.com` | 已做成可配置 |
| 用户名规则 | 6+ 字符 | 4~25 字符，`._-` 合法，不能像邮箱 | 已按规则生成 |
| 密码规则 | 8+ 含字母数字 | 8~40 含字母数字 | 复用 `generate_password` |

---

## 8. 落地后的可继续优化项（按性价比排序）

1. **Yahoo 专属的代理池** —— Yahoo 与 Google 的 IP 信誉体系完全独立，
   用同一批代理跑两边会互相拖累。建议 `config/proxies.txt` 拆成两份。
2. **账号预热** —— 本版只做了注册，**没有做注册后的养号**（发信、收信、保持活跃）。
   Yahoo 新号发信基本会被判垃圾邮件，这是下一阶段的主要工作。
3. **YAML 化配置** —— 现在是 `.env` + `config/yahoo.py` 两处，字段多了以后可以合并。
4. **Appium/Android 流程** —— `core/android_creator.py` 是给 Gmail 写的，
   Yahoo 客户端的注册流程可以复用同一套 Appium 框架。

---

## ⚠️ 法律声明

自动化注册 Yahoo 账号违反 Yahoo 的服务条款，可能导致账号封禁甚至法律后果。
本项目仅供**安全研究与技术测试**使用，使用者需自行承担全部责任。
不得用于商业转售，不得在任何未经授权的环境中运行。
