"""
飞书 API 通用工具模块 — 封装 token 获取、字段管理、记录读写、消息推送。
"""
import sys, requests, time, json, os
from datetime import datetime

# Fix Windows GBK console encoding for emoji characters
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

# 导入配置（优先本地 config/settings.py，失败则回退环境变量）
try:
    from config.settings import (
        FEISHU_APP_ID, FEISHU_APP_SECRET,
        APP_TOKEN_DATA, TABLE_ID_DATA,
        APP_TOKEN_PUBLISH, TABLE_ID_PUBLISH,
        FEISHU_USER_OPEN_ID, DOWNLOAD_DIR
    )
except ImportError:
    FEISHU_APP_ID = os.environ.get('FEISHU_APP_ID', '')
    FEISHU_APP_SECRET = os.environ.get('FEISHU_APP_SECRET', '')
    APP_TOKEN_DATA = os.environ.get('APP_TOKEN_DATA', 'TuqxbluQvagGlRsDp4AcMgLgnEc')
    TABLE_ID_DATA = os.environ.get('TABLE_ID_DATA', 'tblRfz5rRqoiLlMH')
    APP_TOKEN_PUBLISH = os.environ.get('APP_TOKEN_PUBLISH', 'LwvCbU8PZapRtYs3Ab8ctw5anDg')
    TABLE_ID_PUBLISH = os.environ.get('TABLE_ID_PUBLISH', 'tblAHQF9CiQ8xa5l')
    FEISHU_USER_OPEN_ID = os.environ.get('FEISHU_USER_OPEN_ID', 'ou_c81ed57b2bfceafecfdfac23e0904cd1')
    DOWNLOAD_DIR = os.environ.get('DOWNLOAD_DIR', os.path.expanduser('~/.feishu-publish-cache'))


def get_tenant_token():
    """获取飞书 tenant_access_token"""
    r = requests.post(
        'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
        json={'app_id': FEISHU_APP_ID, 'app_secret': FEISHU_APP_SECRET},
        timeout=15
    )
    data = r.json()
    if data.get('code') != 0:
        raise RuntimeError(f"飞书 token 获取失败: {data}")
    return data['tenant_access_token']


def get_headers():
    return {'Authorization': f'Bearer {get_tenant_token()}', 'Content-Type': 'application/json'}


def get_fields(app_token, table_id):
    """获取多维表格字段列表"""
    r = requests.get(
        f'https://open.feishu.cn/open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/fields',
        headers=get_headers(), timeout=15
    )
    return {f['field_name']: f['field_id'] for f in r.json()['data']['items']}


def ensure_fields(app_token, table_id, field_defs):
    """确保指定字段存在（缺失则创建）"""
    existing = get_fields(app_token, table_id)
    for cfg in field_defs:
        if cfg['field_name'] not in existing:
            r = requests.post(
                f'https://open.feishu.cn/open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/fields',
                headers=get_headers(), json=cfg, timeout=15
            )
            time.sleep(0.3)
            if r.json().get('code') == 0:
                print(f'  ✅ 创建字段: {cfg["field_name"]}')
            else:
                print(f'  ⚠️  字段创建失败: {cfg["field_name"]} - {r.json().get("msg")}')
    time.sleep(1)


def get_records(app_token, table_id, page_size=50):
    """遍历获取所有记录"""
    records = []
    page_token = None
    while True:
        url = f'https://open.feishu.cn/open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/records?page_size={page_size}'
        if page_token:
            url += f'&page_token={page_token}'
        r = requests.get(url, headers=get_headers(), timeout=15)
        data = r.json().get('data', {})
        records.extend(data.get('items', []))
        if not data.get('has_more'):
            break
        page_token = data.get('page_token')
    return records


def create_record(app_token, table_id, fields_dict):
    """创建一条记录"""
    r = requests.post(
        f'https://open.feishu.cn/open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/records',
        headers=get_headers(), json={'fields': fields_dict}, timeout=15
    )
    return r.json().get('code') == 0


