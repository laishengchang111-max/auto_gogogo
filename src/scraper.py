"""
微信视频号数据爬取脚本。
从视频号后台 wujie-app shadow DOM 的 MobX store 提取视频数据。
使用 Playwright persistent context，与 publish.py 共享登录态。
"""
import asyncio, json, sys, os, time
from datetime import datetime

# Fix Windows GBK console encoding for emoji characters
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

from src.feishu_utils import (
    get_fields, ensure_fields, get_records, create_record, delete_record,
    APP_TOKEN_DATA, TABLE_ID_DATA, FIELD_DEFS_DATA
)

CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
CHROME_DATA = os.path.expanduser("~/.playwright-system-chrome/weixin-video")
MANAGE_URL = "https://channels.weixin.qq.com/platform/post/list"


async def shadow_eval(page, code):
    """在 wujie-app shadow DOM 内执行 JS，返回结果"""
    return await page.evaluate(f"""
        () => {{
            let app = document.querySelector('wujie-app');
            if (!app || !app.shadowRoot) return null;
            let d = app.shadowRoot.querySelector('html');
            if (!d) return null;
            {code}
        }}
    """)


async def extract_from_manage_page():
    """Playwright persistent context 登录 + 从管理页提取数据"""
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=CHROME_DATA,
            headless=False,
            executable_path=CHROME_EXE,
            viewport={"width": 1280, "height": 800},
            locale="zh-CN"
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        try:
            await page.goto(MANAGE_URL, wait_until='domcontentloaded', timeout=60000)
        except Exception:
            pass
        await asyncio.sleep(5)

        # 登录检测
        cur_url = page.url
        if 'login' in cur_url.lower():
            print('⏳ 需要扫码登录...')
            from src.feishu_notify import notify_scan_qrcode
            notify_scan_qrcode()
            try:
                await page.wait_for_url("**/platform**", timeout=240000)
                await page.goto(MANAGE_URL, wait_until='domcontentloaded', timeout=60000)
                await asyncio.sleep(5)
            except Exception:
                print('❌ 登录超时')
                await ctx.close()
                return None
        print('✅ 已登录')

        # 等 wujie-app 加载 + 数据渲染
        print('⏳ 等待页面数据加载...')
        for i in range(15):
            await asyncio.sleep(2)
            ready = await shadow_eval(page, """
                return !!(d.querySelector('.post-feed-item') || (window.__vue_app__));
            """)
            if ready:
                print(f'  页面就绪 ({i+1}轮)')
                break
        await asyncio.sleep(3)

        # 先滚到底部确保数据全部加载
        print('⏳ 滚动加载全部数据...')
        for s in range(15):
            await shadow_eval(page, """
                let body = d.querySelector('body');
                if (body) body.scrollTop += 2000;
            """)
            await asyncio.sleep(1.5)

        # 诊断页面结构 + dump window._store
        diag = await shadow_eval(page, """
            try {
                let info = [];
                info.push('wujie-app=' + !!document.querySelector('wujie-app'));
                info.push('feed-items=' + d.querySelectorAll('.post-feed-item').length);
                info.push('d._store=' + !!d._store);
                // Dump window._store structure
                if (window._store) {
                    let ks = Object.keys(window._store);
                    info.push('_store keys=' + (ks.length < 20 ? ks.join(',') : ks.slice(0,15).join(',') + '...+' + (ks.length-15)));
                    // Try postStore
                    if (window._store.postStore) {
                        let pks = Object.keys(window._store.postStore);
                        info.push('postStore keys=' + pks.slice(0,10).join(','));
                        if (window._store.postStore.list) {
                            let l = window._store.postStore.list;
                            info.push('postStore.list len=' + l.length);
                            if (l[0]) info.push('post[0] keys=' + Object.keys(l[0]).slice(0,15).join(','));
                        }
                    }
                    // Look for any key containing "list" or "post" in top-level _store
                    ks.filter(k => k.toLowerCase().includes('list') || k.toLowerCase().includes('post')).forEach(k => {
                        let v = window._store[k];
                        let t = Array.isArray(v) ? 'array('+v.length+')' : typeof v;
                        info.push('_store.' + k + '=' + t);
                    });
                }
                // Check iframe
                let ifr = document.querySelector('iframe');
                if (ifr && ifr.contentWindow) {
                    info.push('iframe has _store=' + !!ifr.contentWindow._store);
                    if (ifr.contentWindow._store) info.push('iframe _store keys=' + Object.keys(ifr.contentWindow._store).slice(0,10).join(','));
                }
                return info.join('||');
            } catch(e) { return 'err=' + e.message; }
        """)
        print('[诊断] ' + (diag or 'NULL'))

        # 提取数据 — 直接用 window._store
        print('提取数据...')
        for retry in range(8):
            await asyncio.sleep(2)
            data = await shadow_eval(page, """
                try {
                    // 方式1: window._store.postStore.list (新架构)
                    if (window._store && window._store.postStore && window._store.postStore.list) {
                        let posts = window._store.postStore.list;
                        if (posts.length > 0) {
                            return posts.map(function(p) { return {
                                标题: (p.desc && p.desc.description) ? p.desc.description.trim() : '(untitled)',
                                发表时间: new Date(p.createTime * 1000).toLocaleString('zh-CN'),
                                播放量: p.readCount || 0, 点赞: p.likeCount || 0, 评论: p.commentCount || 0,
                                转发: p.forwardCount || 0, 收藏: p.favCount || 0, 阅后关注: p.followCount || 0,
                                完播率: p.fullPlayRate ? (p.fullPlayRate*100).toFixed(2)+'%' : '-',
                                前2秒跳出率: p.fastFlipRate ? (p.fastFlipRate*100).toFixed(2)+'%' : '-',
                                "3秒完播率": p.fastFlipRate ? (100-p.fastFlipRate*100).toFixed(2)+'% (est)' : '-',
                                平均播放: p.avgPlayTimeSec ? p.avgPlayTimeSec.toFixed(2)+'s' : '-',
                                视频时长: (p.desc&&p.desc.media&&p.desc.media[0]) ? p.desc.media[0].videoPlayLen+'s' : '-',
                                昨日播放: p.yesterdayReadCount || 0,
                            }});
                        }
                    }
                    // 方式2: 搜索 _store 下的数组（可能是 list/items/data 等）
                    if (window._store) {
                        for (let key of Object.keys(window._store)) {
                            let v = window._store[key];
                            if (Array.isArray(v) && v.length > 0 && v[0].readCount !== undefined) {
                                return v.map(p => ({
                                    标题: (p.desc&&p.desc.description)||'(untitled)',
                                    发表时间: new Date((p.createTime||0)*1000).toLocaleString('zh-CN'),
                                    播放量: p.readCount||0, 点赞: p.likeCount||0, 评论: p.commentCount||0,
                                    转发: p.forwardCount||0, 收藏: p.favCount||0, 阅后关注: p.followCount||0,
                                    完播率: p.fullPlayRate?(p.fullPlayRate*100).toFixed(2)+'%':'-',
                                    前2秒跳出率: p.fastFlipRate?(p.fastFlipRate*100).toFixed(2)+'%':'-',
                                    "3秒完播率": p.fastFlipRate?(100-p.fastFlipRate*100).toFixed(2)+'% (est)':'-',
                                    平均播放: p.avgPlayTimeSec?p.avgPlayTimeSec.toFixed(2)+'s':'-',
                                    视频时长: (p.desc&&p.desc.media&&p.desc.media[0])?p.desc.media[0].videoPlayLen+'s':'-',
                                    昨日播放: p.yesterdayReadCount||0,
                                }));
                            }
                        }
                    }
                    // 方式3: iframe._store
                    let ifr = document.querySelector('iframe');
                    if (ifr && ifr.contentWindow && ifr.contentWindow._store && ifr.contentWindow._store.postStore && ifr.contentWindow._store.postStore.list) {
                        return ifr.contentWindow._store.postStore.list.map(function(p) { return {
                            标题: (p.desc && p.desc.description) ? p.desc.description.trim() : '(untitled)',
                            发表时间: new Date(p.createTime * 1000).toLocaleString('zh-CN'),
                            播放量: p.readCount || 0, 点赞: p.likeCount || 0, 评论: p.commentCount || 0,
                            转发: p.forwardCount || 0, 收藏: p.favCount || 0, 阅后关注: p.followCount || 0,
                            完播率: p.fullPlayRate ? (p.fullPlayRate*100).toFixed(2)+'%' : '-',
                            前2秒跳出率: p.fastFlipRate ? (p.fastFlipRate*100).toFixed(2)+'%' : '-',
                            "3秒完播率": p.fastFlipRate ? (100-p.fastFlipRate*100).toFixed(2)+'% (est)' : '-',
                            平均播放: p.avgPlayTimeSec ? p.avgPlayTimeSec.toFixed(2)+'s' : '-',
                            视频时长: (p.desc&&p.desc.media&&p.desc.media[0]) ? p.desc.media[0].videoPlayLen+'s' : '-',
                            昨日播放: p.yesterdayReadCount || 0,
                        }});
                    }
                    return {e: 'no store data found'};
                } catch(ex) { return {e: 'ex: '+ex.message}; }
            """)

            if isinstance(data, list) and len(data) > 0 and '播放量' in data[0]:
                await ctx.close()
                return data
            err = data.get('e', type(data).__name__) if isinstance(data, dict) else type(data).__name__
            print(f'  retry {retry+1}/8: {str(err)[:80]}')

        await ctx.close()
        return None


