---
title: "飞书测试"
summary: "飞书→视频号自动发布测试。从飞书多维表格读取视频+封面，全自动完成上传、定时、描述、合集、双封面替换、发表、回写"
agent_created: true
triggers:
  - 飞书测试
  - feishu test
  - 飞书发布
  - 飞书表格
  - test cover
---

# 飞书测试

> 飞书资料 → 微信视频号 全自动发布测试。与 `feishu-publish` 共享同一套脚本和配置。

## 作用
从飞书多维表格读取「未发布」的视频记录，自动完成**上传视频 → 设定时 → 填描述 → 选合集 → 换封面 → 发表 → 验证 → 回写**的一站式发布。

核心链路：`飞书读取 → 下载视频+封面 → Chrome 浏览器自动化 → 发表 → 回写已发布`

---

## 触发方式
用户说「飞书测试」或「飞书发布」即激活，直接运行 `publish.py` 脚本。
- **不需要用户额外确认**，直接执行
- 如需扫码登录，脚本自动通过飞书发通知给用户
- 跑完后自动关闭浏览器退出，不留驻留进程

---

## 2026-06-01 更新：运行规范（已验证 ✅）

### 关键行为规范

| 规则 | 说明 |
|------|------|
| **直接运行** | 用户说「飞书测试/飞书发布」后，直接执行 `publish.py`，不再询问确认 |
| **扫码通知** | 脚本检测到登录页时自动发飞书消息通知用户（无需手动调 `feishu_notify.py`） |
| **自动退出** | 跑完后 `ctx.close()` 关闭浏览器，脚本退出，不留 `while True` 驻留进程 |

### Chrome 登录态管理

**清除登录态（强制触发扫码）：**
删除 `~/.playwright-system-chrome/weixin-video/Default/` 下以下文件/目录：
```
Cookies, Cookies-journal          ← Cookie 数据
Current Session, Last Session     ← 当前会话
Sessions, Session Storage         ← 窗口/存储会话
Login Data, Login Data-journal    ← 保存的登录凭据
Cache, Code Cache                 ← 缓存
Service Worker                    ← Service Worker 状态
Network                           ← 网络会话
```

**PowerShell 命令：**
```powershell
$path = "$env:USERPROFILE\.playwright-system-chrome\weixin-video\Default"
Remove-Item -Force "$path\Current Session", "$path\Last Session", "$path\Cookies", "$path\Cookies-journal", "$path\Login Data", "$path\Login Data-journal" -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force "$path\Cache", "$path\Code Cache", "$path\Service Worker", "$path\Session Storage", "$path\Sessions", "$path\Network" -ErrorAction SilentlyContinue
```

### 完整运行输出示例（2026-06-01 实测）

```
[1] 读取飞书待发布队列... → 1 条
[2] 下载附件... → 视频 + 封面
[3] 启动 Chrome... → 需要扫码登录 → 已发飞书通知 → 已登录
[4] 上传视频... → 成功
[5] 设定时... → 2026-06-05 16:30 ✓
[6] 填描述... → 完整版 #完成 #测试
[7] 选合集... → 管理 ✓
[8] 换封面... → 3:4 主页封面 OK ✓
[9] 发表... → ✓ 验证成功 → 回写已发布 ✓
[10] 补分享卡片封面 → 4:3 预裁剪 → 管理页补传 → 重新发表 ✓
✅ 完成 → 关闭浏览器，退出脚本
```

---

## 前置知识：飞书 API 核心规则（踩坑总结）

| 规则 | 说明 |
|------|------|
| **DateTime 字段必须含 HH:mm** | 创建字段时 `date_formatter` 要写 `yyyy/MM/dd HH:mm`，否则飞书只显示日期不显示时间 |
| **`fields` key 用字段名** | 创建记录时，`fields` 字典的 key 必须用字段名字符串（如 `播放量`），**不是** field_id |
| **字段创建后不能立即写** | 新创建的字段需等待约 1 秒或重新拉取字段列表后再写入 |
| **Number formatter 上限 4 位小数** | 格式如 `0.0000`，不支持 5 位（`0.00000` 会报错） |
| **DateTime 用 Unix 时间戳（毫秒）** | 飞书 DateTime 字段接受毫秒级时间戳（13位），秒级会导致显示为 1970年 |
| **app 需要双向授权** | ①开放平台配好权限 ②发布版本 ③把 app 加到多维表格协作者 |

