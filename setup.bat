@echo off
chcp 65001 >nul
echo ===== 微信视频号自动化 — 环境安装 =====
echo.

:: 安装 Python 依赖
echo [1/3] 安装 Python 依赖...
python -m pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo ❌ 安装失败，请确认 Python 已安装
    pause
    exit /b 1
)

:: 安装 Playwright 浏览器
echo [2/3] 安装 Playwright Chromium...
python -m playwright install chromium
if %errorlevel% neq 0 (
    echo ⚠️ Playwright 浏览器安装失败，可手动运行: python -m playwright install chromium
)

:: 配置提醒
echo [3/3] 配置提醒
echo.
echo ========================================
echo  ⚠️ 首次使用前请完成以下步骤:
echo ========================================
echo  1. 复制 config/settings.example.py 为 config/settings.py
echo  2. 在 settings.py 中填入飞书应用凭据
echo  3. 如果使用 agent-browser，请确保已安装: npm i -g agent-browser
echo  4. 如果使用爬取功能，还需要: playwright install chromium
echo ========================================
echo.
echo ✅ 安装完成！
pause