def write_to_feishu(records):
    """将爬取数据写入飞书多维表格（先删旧记录再写新记录）"""
    # 删除旧记录
    old_records = get_records(APP_TOKEN_DATA, TABLE_ID_DATA)
    for r in old_records:
        rid = r.get('record_id')
        if rid:
            delete_record(APP_TOKEN_DATA, TABLE_ID_DATA, rid)
    time.sleep(1)

    ensure_fields(APP_TOKEN_DATA, TABLE_ID_DATA, FIELD_DEFS_DATA)

    success = 0
    for i, r in enumerate(records):
        fields = {'序号': i + 1, '视频标题': r.get('标题', '无描述')}
        dt_str = r['发表时间'].strip()
        # Remove seconds if present (e.g., "2026/5/17 11:04:43" → "2026/5/17 11:04")
        if dt_str.count(':') >= 2:
            dt_str = dt_str.rsplit(':', 1)[0]
        # Normalize: ensure zero-padded month/day (split, pad, rejoin)
        parts = dt_str.split(' ')
        date_part = parts[0]
        time_part = parts[1] if len(parts) > 1 else '00:00'
        y, m, d = date_part.split('/')
        dt_str = f'{int(y):04d}/{int(m):02d}/{int(d):02d} {time_part}'
        dt = datetime.strptime(dt_str, '%Y/%m/%d %H:%M')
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


def main():
    print('=' * 50)
    print('📊 微信视频号数据爬取')
    print('=' * 50)

    records = asyncio.run(extract_from_manage_page())

    if not records:
        print('❌ 数据提取失败')
        return

    print(f'\n📋 共提取 {len(records)} 条视频')
    for r in records:
        print(f'  [{str(r.get("播放量", 0)):>6}] {r.get("发表时间", "")}  {r.get("标题", "")[:30]}')

    # 写入飞书
    print('\n📤 写入飞书多维表格...')
    write_to_feishu(records)
    print('\n✅ 完成')


if __name__ == '__main__':
    main()