---

## 完整工作流

### 第一步：确认用户身份与数据源
- 用户可能刚爬完数据（数据在内存/已存 Excel）
- 或已有历史 Excel 文件
- 确认数据格式：必须有 16 个核心指标字段

### 第二步：检查飞书应用权限
**如果之前没做过，引导用户完成：**
1. 打开 https://open.feishu.cn/app → 找到应用
2. 左侧「权限管理」→ 添加：`bitable:record:write`、`bitable:field:write`
3. 右上角「发布版本」→ 填写说明 → 发布
4. 打开目标多维表格 → 右上角「···」→「更多」→「添加文档成员」→ 搜索应用名 → 设为编辑者

**验证方法：**
- 先获取 `tenant_access_token`
- 尝试 `GET /open-apis/bitable/v1/apps/{APP_TOKEN}/tables` —— 能返回即是读权限 OK
- 尝试创建一条测试记录/字段 —— 返回 403 说明写权限不足，引导用户再检查

### 第三步：确定目标和字段映射

**当前有两个可用 base：**

| 用途 | APP_TOKEN | 表名 | TABLE_ID | 主字段 |
|------|-----------|------|----------|--------|
| 日常数据 | `TuqxbluQvagGlRsDp4AcMgLgnEc` | 视频号数据 | `tblRfz5rRqoiLlMH` | 序号 |
| 旧表（含分析字段） | `PhJ4brejoaTpZcsSxLwcAKhVnuh` | 视频号A号 | `tbl6RCe9P5L4tjJN` | 文本 |

**Excel→飞书 16 字段映射（全匹配「视频号数据」表）：**
序号(主字段/int) │ 发布时间(DateTime/时间戳) │ 视频标题(Text) │ 播放量(int)
点赞(int) │ 评论(int) │ 转发(int) │ 收藏(int) │ 阅后关注(int)
完播率(float/0.0000) │ 前2秒跳出率(float/0.0000) │ 3秒完播率(%)(float/0.00)
平均播放时长(秒)(float/0.00) │ 视频总时长(秒)(int) │ 总播放时长(秒)(int) │ 昨日播放(int)

### 第四步：执行写入（核心逻辑）

