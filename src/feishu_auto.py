"""
飞书 → 视频号 自动发布/修改 统一入口
======================================
根据飞书表格中的记录状态自动分发：
- 有「待修改」记录 → 走 modify 流程
- 有「未发布」记录 → 走 publish 流程
- 两者都有 → 先修改后发布
"""
import os, sys, time, json, requests

# Fix Windows GBK console encoding for emoji characters
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

# 确保项目根目录在 sys.path 中，以便导入 config 模块
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from config.settings import (
        FEISHU_APP_ID, FEISHU_APP_SECRET,
        APP_TOKEN_PUBLISH, TABLE_ID_PUBLISH,
    )
    APP_TOKEN = APP_TOKEN_PUBLISH
    TABLE_ID = TABLE_ID_PUBLISH
except ImportError:
    FEISHU_APP_ID = os.environ.get('FEISHU_APP_ID', '')
    FEISHU_APP_SECRET = os.environ.get('FEISHU_APP_SECRET', '')
    APP_TOKEN = os.environ.get('FEISHU_APP_TOKEN', '')
    TABLE_ID = os.environ.get('FEISHU_TABLE_ID', '')

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLISH_SCRIPT = os.path.join(BASE_DIR, 'publish.py')
MODIFY_SCRIPT = os.path.join(BASE_DIR, 'modify_video.py')
PYTHON = sys.executable


def get_tenant_token():
    r = requests.post(
        'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
        json={'app_id': FEISHU_APP_ID, 'app_secret': FEISHU_APP_SECRET},
        timeout=15
    )
    data = r.json()
    if data.get('code') != 0:
        raise RuntimeError(f"飞书 token 获取失败: {data}")
    return data['tenant_access_token']


def get_record_statuses():
    """统计待处理和待修改的记录数"""
    h = {'Authorization': f'Bearer {get_tenant_token()}', 'Content-Type': 'application/json'}
    page_token = None
    pending_count = 0
    modify_count = 0
    while True:
        url = f'https://open.feishu.cn/open-apis/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records?page_size=20'
        if page_token:
            url += f'&page_token={page_token}'
        r = requests.get(url, headers=h, timeout=15)
        data = r.json()
        if data.get('code') != 0:
            raise RuntimeError(f"飞书记录 API 错误: code={data.get('code')}")
        for item in data['data']['items']:
            status = item.get('fields', {}).get('发布状态', '')
            if status == '待修改':
                modify_count += 1
            elif status == '未发布':
                pending_count += 1
        if not data['data'].get('has_more'):
            break
        page_token = data['data'].get('page_token')
    return pending_count, modify_count


def main():
    print("=" * 50)
    print("飞书 → 视频号 自动调度 v1")
    print("=" * 50)

    print("\n[检查] 飞书表格状态...")
    try:
        pending_count, modify_count = get_record_statuses()
    except Exception as e:
        print(f"[ERROR] {e}")
        sys.exit(1)

    print(f"  未发布: {pending_count} 条")
    print(f"  待修改: {modify_count} 条")

    if pending_count == 0 and modify_count == 0:
        print("  无任务，退出")
        return

    # 先执行修改
    if modify_count > 0:
        print(f"\n{'=' * 50}")
        print(f"执行修改工作流（{modify_count} 条）")
        print(f"{'=' * 50}")
        ret = os.system(f'"{PYTHON}" "{MODIFY_SCRIPT}"')
        if ret != 0:
            print(f"[WARN] 修改脚本退出码: {ret}")

    # 再执行发布
    if pending_count > 0:
        print(f"\n{'=' * 50}")
        print(f"执行发布工作流（{pending_count} 条）")
        print(f"{'=' * 50}")
        ret = os.system(f'"{PYTHON}" "{PUBLISH_SCRIPT}"')
        if ret != 0:
            print(f"[WARN] 发布脚本退出码: {ret}")

    print(f"\n✅ 全部完成")


if __name__ == "__main__":
    main()
