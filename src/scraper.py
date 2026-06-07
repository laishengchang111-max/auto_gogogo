"""
微信视频号数据爬取脚本。
从视频号后台 iframe MobX store 提取视频数据（播放量、完播率、跳出率等）。
双模式：
  1. 有登录态 → agent-browser headless 直接提取
  2. 无登录态 → Playwright 有头浏览器扫码登录后提取
"""
import asyncio, json, sys, subprocess

from src.feishu_utils import (
    get_fields, ensure_fields, get_records, create_record, delete_record,
    APP_TOKEN_DATA, TABLE_ID_DATA, FIELD_DEFS_DATA
)


def check_login_with_agent_browser():
    """用 agent-browser 检查是否已有登录态"""
    try:
        r = subprocess.run(
            ['agent-browser', '--session-name', 'weixin-video', 'open',
             'https://channels.weixin.qq.com/platform/post/list'],
            capture_output=True, text=True, timeout=30
        )
        if 'login.html' in r.stdout:
            return False  # 需要登录
        return True
    except Exception:
        return False


def extract_with_agent_browser():
    """用 agent-browser eval 从 iframe store 提取数据"""
    js_code = '''
    let cw1 = document.querySelector('iframe').contentWindow;
    let posts1 = cw1._store.postStore.list;
    JSON.stringify(posts1.map(function(p) { return {
        标题: p.desc && p.desc.description ? p.desc.description.trim() : '无描述',
        发表时间: new Date(p.createTime * 1000).toLocaleString('zh-CN'),
        播放量: p.readCount, 点赞: p.likeCount, 评论: p.commentCount,
        转发: p.forwardCount, 收藏: p.favCount, 阅后关注: p.followCount,
        完播率: p.fullPlayRate ? (p.fullPlayRate * 100).toFixed(2) + '%' : '-',
        前2秒跳出率: p.fastFlipRate ? (p.fastFlipRate * 100).toFixed(2) + '%' : '-',
        "3秒完播率": p.fastFlipRate ? (100 - p.fastFlipRate * 100).toFixed(2) + '% (估算)' : '-',
        平均播放: p.avgPlayTimeSec ? p.avgPlayTimeSec.toFixed(2) + '秒' : '-',
        视频时长: p.desc && p.desc.media && p.desc.media[0] ? p.desc.media[0].videoPlayLen + '秒' : '-',
        昨日播放: p.yesterdayReadCount,
    }}), null, 2);
    '''
    r = subprocess.run(
        ['agent-browser', '--session-name', 'weixin-video', 'eval', '--stdin'],
        input=js_code, capture_output=True, text=True, timeout=30
    )
    return json.loads(r.stdout)


async def login_and_extract_with_playwright():
    """Playwright 有头浏览器登录 + 提取数据"""
    from playwright.async_api import async_playwright
    
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=['--no-sandbox', '--disable-blink-features=AutomationControlled']
        )
        ctx = await browser.new_context(viewport={'width': 1280, 'height': 800})
        page = await ctx.new_page()
        await page.goto(
            'https://channels.weixin.qq.com/platform/post/list',
            wait_until='networkidle'
        )
        print('⏳ 浏览器已打开，请扫码登录...')

        for i in range(60):
            await asyncio.sleep(3)
            url = page.url
            if 'login' not in url and 'platform' in url:
                print(f'✅ 登录成功！(第{i+1}轮)')
                break
            print(f'  ⏳ 等待扫码...({i+1}/60)')
        else:
            print('❌ 登录超时')
            await browser.close()
            return None

        await asyncio.sleep(4)
        data = await page.evaluate('''
            () => {
                let ifr = document.querySelector('iframe');
                if (!ifr) return {error: 'no iframe'};
                let cw = ifr.contentWindow;
                if (!cw._store || !cw._store.postStore) return {error: 'no store'};
                return cw._store.postStore.list.map(function(p) { return {
                    标题: p.desc && p.desc.description ? p.desc.description.trim() : '无描述',
                    发表时间: new Date(p.createTime * 1000).toLocaleString('zh-CN'),
                    播放量: p.readCount, 点赞: p.likeCount, 评论: p.commentCount,
                    转发: p.forwardCount, 收藏: p.favCount, 阅后关注: p.followCount,
                    完播率: p.fullPlayRate ? (p.fullPlayRate * 100).toFixed(2) + '%' : '-',
                    前2秒跳出率: p.fastFlipRate ? (p.fastFlipRate * 100).toFixed(2) + '%' : '-',
                    "3秒完播率": p.fastFlipRate ? (100 - p.fastFlipRate * 100).toFixed(2) + '% (估算)' : '-',
                    平均播放: p.avgPlayTimeSec ? p.avgPlayTimeSec.toFixed(2) + '秒' : '-',
                    视频时长: p.desc?.media?.[0]?.videoPlayLen + '秒' || '-',
                    昨日播放: p.yesterdayReadCount,
                }});
            }
        ''')
        await browser.close()
        return data if isinstance(data, list) else None