```python
import requests, pandas as pd, time
from datetime import datetime

# ===== 配置 =====
APP_ID = 'cli_a9623c0d127adcc0'
APP_SECRET = 'hsxhBrClnRT2wPXYCe72pctLxqWR5P43'
# 按目标 base 切换
APP_TOKEN = 'TuqxbluQvagGlRsDp4AcMgLgnEc'   # 日常表
TABLE_ID = 'tblRfz5rRqoiLlMH'               # 日常表

EXCEL_PATH = 'C:/Users/17879/WorkBuddy/2026-05-10-task-5/视频号数据.xlsx'

# 1. 获取 token
resp = requests.post('https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
    json={'app_id': APP_ID, 'app_secret': APP_SECRET})
token = resp.json()['tenant_access_token']
headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}

# 2. 读取数据（支持 Excel 或直接传入 DataFrame）
df = pd.read_excel(EXCEL_PATH)

# 3. 获取已有字段
resp = requests.get(f'https://open.feishu.cn/open-apis/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/fields', headers=headers)
existing = {f['field_name']: f['field_id'] for f in resp.json()['data']['items']}

# 4. 定义需要确保存在的字段
field_defs = [
    {'field_name': '序号', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '发布时间', 'type': 5, 'property': {'date_formatter': 'yyyy/MM/dd HH:mm'}},
    {'field_name': '视频标题', 'type': 1},
    {'field_name': '播放量', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '点赞', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '评论', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '转发', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '收藏', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '阅后关注', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '完播率', 'type': 2, 'property': {'formatter': '0.0000'}},   # 最多4位！
    {'field_name': '前2秒跳出率', 'type': 2, 'property': {'formatter': '0.0000'}},
    {'field_name': '3秒完播率(%)', 'type': 2, 'property': {'formatter': '0.00'}},
    {'field_name': '平均播放时长(秒)', 'type': 2, 'property': {'formatter': '0.00'}},
    {'field_name': '视频总时长(秒)', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '总播放时长(秒)', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '昨日播放', 'type': 2, 'property': {'formatter': '0'}},
]

# 5. 创建缺失字段
for cfg in field_defs:
    if cfg['field_name'] in existing:
        continue
    resp = requests.post(
        f'https://open.feishu.cn/open-apis/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/fields',
        headers=headers, json=cfg)
    time.sleep(0.3)
    if resp.json()['code'] != 0:
        print(f'⚠️  字段创建失败: {cfg["field_name"]} - {resp.json()["msg"]}')

# 6. 重新获取字段列表（确保新字段就绪）
time.sleep(1)
resp = requests.get(f'https://open.feishu.cn/open-apis/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/fields', headers=headers)
all_field_names = {f['field_name'] for f in resp.json()['data']['items']}

# 7. 写入记录
for _, row in df.iterrows():
    record = {}
    record['序号'] = int(row['序号'])
    pt = row['发布时间']
    dt = datetime.strptime(str(pt), '%Y/%m/%d %H:%M') if isinstance(pt, str) else pt
    record['发布时间'] = int(dt.timestamp() * 1000)  # 毫秒！
    record['视频标题'] = str(row['视频标题'])
    for nf in ['播放量','点赞','评论','转发','收藏','阅后关注','完播率',
               '前2秒跳出率','3秒完播率(%)','平均播放时长(秒)',
               '视频总时长(秒)','总播放时长(秒)','昨日播放']:
        if nf in all_field_names:
            v = row[nf]
            record[nf] = float(v) if pd.notna(v) else 0
    resp = requests.post(
        f'https://open.feishu.cn/open-apis/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records',
        headers=headers, json={'fields': record})
    if resp.json()['code'] == 0:
        print(f'✅ 序号{int(row["序号"])}: {str(row["视频标题"])[:20]}')
    else:
        print(f'❌ 序号{int(row["序号"])}: {resp.json()["msg"]}')
```

### 第五步：验证结果 + 失败通知

写入完成后执行验证，**成功则静默，失败则飞书提醒**。

```python
# ===== 验证写入结果 =====
resp = requests.get(
    f'https://open.feishu.cn/open-apis/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records?page_size=1',
    headers=headers)
write_ok = resp.json()['code'] == 0 and len(resp.json()['data']['items']) > 0

if write_ok:
    print(f'✅ 写入成功，共 {success}/{total} 条')
    # 成功：什么都不做，静默完成
else:
    # 失败：发飞书消息提醒
    fail_msg = f'⚠️ 视频号数据写入飞书多维表格失败！\n成功: {success}/{total} 条\n请检查飞书应用权限或网络连接。'
    print(f'❌ 写入失败')
    requests.post('https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
        json={'app_id': APP_ID, 'app_secret': APP_SECRET})
    bot_headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
    requests.post('https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=open_id',
        headers=bot_headers,
        json={
            'receive_id': 'ou_c81ed57b2bfceafecfdfac23e0904cd1',
            'msg_type': 'text',
            'content': json.dumps({'text': fail_msg})
        })
    print('📨 已发送飞书失败通知')
```

---

## 常见错误 & 解决方案

| 错误码 | 原因 | 解决方案 |
|--------|------|----------|
| `91403` Forbidden | app 权限不足或未添加到表格协作者 | 引导用户在开放平台加 `bitable:record:write`/`field:write` 权限，发布版本，再在表格中添加 app 为编辑者 |
| `1254001` 参数错误 | formatter 格式不对 | Number 类型最多 4 位小数，DateTime 只需 type=5+property |
| `1254045` FieldNameNotFound | `fields` key 用了 field_id 而非字段名 | 必须用「播放量」这种字段名字符串 |
| token 过期 | tenant_access_token 有效期 1 小时 | 重新获取 token 即可 |

---

## 飞书消息推送（扫码提醒 ✅ 2026-06-01 已验证）

使用同一个飞书应用通过 IM API 发送消息给用户（open_id: `ou_c81ed57b2bfceafecfdfac23e0904cd1`）。

