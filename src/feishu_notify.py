"""
飞书通知脚本 — 发送扫码提醒 / 错误通知到用户。
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Fix Windows GBK console encoding for emoji characters
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

from src.feishu_utils import send_notification


def notify_scan_qrcode(task_name=None):
    """发送扫码登录提醒"""
    name = task_name or '爬取数据' if len(sys.argv) < 2 else sys.argv[1]
    ok = send_notification(f'任务「{name}」', '需要你扫码登录视频号，请到电脑前打开 WorkBuddy 完成扫码。')
    if ok:
        print(f'[通知] ✅ 已发送飞书扫码提醒（任务: {name}）')
    else:
        print(f'[通知] ❌ 发送失败')
    return ok


if __name__ == '__main__':
    notify_scan_qrcode()
