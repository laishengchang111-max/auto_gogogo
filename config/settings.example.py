"""
飞书配置模板 — 复制为 settings.py 并填入真实凭据后再运行。
"""
# ===== 飞书应用凭据 =====
FEISHU_APP_ID = 'cli_xxxxxxxxxxxxxxxxx'
FEISHU_APP_SECRET = 'xxxxxxxxxxxxxxxxxxxxxxxxxxxx'

# ===== 飞书多维表格（日常数据表）=====
APP_TOKEN_DATA = 'xxxxxxxxxxxxxxxxxxxxxxxxxxxx'  # 视频号数据
TABLE_ID_DATA = 'xxxxxxxxx'                       # 

# ===== 飞书多维表格（发布用表）=====
APP_TOKEN_PUBLISH = 'xxxxxxxxxxxxxxxxxxxxxxxxxxxx'
TABLE_ID_PUBLISH = 'xxxxxxxxx'

# ===== 飞书用户（接收通知）=====
FEISHU_USER_OPEN_ID = 'ou_xxxxxxxxxxxxxxxxxxxxxxxxx'

# ===== 本地路径 =====
DOWNLOAD_DIR = 'C:/Users/xxx/.feishu-publish-cache'