**触发场景：**

| 场景 | 发送者 | 验证状态 |
|------|--------|----------|
| 需要扫码登录视频号后台 | `publish.py` 内置 `feishu_send_message()` | ✅ 2026-06-01 实测通过 |
| 发表按钮异常 | `publish.py` 捕获异常时触发 | ✅ |
| 封面上传失败 | `publish.py` `upload_cover()` 异常时 | ✅ |
| 发表未确认 | `publish.py` `verify_published` 返回 False | ✅ |
| 脚本崩溃 | 外层 `except` 兜底 | ✅ |

**调用脚本（供其他 Skill 使用）：**
```bash
/e/ANACONDA/python "C:\Users\17879\.workbuddy\scripts\feishu_notify.py" "任务名称"
```

**原理：** 使用同一飞书应用凭据，`POST /open-apis/im/v1/messages` 发送文本消息。
用户在飞书「消息」→「应用消息」中可收到。

---

## 脚本路径

```
主脚本: C:\Users\17879\WorkBuddy\2026-05-24-task-24\publish.py
运行: cd C:\Users\17879\WorkBuddy\2026-05-24-task-24 && PYTHONUNBUFFERED=1 E:/ANACONDA/python.exe publish.py
```

## 技能边界

- ✅ 飞书 → 视频号全链路自动化（读取→下载→上传→发布→回写）
- ✅ 自动创建缺失字段（飞书多维表格字段检查）
- ✅ 双封面支持（3:4 主页封面 + 4:3 分享卡片封面，PIL 预裁剪）
- ✅ 定时发表、描述、关键词、合集选择
- ✅ 需扫码时自动飞书通知
- ✅ 跑完自动退出，不留驻留进程
- ❌ 不支持飞书多维表格「双向同步」（只写不读）
- ❌ 不支持离线排队（token 失效需重新获取）

---

## 配置参数速查

| 参数 | 值 |
|------|-----|
| APP_ID | `cli_a9623c0d127adcc0` |
| APP_SECRET | `hsxhBrClnRT2wPXYCe72pctLxqWR5P43` |
| APP_TOKEN（日常） | `TuqxbluQvagGlRsDp4AcMgLgnEc` |
| TABLE_ID（日常） | `tblRfz5rRqoiLlMH` |
| APP_TOKEN（旧表） | `PhJ4brejoaTpZcsSxLwcAKhVnuh` |
| TABLE_ID（旧表） | `tbl6RCe9P5L4tjJN`（主字段为「文本」） |
| Excel 路径 | `C:/Users/17879/WorkBuddy/2026-05-10-task-5/视频号数据.xlsx` |
| APP_TOKEN（发布用） | `LwvCbU8PZapRtYs3Ab8ctw5anDg` |
| TABLE_ID（发布用） | `tblAHQF9CiQ8xa5l` |

---

## 封面处理 — 双封面自动上传（已验证 ✅）

> **说明**：本模块是独立的试验功能，用于测试从飞书多维表格下载封面附件 → 自动替换视频号发布页的 3:4 个人主页封面 + 4:3 分享卡片封面。不影响上方数据同步功能。

### 功能概述

从飞书多维表格读取某条记录的「封面」字段（Attachment 类型），下载到本地临时目录，再通过 Playwright 完成：

```
飞书 Attachment → Drive API 下载 → 本地临时文件
  → Step 1: 创作页替换 3:4 主页封面（set_input_files + b.click() 确认）
  → Step 2: 发表 → 视频进「排期中」
  → Step 3: 管理页「修改并重新发表」→ 替换 4:3 分享封面
    → 预裁剪封面为 4:3 比例 → 直接搜 uploader-wrap → 上传 → 重新发表
```

### 核心原则（2026-05-31 固化）

| 原则 | 说明 |
|------|------|
| `b.click()` 替代 `page.mouse.click` | portal 渲染导致坐标偏移，原生 click 直接触发 |
| 移 file input 到主 DOM | wujie-app shadow DOM 隔离会阻止 Vue change 事件 |
| 不强制关闭对话框 | `display:none` 会丢失未保存的数据 |
| 找最深层的元素点击 | 避免点到容器 div，`depth` 最大的元素最精确 |
| 分享封面预裁剪为 4:3 | 原图被微信按不同比例裁剪，预裁剪保证中心内容一致 |