def write_to_feishu(records):
    """将爬取数据写入飞书多维表格（先删旧记录再写新记录）"""
    import time
    from datetime import datetime
    
    # 删除旧记录
    old_records = get_records(APP_TOKEN_DATA, TABLE_ID_DATA)
    for r in old_records:
        rid = r.get('record_id')
        if rid:
            delete_record(APP_TOKEN_DATA, TABLE_ID_DATA, rid)
    time.sleep(1)
    
    ensure_fields(APP_TOKEN_DATA, TABLE_ID_DATA, FIELD_DEFS_DATA)
    all_field_names = {f['field_name'] for f in get_fields(APP_TOKEN_DATA, TABLE_ID_DATA)}
    
    success = 0
    for i, r in enumerate(records):
        fields = {'序号': i + 1, '视频标题': r.get('标题', '无描述')}
        dt = datetime.strptime(r['发表时间'], '%Y/%m/%d %H:%M')
        fields['发布时间'] = int(dt.timestamp() * 1000)
        
        field_map = {
            '播放量': '播放量', '点赞': '点赞', '评论': '评论', '转发': '转发',
            '收藏': '收藏', '阅后关注': '阅后关注', '完播率': '完播率',
            '前2秒跳出率': '前2秒跳出率', '3秒完播率(%)': '3秒完播率(%)',
            '平均播放时长(秒)': '平均播放时长(秒)', '视频总时长(秒)': '视频总时长(秒)',
            '总播放时长(秒)': '总播放时长(秒)', '昨日播放': '昨日播放'
        }
        for src, dst in field_map.items():
            val = r.get(src, 0)
            if val in (None, '', '-'):
                val = 0
            fields[dst] = float(str(val).replace('%', '').replace('秒', '').replace('(估算)', '').replace(',', ''))
        
        if create_record(APP_TOKEN_DATA, TABLE_ID_DATA, fields):
            success += 1
    
    print(f'✅ 飞书写入完成: {success}/{len(records)} 条')
    return success == len(records)


def extract_datetime_str(record):
    """从记录中提取发表时间字符串（前16字符）"""
    s = record.get('发表时间', '')
    return s[:16] if len(s) >= 16 else s


def main():
    print('=' * 50)
    print('📊 微信视频号数据爬取')
    print('=' * 50)
    
    # 检查登录态
    logged_in = check_login_with_agent_browser()
    
    if logged_in:
        print('✅ 已有登录态，直接提取...')
        records = extract_with_agent_browser()
    else:
        print('⏳ 需要登录，启动 Playwright 有头浏览器...')
        from src.feishu_notify import notify_scan_qrcode
        notify_scan_qrcode()
        records = asyncio.run(login_and_extract_with_playwright())
    
    if not records:
        print('❌ 数据提取失败')
        return
    
    print(f'\n📋 共提取 {len(records)} 条视频')
    for r in records:
        print(f'  [{r.get("播放量", 0):>5}] {r.get("发表时间", "")}  {r.get("标题", "")[:30]}')
    
    # 写入飞书
    print('\n📤 写入飞书多维表格...')
    write_to_feishu(records)
    print('\n✅ 完成')


if __name__ == '__main__':
    main()
