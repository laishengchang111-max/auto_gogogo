# 微信视频号自动化工具

> 飞书多维表格 ⇄ 微信视频号助手 全链路自动化。

## 三大功能

| 功能 | 入口 | 说明 |
|------|------|------|
| 📊 **数据爬取** | `scraper.py` | 从视频号后台提取视频数据（播放量、完播率、跳出率等），写入飞书多维表格 |
| 📤 **自动发布** | `publish.py` | 从飞书读取待发布视频 → 上传到视频号 → 设描述/定时/合集/封面 → 发表 → 回写 |
| ✏️ **自动修改** | `modify_video.py` | 飞书标记「待修改」→ 在视频号管理页匹配视频 → 修改字段 → 重新发表 → 回写 |
| 🤖 **自动调度** | `feishu_auto.py` | 自动检测飞书状态：先处理修改，再处理发布 |

## 快速开始

### 1. 安装

```bash
# 克隆项目
git clone <repo-url>
cd weixin-video-automation

# 安装依赖
pip install -r requirements.txt
playwright install chromium   # 浏览器自动化引擎
```

### 2. 配置

```bash
cp config/settings.example.py config/settings.py
```

编辑 `config/settings.py`，填入飞书应用凭据：

| 配置项 | 说明 | 获取方式 |
|--------|------|----------|
| `FEISHU_APP_ID` / `FEISHU_APP_SECRET` | 飞书自建应用凭据 | https://open.feishu.cn/app |
| `APP_TOKEN_DATA` / `TABLE_ID_DATA` | 视频数据多维表格 | 飞书表格 URL 中提取 |
| `APP_TOKEN_PUBLISH` / `TABLE_ID_PUBLISH` | 发布用多维表格 | 同上 |
| `FEISHU_USER_OPEN_ID` | 你的飞书用户 ID | 飞书 IM 消息调试 |

> ⚠️ `config/settings.py` 已被 `.gitignore` 排除，不会提交到 GitHub。

### 3. 运行

```bash
# 爬取数据
python -m src.scraper

# 发布视频
python -m src.publish

# 修改视频
python -m src.modify_video

# 自动调度
python -m src.feishu_auto
```

Windows 用户也可双击 `run.bat` 选择菜单。

## 技术架构

```
┌─────────────────────────────────────────────────┐
│                  飞书多维表格                      │
│  (数据表 / 发布表)                               │
└────────┬────────────┬──────────────┬────────────┘
         │            │              │
         ▼            ▼              ▼
   ┌─────────┐ ┌──────────┐ ┌────────────┐
   │ 爬取数据 │ │ 自动发布  │ │ 自动修改   │
   │ scraper │ │ publish  │ │ modify     │
   └────┬────┘ └────┬─────┘ └─────┬──────┘
        │           │             │
        ▼           ▼             ▼
   ┌───────────────────────────────────────────┐
   │         微信视频号助手 (channels.weixin)    │
   │   Playwright 浏览器自动化 + agent-browser  │
   └───────────────────────────────────────────┘
```

## 技术栈

- **浏览器自动化**: [Playwright](https://playwright.dev/)（有头模式）/ [agent-browser](https://github.com/sean1832/agent-browser)（headless）
- **飞书 API**: 多维表格读写 + IM 消息推送
- **图片处理**: Pillow（封面预裁剪 3:4 / 4:3）

## 项目结构

```
weixin-video-automation/
├── README.md
├── requirements.txt
├── .gitignore
├── setup.bat              # 环境安装脚本
├── run.bat                # Windows 菜单运行
├── config/
│   ├── settings.example.py # 配置模板（无凭据）
│   └── settings.py         # ⚠️ 本地配置（.gitignore）
├── src/
│   ├── __init__.py
│   ├── feishu_utils.py     # 飞书 API 通用工具
│   ├── feishu_notify.py    # 扫码通知
│   ├── scraper.py          # 数据爬取
│   ├── publish.py          # 自动发布
│   ├── modify_video.py     # 自动修改
│   └── feishu_auto.py      # 自动调度
└── skills/
    ├── wechat-video-scraper/   # 爬取 Skill 文档
    ├── feishu-publish/         # 发布 Skill 文档
    └── feishu-modify/          # 修改 Skill 文档
```

## 注意事项

- 扫码登录时需用户手动扫码，脚本会通过飞书发送提醒
- 登录态使用 Playwright persistent context 保存，重启电脑后仍有效
- agent-browser 的 `--headed` 模式在 Windows 下存在已知问题，改用 Playwright 直接启动有头浏览器