def delete_record(app_token, table_id, record_id):
    """删除一条记录"""
    r = requests.delete(
        f'https://open.feishu.cn/open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}',
        headers=get_headers(), timeout=15
    )
    return r.json().get('code') == 0


def update_record(app_token, table_id, record_id, fields_dict):
    """更新一条记录"""
    r = requests.put(
        f'https://open.feishu.cn/open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}',
        headers=get_headers(), json={'fields': fields_dict}, timeout=15
    )
    return r.json().get('code') == 0


def send_notification(title, message):
    """发送飞书消息给用户（扫码提醒 / 错误通知）"""
    token = get_tenant_token()
    r = requests.post(
        'https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=open_id',
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
        json={
            'receive_id': FEISHU_USER_OPEN_ID,
            'msg_type': 'text',
            'content': json.dumps({'text': f'{title}\n{message}'})
        },
        timeout=15
    )
    return r.json().get('code') == 0


def download_attachment(app_token, table_id, record_id, field_name='封面', save_dir=None):
    """从飞书下载附件字段（封面/视频等）"""
    save_dir = save_dir or DOWNLOAD_DIR
    os.makedirs(save_dir, exist_ok=True)
    
    h = get_headers()
    r = requests.get(
        f'https://open.feishu.cn/open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}',
        headers=h, timeout=15
    )
    if r.status_code != 200:
        print(f'⚠️ 读取飞书记录失败: {r.status_code}')
        return None
    
    fields = r.json().get('data', {}).get('record', {}).get('fields', {})
    attachments = fields.get(field_name, [])
    if not attachments:
        print(f'⚠️ 无附件字段: {field_name}')
        return None
    
    file_token = attachments[0]['file_token']
    filename = attachments[0].get('name', 'unknown')
    
    dl = requests.get(
        f'https://open.feishu.cn/open-apis/drive/v1/medias/{file_token}/download',
        headers=h, timeout=60
    )
    if dl.status_code != 200:
        print(f'⚠️ 附件下载失败: {dl.status_code}')
        return None
    
    base, ext = os.path.splitext(filename)
    save_path = os.path.join(save_dir, f'{base}_{int(time.time())}{ext}')
    with open(save_path, 'wb') as f:
        f.write(dl.content)
    print(f'✅ 附件已下载: {save_path}')
    return save_path


# ===== 数据表字段定义 =====
FIELD_DEFS_DATA = [
    {'field_name': '序号', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '发布时间', 'type': 5, 'property': {'date_formatter': 'yyyy/MM/dd HH:mm'}},
    {'field_name': '视频标题', 'type': 1},
    {'field_name': '播放量', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '点赞', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '评论', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '转发', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '收藏', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '阅后关注', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '完播率', 'type': 2, 'property': {'formatter': '0.0000'}},
    {'field_name': '前2秒跳出率', 'type': 2, 'property': {'formatter': '0.0000'}},
    {'field_name': '3秒完播率(%)', 'type': 2, 'property': {'formatter': '0.00'}},
    {'field_name': '平均播放时长(秒)', 'type': 2, 'property': {'formatter': '0.00'}},
    {'field_name': '视频总时长(秒)', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '总播放时长(秒)', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '昨日播放', 'type': 2, 'property': {'formatter': '0'}},
]

# ===== 发布表字段定义 =====
FIELD_DEFS_PUBLISH = [
    {'field_name': '序号', 'type': 2, 'property': {'formatter': '0'}},
    {'field_name': '发布状态', 'type': 1},
    {'field_name': '视频标题', 'type': 1},
    {'field_name': '描述', 'type': 1},
    {'field_name': '定时时间', 'type': 5, 'property': {'date_formatter': 'yyyy/MM/dd HH:mm'}},
    {'field_name': '集名称', 'type': 1},
    {'field_name': '关键词', 'type': 1},
    {'field_name': '封面', 'type': 15, 'property': {'formatter': ''}},
    {'field_name': '视频', 'type': 15, 'property': {'formatter': ''}},
]