### 前置条件

- 飞书多维表格中「封面」字段为 **Attachment** 类型（附件）
- 封面字段 API 结构：`{ "file_token": "xxx", "name": "cover.jpg", "size": 12345, "tmp_download_url": "https://..." }`
- 下载依赖 Drive API 的 `file_token`，不是直接走 tmp_download_url
- 发布页需先上传视频、产生视频预览区后，封面上传入口才出现
- 需安装 PIL (`pip install Pillow`) 用于封面裁剪

### 技术方案

#### 0. 分享封面预裁剪

分享卡片是 4:3 比例，原图如果是其他比例（如 720x405 16:9），微信会额外裁剪导致内容不一致。上传前中心裁剪为 4:3：

```python
from PIL import Image
img = Image.open(cover_path)
w, h = img.size
target_ratio = 4.0 / 3.0
current_ratio = w / h

if current_ratio > target_ratio:
    new_w = int(h * target_ratio); new_h = h  # 图太宽，左右裁剪
else:
    new_w = w; new_h = int(w / target_ratio)   # 图太高，上下裁剪

left, top = (w - new_w) // 2, (h - new_h) // 2
cropped = img.crop((left, top, left + new_w, top + new_h))
share_path = cover_path.replace('.png', '_share_4_3.png')
cropped.save(share_path)
```

#### 1. 从飞书读取封面附件信息

```python
resp = requests.post(f'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
    json={'app_id': APP_ID, 'app_secret': APP_SECRET})
token = resp.json()['tenant_access_token']
headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}

resp = requests.get(
    f'https://open.feishu.cn/open-apis/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records/{RECORD_ID}',
    headers=headers)
data = resp.json()['data']['record']['fields']
cover_info = data.get('封面', [])
if cover_info:
    file_token = cover_info[0]['file_token']
    file_name = cover_info[0]['name']
```

#### 2. 下载封面到本地

```python
resp = requests.get(
    f'https://open.feishu.cn/open-apis/drive/v1/medias/{file_token}/download',
    headers=headers)
if resp.status_code == 200:
    save_path = f'C:/Users/17879/.feishu-publish-cache/cover_{file_name}'
    with open(save_path, 'wb') as f:
        f.write(resp.content)
```

#### 3. 创作页上传 3:4 主页封面

```python
# 打开编辑对话框
shadow_eval(page, "d.querySelector('.edit-btn').click()")

# 移 file input 到主 DOM
shadow_eval(page, """
    let u = d.querySelector('.single-cover-uploader-wrap');
    if (!u) return 'no_uploader';
    let fi = u.querySelector('input[type="file"]');
    if (!fi) return 'no_input';
    fi.id = 'cover-fi-0';
    document.body.appendChild(fi);
    fi.style.cssText = 'position:fixed;top:200px;left:200px;z-index:999999;opacity:1;display:block';
""")

# set_input_files
page.locator('#cover-fi-0').first.set_input_files(cover_path)
time.sleep(3)

# b.click() 确认（不用 page.mouse.click）
shadow_eval(page, """
    for (let b of d.querySelectorAll('button')) {
        if (b.textContent.trim() === '确认' && b.offsetParent !== null) {
            b.click(); break;
        }
    }
""")
time.sleep(3)
```

#### 4. 管理页补传 4:3 分享封面

发表后，视频进「排期中」。导航到管理页补传：

