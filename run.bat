@echo off
chcp 65001 >nul
echo ===== 微信视频号自动化 =====
echo.

:: 设置 Python 输出无缓冲
set PYTHONUNBUFFERED=1

:: 检查 config/settings.py
if not exist config\settings.py (
    echo ❌ 未找到 config/settings.py！
    echo   请先复制 config/settings.example.py 并填写凭据。
    pause
    exit /b 1
)

:: 显示菜单
echo 请选择操作:
echo  1. 爬取数据（从视频号后台获取播放数据）
echo  2. 飞书发布（将飞书待发布视频发布到视频号）
echo  3. 飞书修改（修改已排期/已发布视频信息）
echo  4. 自动判断（有修改先改，有发布再发）
echo.
set /p choice="输入数字 (1-4): "

if "%choice%"=="1" (
    echo.
    echo 📊 爬取数据...
    python -m src.scraper
) else if "%choice%"=="2" (
    echo.
    echo 📤 飞书发布...
    python -m src.publish
) else if "%choice%"=="3" (
    echo.
    echo ✏️ 飞书修改...
    python -m src.modify_video
) else if "%choice%"=="4" (
    echo.
    echo 🤖 自动判断...
    python -m src.feishu_auto
) else (
    echo ❌ 无效选择
)

echo.
pause