```python
page.goto('https://channels.weixin.qq.com/platform/post/list', wait_until='domcontentloaded')
time.sleep(8)

# 点「修改并重新发表」（找最深层的元素）
shadow_eval(page, """
    let best = null, bestDepth = -1;
    for (let el of d.querySelectorAll('*')) {
        let t = (el.innerText || '').trim();
        if (t.includes('修改并重新发表') && el.offsetParent !== null) {
            let depth = 0, p = el;
            while (p) { depth++; p = p.parentElement; }
            if (depth > bestDepth) { bestDepth = depth; best = el; }
        }
    }
    if (best) best.click();
""")
time.sleep(10)

# 点第二个编辑按钮（分享卡片）
shadow_eval(page, """
    let btns = d.querySelectorAll('.edit-btn');
    let count = 0;
    for (let b of btns) {
        if (b.textContent.trim() === '编辑') {
            if (count === 1) b.click();
            count++;
        }
    }
""")
time.sleep(4)

# 直接搜 uploader-wrap（不管可见）
shadow_eval(page, f"""
    let u = d.querySelector('.single-cover-uploader-wrap');
    if (!u) {{
        for (let el of d.querySelectorAll('*')) {{
            let c = el.className || '';
            if (typeof c === 'string' && c.includes('single-cover-uploader-wrap'))
                {{ u = el; break; }}
        }}
    }}
    u.style.cssText = 'display:block !important;visibility:visible !important;opacity:1 !important';
    let fi = u.querySelector('input[type="file"]');
    fi.id = 'cover-fix-manage';
    document.body.appendChild(fi);
    fi.style.cssText = 'position:fixed;top:200px;left:200px;z-index:999999;opacity:1;display:block';
""")
page.locator('#cover-fix-manage').first.set_input_files(share_cover_path)
time.sleep(5)

# b.click() 确认
shadow_eval(page, """
    for (let b of d.querySelectorAll('button')) {
        if (b.textContent.trim() === '确认' && b.offsetParent !== null) {
            b.click(); break;
        }
    }
""")
time.sleep(3)

# 重新发表
shadow_eval(page, """
    for (let b of d.querySelectorAll('button')) {
        if (b.innerText.includes('发表')) { b.click(); break; }
    }
""")
```

### 踩坑教训

| 问题 | 原因 | 修复 |
|------|------|------|
| `confirm` 按钮点了没保存 | portal 坐标偏移，`page.mouse.click` 打在空位上 | 一律用 `b.click()` |
| 3:4 封面上传成功但发布后默认 | 对话框被 `display:none` 强制关闭，数据丢失 | 等自然关闭 |
| 分享封面与主页封面内容不同 | 同一图被微信按 4:3 和 3:4 分别裁剪 | 预裁剪为 4:3 再上传 |
| `el.className.includes()` 报错 | SVG 元素的 className 不是字符串 | `typeof c === 'string' && c.includes()` |
| 「修改并重新发表」点了没反应 | 点到外层容器 div | 找 depth 最大的最深层元素 |
| file input 设文件后 Vue 不响应 | wujie-app shadow DOM 隔离事件 | 移到 `document.body` 再操作 |
    save_dir = 'C:/Users/17879/.feishu-publish-cache'
    os.makedirs(save_dir, exist_ok=True)

    # 1. 获取 token
    resp = requests.post('https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
        json={'app_id': APP_ID, 'app_secret': APP_SECRET})
    token = resp.json()['tenant_access_token']
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}

    # 2. 读取记录封面
    resp = requests.get(
        f'https://open.feishu.cn/open-apis/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records/{record_id}',
        headers=headers)
    if resp.status_code != 200:
        print(f'⚠️ 读取飞书记录失败: {resp.status_code}')
        return False
    fields = resp.json()['data']['record']['fields']
    cover_info = fields.get('封面', [])
    if not cover_info:
        print('⚠️ 无封面附件，跳过')
        return False

    file_token = cover_info[0]['file_token']
    file_name = cover_info[0]['name']

    # 3. 下载封面
    save_path = os.path.join(save_dir, f'cover_{file_name}')
    dl_resp = requests.get(
        f'https://open.feishu.cn/open-apis/drive/v1/medias/{file_token}/download',
        headers=headers)
    if dl_resp.status_code != 200:
        print(f'⚠️ 封面下载失败: {dl_resp.status_code}')
        return False
    with open(save_path, 'wb') as f:
        f.write(dl_resp.content)
    print(f'✅ 封面已下载: {save_path}')

    # 4. 上传封面到服务器 + 直接替换封面预览
    import base64, json
    
    # 读取封面为 base64
    with open(save_path, 'rb') as f:
        b64 = base64.b64encode(f.read()).decode()
    filename = os.path.basename(save_path)
    
    # 用 DataTransfer 设置 file input（set_input_files 对该 Vue 组件无效）
    upload_url = page.evaluate(f"""
        (() => {{
            let app = document.querySelector('wujie-app');
            if (!app || !app.shadowRoot) return null;
            let d = app.shadowRoot.querySelector('html');
            if (!d) return null;
            let u = d.querySelector('.single-cover-uploader-wrap');
            if (!u) return null;
            let fi = u.querySelector('input[type="file"]');
            if (!fi) return null;
            
            // 构造 File 对象
            let bs = atob('{b64}');
            let bytes = new Uint8Array(bs.length);
            for (let i = 0; i < bs.length; i++) bytes[i] = bs.charCodeAt(i);
            let file = new File([new Blob([bytes], {{type: 'image/png'}})], '{filename}', {{type: 'image/png'}});
            let dt = new DataTransfer();
            dt.items.add(file);
            Object.defineProperty(fi, 'files', {{value: dt.files, writable: false}});
            
            // 触发上传
            u.__vue__.onInputChange({{target: fi, currentTarget: fi}});
            u.__vue__.onMediaChange(file);
            return 'uploading';
        }})()
    """)
    
    # 等待上传完成，取出 DownloadURL
    import requests as _req
    download_url = None
    for _ in range(15):
        time.sleep(2)
        download_url = page.evaluate("""
            () => {
                // 检查上传后的响应（通过 intercept 或检查组件状态）
                let app = document.querySelector('wujie-app');
                if (!app || !app.shadowRoot) return null;
                let d = app.shadowRoot.querySelector('html');
                if (!d) return null;
                let u = d.querySelector('.single-cover-uploader-wrap');
                if (!u) return null;
                let vu = u.__vue__;
                // 上传完成后裁剪对话框会显示，此时 imgSrc 已被设置
                if (vu && vu.imgSrc) return vu.imgSrc;
                return null;
            }
        """)
        if download_url:
            break
    
    if not download_url:
        print('⚠️ 封面上传未返回 URL')
        return False
    
    # 直接替换封面预览图
    page.evaluate(f"""
        let v = d.querySelector('.vertical-img-size');
        let h = d.querySelector('.horizon-img-size');
        if (v) v.src = '{download_url}';
        if (h) h.src = '{download_url}';
    """)
    print(f'✅ 封面已替换: {filename}')
    return True
```

### 测试用例

通过触发词 **「飞书测试 封面」** 激活本功能。执行步骤：

1. 从「发布用」表格（`APP_TOKEN=LwvCbU8PZapRtYs3Ab8ctw5anDg`）读取「封面」字段
2. 下载封面到本地缓存目录
3. 启动 Chrome → 如未登录，自动飞书通知用户扫码
4. 导航到视频号发布页
5. 如检测到 session 残留（`.input-editor` 存在），直接重导航刷新（不用 `about:blank` 中转）
6. 上传视频 → 等 `.input-editor` 重新出现（上传完成标志）
7. 执行封面上传（在 shadow DOM 中找 `accept="image/*"` 的 file input）
8. 发表 → 回写 → 补分享封面 → 退出

**全流程跑通（2026-06-01 第二次验证）：** 清登录态→扫码通知→全链路→退出，全部正常。

**已验证（2026-05-26）：** 封面替换全流程已跑通！

| 方式 | 状态 | 说明 |
|------|------|------|
| 视频上传 → 自动取帧封面 | ✅ | 上传后自动取第一帧 |
| 打开编辑封面对话框 | ✅ | 点击 `.edit-btn` |
| DataTransfer 上传封面 | ✅ | 绕过 `set_input_files`，直接 JS 构造 File 写入 input |
| 服务器返回 DownloadURL | ✅ | 拦截 `completepartuploaddfs` 响应 |
| **封面预览 src 替换** | **✅** | **直接设 `.vertical-img-size` / `.horizon-img-size` src** |
| 关闭对话框保存 | ✅ | 点击主对话框「确定」 |

**关键代码（4 步搞定封面替换）：**
```python
# 1. DataTransfer 写文件到 input
# 2. 调 onInputChange / onMediaChange 触发上传
# 3. 等上传完成取 DownloadURL
# 4. 直接设封面预览 img.src = DownloadURL
page.evaluate("let v = d.querySelector('.vertical-img-size'); if (v) v.src = download_url;")
```

### 封面编辑对话框结构（实测 DOM 位置）

```
┌─────────────────────────────────────────────────┐
│  编辑个人主页卡片                                │
│  将会用在视频号个人主页...                        │
│                                   ┌───────────┐│
│  ┌──────────────────────┐         │  10万+    ││
│  │                      │         │  预览    ││
│  │  平铺展示 (400x400)  │         │          ││
│  │  视频帧裁剪区域       │         │          ││
│  │                      │         │          ││
│  └──────────────────────┘         └───────────┘│
│  ┌──────────────────┬──────────┐               │
│  │ 从视频中选择封面  │ 上传封面 │               │
│  │ (307,565,333x63) │ (659,565,48x63)         │
│  └──────────────────┴──────────┘               │
│              [取消]  [确定]                     │
└─────────────────────────────────────────────────┘
```

**关键元素选择器：**
- 编辑按钮: `.edit-btn`（文本="编辑"，位于封面预览区）
- 上传封面区域: `.single-cover-uploader-wrap`（x≈683, y≈596）
- 从视频中选择: `.key-frames-slider`（滑动选帧）
- 封面 file input: shadow DOM 内 `input[type="file"]` 且 `accept` 含 `image/*`

### 完整测试脚本

`test_cover_full.py` — 实现了完整的封面替换流程：
1. 上传视频 → 等完成
2. 点击「编辑」按钮 → 打开编辑封面对话框
3. 点击 `.single-cover-uploader-wrap` → 触发封面上传
4. `set_input_files` 上传封面文件
5. 在裁剪对话框中找「确定」按钮并点击
6. 验证封面预览 src 是否变化

### 已知限制 & 踩坑经验

- 封面上传依赖视频预览区的存在（必须先上传视频才能看到封面 file input）
- Drive API 下载需要 app 有 `drive:drive:readonly` 权限
- 多个 input[type="file"] 时需精准区分视频上传和封面上传（视频的 accept 含 `video/*`，封面的 accept 含 `image/*`）
- 封面字段在飞书表格中是附件数组，可能为空
- 封面失败不影响核心发布流程（非阻塞设计）

### 实测踩坑（2026-05-25 已验证）

| 坑点 | 说明 | 解决方案 |
|------|------|----------|
| **`.input-editor` 误导** | `.input-editor` 在**上传前（空白页）和上传后（编辑页）都存在**，不能据此判断"已有视频" | 检测到 `.input-editor` 时应刷新页面重新上传（`about:blank` 中转），而不是跳过上传 |
| **`shadow_eval` ASI 陷阱** | `return {js_code};` 在多行 js_code 时，JS 自动分号插入使 `return` 提前返回 undefined | 模板去掉外层 `return`，要求每个 js_code 自带 `return` 语句 |
| **封面非隐藏 file input** | 封面不是隐藏的 `<input type="file">`，而是页面上传区域渲染出的可见 file input；上传视频后才出现 | 需要先上传视频、等 `.input-editor` 重新出现，然后才有 `accept="image/*"` 的 file input |
| **Chrome session 恢复** | 持久化 session 会恢复上次上传状态，新旧状态混杂导致文件 input 不匹配 | 刷新页面清空 session 恢复状态，重新上传 |

---

## 2026-06-01 代码改动

### 脚本退出

**文件：** `publish.py`（末尾 `main()` 函数）

**改动前（浪费）：**
```python
while True:
    time.sleep(60)
    try:
        _ = page.url
    except:
        break
```

**改动后（自动退出）：**
```python
try:
    ctx.close()
except:
    pass
```

**原因：** 用户反馈跑完后没必要挂起，直接退出即可。登录态保存在 `persistent_context` 的 `user_data_dir` 中，下次启动自动恢复。

### 清理文件命名

新增的文件名使用 `{原文件名}_{时间戳}.扩展名` 格式，避免同名下载冲突：
```python
# 在 feishu_download() 中处理重名
save_path = os.path.join(DOWNLOAD_DIR, f"{os.path.splitext(filename)[0]}_{int(time.time())}{ext}")
```

---

## 配置参数速查（发布用）
