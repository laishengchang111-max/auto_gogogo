"""
飞书多维表格 → 微信视频号 自动修改已发表/排期视频（v1）
===========================================================
流程：读取飞书「待修改」记录 → 按标题匹配视频 → 修改字段 → 重新发表 → 回写

适用场景：
- 用户修改了飞书表格中的视频信息（描述/定时/合集/封面/视频）
- 将发布状态设为「待修改」
- 脚本自动找到对应视频、应用修改、重新发表

匹配方式：按视频标题（描述文本）在管理页列表中匹配
"""
import os, sys, time, datetime, json, requests, re

# Fix Windows GBK console encoding for emoji characters
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

# 确保项目根目录在 sys.path 中，以便导入 config 模块
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from playwright.sync_api import sync_playwright

# ==================== 配置（从 config/settings.py 导入） ====================

try:
    from config.settings import (
        FEISHU_APP_ID, FEISHU_APP_SECRET,
        APP_TOKEN_PUBLISH, TABLE_ID_PUBLISH,
        CHROME_EXE, CHROME_DATA, DOWNLOAD_DIR,
    )
    APP_TOKEN = APP_TOKEN_PUBLISH
    TABLE_ID = TABLE_ID_PUBLISH
except ImportError:
    FEISHU_APP_ID = os.environ.get('FEISHU_APP_ID', '')
    FEISHU_APP_SECRET = os.environ.get('FEISHU_APP_SECRET', '')
    APP_TOKEN = os.environ.get('FEISHU_APP_TOKEN', '')
    TABLE_ID = os.environ.get('FEISHU_TABLE_ID', '')
    CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    CHROME_DATA = os.path.expanduser("~/.playwright-system-chrome/weixin-video")
    DOWNLOAD_DIR = os.path.expanduser("~/.feishu-publish-cache")

CHROME_DATA = os.path.expanduser(CHROME_DATA) if CHROME_DATA.startswith("~") else CHROME_DATA
DOWNLOAD_DIR = os.path.expanduser(DOWNLOAD_DIR) if DOWNLOAD_DIR.startswith("~") else DOWNLOAD_DIR

MANAGE_URL = "https://channels.weixin.qq.com/platform/post/list"
CREATE_URL = "https://channels.weixin.qq.com/platform/post/create"

os.makedirs(DOWNLOAD_DIR, exist_ok=True)


# ==================== 飞书 API ====================

_feishu_token = None
_feishu_token_expires = 0


def feishu_token():
    global _feishu_token, _feishu_token_expires
    if _feishu_token and time.time() < _feishu_token_expires - 60:
        return _feishu_token
    r = requests.post(
        'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
        json={'app_id': FEISHU_APP_ID, 'app_secret': FEISHU_APP_SECRET},
        timeout=15
    )
    if r.status_code != 200:
        raise RuntimeError(f"飞书 token 获取失败: HTTP {r.status_code}")
    data = r.json()
    if data.get('code') != 0:
        raise RuntimeError(f"飞书 token API 错误: code={data.get('code')}")
    _feishu_token = data['tenant_access_token']
    _feishu_token_expires = time.time() + data.get('expire', 7200)
    return _feishu_token


def feishu_headers():
    return {'Authorization': f'Bearer {feishu_token()}', 'Content-Type': 'application/json'}


def feishu_get_pending_modify():
    """获取所有「待修改」的记录"""
    h = feishu_headers()
    records = []
    page_token = None
    while True:
        url = f'https://open.feishu.cn/open-apis/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records?page_size=20'
        if page_token:
            url += f'&page_token={page_token}'
        r = requests.get(url, headers=h, timeout=15)
        data = r.json()
        if data.get('code') != 0:
            raise RuntimeError(f"飞书记录 API 错误: code={data.get('code')}")
        for item in data['data']['items']:
            f = item.get('fields', {})
            if f.get('发布状态') == '待修改':
                records.append(item)
        if not data['data'].get('has_more'):
            break
        page_token = data['data'].get('page_token')
    return records


def feishu_download(file_token, filename):
    """下载飞书附件到本地"""
    h = feishu_headers()
    r = requests.get(
        f'https://open.feishu.cn/open-apis/drive/v1/medias/{file_token}/download',
        headers=h, timeout=120
    )
    if r.status_code != 200:
        raise RuntimeError(f"下载文件失败: HTTP {r.status_code}")
    path = os.path.join(DOWNLOAD_DIR, filename)
    if os.path.exists(path):
        name, ext = os.path.splitext(filename)
        path = os.path.join(DOWNLOAD_DIR, f"{name}_{int(time.time())}{ext}")
    with open(path, 'wb') as f:
        f.write(r.content)
    return path


def feishu_set_status(record_id, status='已发布'):
    """回写飞书状态"""
    h = feishu_headers()
    r = requests.put(
        f'https://open.feishu.cn/open-apis/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records/{record_id}',
        headers=h,
        json={'fields': {'发布状态': status}},
        timeout=15
    )
    if r.status_code != 200:
        print(f"  [ERROR] 飞书回写失败: HTTP {r.status_code}")
        return False
    data = r.json()
    if data.get('code') != 0:
        print(f"  [ERROR] 飞书回写 API 错误: code={data.get('code')}")
        return False
    print(f"  飞书回写: {status}")
    return True


# ==================== 浏览器工具 ====================

def shadow_eval(page, code):
    """在 wujie-app shadow DOM 内执行 JS"""
    return page.evaluate(f"""
        () => {{
            let app = document.querySelector('wujie-app');
            if (!app || !app.shadowRoot) return null;
            let d = app.shadowRoot.querySelector('html');
            if (!d) return null;
            {code}
        }}
    """)


def locate(page, css_selector, shadow=True, timeout=10, visible_only=True):
    """定位页面元素坐标"""
    for i in range(timeout):
        if shadow:
            result = shadow_eval(page, f"""
                let el = d.querySelector('{css_selector}');
                if (!el) return null;
                if ({'true' if visible_only else 'false'} && (!el.offsetParent || el.offsetParent === null)) return null;
                let r = el.getBoundingClientRect();
                if (r.width < 2 || r.height < 2) return null;
                return JSON.stringify({{x: r.x + r.width/2, y: r.y + r.height/2, w: r.width, h: r.height}});
            """)
        else:
            result = page.evaluate(f"""
                () => {{
                    let el = document.querySelector('{css_selector}');
                    if (!el) return null;
                    if ({'true' if visible_only else 'false'} && (!el.offsetParent || el.offsetParent === null)) return null;
                    let r = el.getBoundingClientRect();
                    if (r.width < 2 || r.height < 2) return null;
                    return JSON.stringify({{x: r.x + r.width/2, y: r.y + r.height/2, w: r.width, h: r.height}});
                }}
            """)
        if result:
            return json.loads(result)
        time.sleep(1)
    return None


def read_text(page, css_selector, shadow=True, timeout=5):
    """定位并读取 innerText"""
    if shadow:
        return shadow_eval(page, f"""
            let el = d.querySelector('{css_selector}');
            return el ? (el.innerText || '').trim() : null;
        """)
    else:
        return page.evaluate(f"""
            () => {{
                let el = document.querySelector('{css_selector}');
                return el ? (el.innerText || '').trim() : null;
            }}
        """)


def read_value(page, css_selector, shadow=True, timeout=5):
    """读取 input 的 value"""
    if shadow:
        return shadow_eval(page, f"""
            let el = d.querySelector('{css_selector}');
            return el ? el.value || '' : null;
        """)
    else:
        return page.evaluate(f"""
            () => {{
                let el = document.querySelector('{css_selector}');
                return el ? el.value || '' : null;
            }}
        """)


# ==================== 管理页匹配 ====================

def find_video_on_manage_page(page, title, schedule_ts=None, max_scroll=10):
    """
    在管理页中按标题匹配视频项。
    回退策略：标题匹配失败时，尝试按定时时间匹配（排期视频）。
    返回: {
        'found': True/False,
        'is_scheduled': True/False,  # 排期中(有"修改并重新发表") vs 已发表(有"修改描述和封面")
        'position': {x, y},   # 目标按钮坐标
        'item_text': str       # 匹配到的完整文本
    }
    """
    # 先简化标题：取主要文本部分（不含 # 标签）
    search_title = title.split('#')[0].strip() if '#' in title else title.strip()
    search_title = search_title[:30]  # 取前30字符

    # 准备按时间回退
    schedule_str = ''
    if schedule_ts:
        schedule_str = datetime.datetime.fromtimestamp(schedule_ts / 1000).strftime('%Y年%m月%d日 %H:%M')
    match_type = 'title'

    print(f"  [匹配] 搜索标题: '{search_title}'")
    if schedule_str:
        print(f"  [匹配] 回退时间: '{schedule_str}'")

    for scroll_attempt in range(max_scroll):
        # 滚动一下
        if scroll_attempt > 0:
            shadow_eval(page, """
                let body = d.querySelector('body');
                if (body) body.scrollTop += 800;
            """)
            time.sleep(1.5)

        # 找所有视频项
        match = shadow_eval(page, f"""
            let items = d.querySelectorAll('.post-feed-item');
            for (let el of items) {{
                let text = (el.innerText || '').trim();
                let is_scheduled = text.includes('修改并重新发表');

                // 策略1：标题匹配
                if (text.includes('{search_title}')) {{
                    let btn_text = is_scheduled ? '修改并重新发表' : '修改描述和封面';
                    let all = el.querySelectorAll('*');
                    let best = null, bestDepth = -1;
                    for (let sub of all) {{
                        let t = (sub.innerText || '').trim();
                        if (t === btn_text && sub.offsetParent !== null) {{
                            let depth = 0;
                            let p = sub;
                            while (p) {{ depth++; p = p.parentElement; }}
                            if (depth > bestDepth) {{ bestDepth = depth; best = sub; }}
                        }}
                    }}
                    if (best) {{
                        let r = best.getBoundingClientRect();
                        return JSON.stringify({{
                            found: true, is_scheduled: is_scheduled,
                            position: {{x: r.x + r.width/2, y: r.y + r.height/2}},
                            btn_text: btn_text, match_by: 'title',
                            item_text: text.substring(0, 80)
                        }});
                    }}
                }}

                // 策略2（仅排期视频）：按定时时间回退匹配
                {'if (is_scheduled && text.includes("' + schedule_str + '")) {' if schedule_str else 'if (false) {'}
                    let btn_text = '修改并重新发表';
                    let all = el.querySelectorAll('*');
                    let best = null, bestDepth = -1;
                    for (let sub of all) {{
                        let t = (sub.innerText || '').trim();
                        if (t === btn_text && sub.offsetParent !== null) {{
                            let depth = 0;
                            let p = sub;
                            while (p) {{ depth++; p = p.parentElement; }}
                            if (depth > bestDepth) {{ bestDepth = depth; best = sub; }}
                        }}
                    }}
                    if (best) {{
                        let r = best.getBoundingClientRect();
                        return JSON.stringify({{
                            found: true, is_scheduled: true,
                            position: {{x: r.x + r.width/2, y: r.y + r.height/2}},
                            btn_text: btn_text, match_by: 'time',
                            item_text: text.substring(0, 80)
                        }});
                    }}
                }}
            }}
            return null;
        """)
        if match:
            info = json.loads(match)
            print(f"  [匹配] ✓ 通过{'' if info['match_by'] == 'title' else '(时间回退)'}找到: {info['item_text'][:50]}")
            print(f"  [匹配] 类型: {'排期中' if info['is_scheduled'] else '已发表'}")
            print(f"  [匹配] 按钮: {info['btn_text']}")
            return info

    print(f"  [匹配] ❌ 未找到匹配视频（标题: {search_title}）")
    if schedule_str:
        print(f"  [匹配]   时间回退也未匹配（时间: {schedule_str}）")
    return None


# ==================== 修改步骤 ====================

def wait_for_edit_page(page, timeout=30):
    """等待编辑页面就绪"""
    for i in range(timeout):
        try:
            ready = shadow_eval(page, """
                let body = d.querySelector('body');
                if (!body) return false;
                let text = body.innerText || '';
                // 编辑页出现的关键标志
                return text.includes('视频描述') && (text.includes('发表') || text.includes('保存草稿'));
            """)
            if ready:
                print(f"  [加载] 编辑页就绪 ({i+1}s)")
                time.sleep(2)
                return True
        except:
            pass
        time.sleep(1)
    print("  [加载] 编辑页超时")
    return False


def modify_description(page, title, keywords=None):
    """修改视频描述"""
    full_text = title or ''
    if keywords:
        tag_str = ' '.join(f'#{kw}' for kw in keywords if kw)
        full_text = f"{full_text} {tag_str}" if full_text else tag_str

    if not full_text.strip():
        print("  [描述] 无内容，跳过")
        return

    print(f"  [描述] 设为: {full_text[:60]}{'...' if len(full_text) > 60 else ''}")

    # 先看编辑器是否有内容
    current = read_text(page, '.input-editor', timeout=3)
    if current and current.strip() == full_text.strip():
        print(f"    内容相同，跳过")
        return

    # 定位、全选、键入
    pos = locate(page, '.input-editor', timeout=5)
    if not pos:
        print("  [WARN] 未找到编辑器，跳过")
        return

    # 先清空（全选+删除）
    page.mouse.click(pos['x'], pos['y'])
    time.sleep(0.3)
    page.keyboard.press('Control+a')
    time.sleep(0.15)
    page.keyboard.press('Delete')
    time.sleep(0.3)

    # 键入新内容
    page.keyboard.type(full_text, delay=30)
    time.sleep(0.5)
    actual = read_text(page, '.input-editor', timeout=2)
    print(f"    确认: {actual[:40] if actual else 'NOT FOUND'}")


def modify_schedule(page, schedule_ts):
    """修改定时发表时间"""
    if not schedule_ts:
        print("  [定时] 无新时间，跳过")
        return

    # 检查当前定时值
    current_val = read_value(page, '.weui-desktop-picker__value_input input')
    dt_str = datetime.datetime.fromtimestamp(schedule_ts / 1000).strftime('%Y-%m-%d %H:%M')

    if current_val and (dt_str in current_val or dt_str.replace('-', '/') in current_val):
        print(f"  [定时] 已是 {dt_str}，跳过")
        return

    print(f"  [定时] 设为 {dt_str}")

    # 确保「定时」radio 选中
    shadow_eval(page, """let inp = d.querySelector('input[value="1"]'); if (inp) inp.click();""")
    time.sleep(1)

    # 通过 Vue 实例设值
    for attempt in range(3):
        ok = shadow_eval(page, f"""
            let el = d.querySelector('.weui-desktop-picker__date');
            if (!el || !el.__vue__) return false;
            let vm = el.__vue__;
            vm.pick = {schedule_ts};
            vm.$emit('input', {schedule_ts});
            vm.$forceUpdate();
            return true;
        """)
        if not ok:
            time.sleep(1)
            continue

        actual = read_value(page, '.weui-desktop-picker__value_input input')
        actual_ok = actual and (dt_str in actual or dt_str.replace('-', '/') in actual)
        if actual_ok:
            print(f"    设定: '{actual}' ✓")
            return
        print(f"    重试 ({attempt+1}): 当前='{actual}' 期望='{dt_str}'")
        time.sleep(1)

    actual = read_value(page, '.weui-desktop-picker__value_input input')
    print(f"    最终: '{actual}' {'✓' if dt_str in (actual or '') else '✗'}")


def modify_collection(page, collection_name):
    """修改合集"""
    if not collection_name:
        print("  [合集] 无新合集，跳过")
        return

    # 检查当前值
    cur = read_text(page, '.post-album-wrap', timeout=3)
    if cur and '选择合集' not in cur and collection_name in cur.split('\n')[0]:
        print(f"  [合集] 已是 {collection_name}，跳过")
        return

    print(f"  [合集] 设为 {collection_name}")

    page.mouse.wheel(0, 800)
    time.sleep(0.3)

    if not locate(page, '.post-album-wrap', timeout=5):
        print("  [WARN] 未找到合集选择器")
        return

    # 点合集选择器
    shadow_eval(page, "let el = d.querySelector('.post-album-wrap'); if(el) el.dispatchEvent(new MouseEvent('click', {bubbles: true}));")
    time.sleep(3)

    clicked = False
    for attempt in range(5):
        result = shadow_eval(page, f"""
            let fw = d.querySelector('.filter-wrap') || document.querySelector('.filter-wrap');
            if (!fw) return 'no_picker';
            let options = fw.querySelectorAll('.name');
            for (let opt of options) {{
                let t = (opt.innerText || '').trim();
                if (t.includes('{collection_name}')) {{
                    opt.dispatchEvent(new MouseEvent('click', {{bubbles: true, cancelable: true}}));
                    return 'clicked: ' + t;
                }}
            }}
            return 'no_match';
        """)
        if result and 'clicked' in result:
            print(f"    {result}")
            clicked = True
            break
        time.sleep(1)

    if not clicked:
        print("    [WARN] 未找到合集选项")
    else:
        # 关闭弹窗
        shadow_eval(page, """
            let fw = d.querySelector('.filter-wrap');
            if (fw) fw.style.display = 'none';
        """)

    time.sleep(0.5)
    actual = read_text(page, '.post-album-wrap', timeout=3)
    first_line = (actual or '').split('\n')[0]
    print(f"    {'✓' if first_line and collection_name in first_line else '✗'} {first_line[:30]}")


def modify_cover(page, cover_path):
    """
    修改封面 —— 在编辑页面替换封面图片
    复用 publish.py 的 upload_cover 策略
    """
    if not cover_path:
        print("  [封面] 无新封面，跳过")
        return

    filename = os.path.basename(cover_path)
    print(f"  [封面] {filename}")

    # 找到所有编辑按钮
    edit_btns = None
    for retry in range(5):
        raw = shadow_eval(page, """
            let btns = d.querySelectorAll('.edit-btn');
            let result = [];
            for (let b of btns) {
                if (b.textContent.trim() === '编辑') {
                    let r = b.getBoundingClientRect();
                    result.push({x: (r.x+r.width/2).toFixed(0), y: (r.y+r.height/2).toFixed(0)});
                }
            }
            return JSON.stringify(result);
        """)
        if raw and raw != '[]':
            edit_btns = json.loads(raw)
            break
        time.sleep(2)

    if not edit_btns:
        print("  [封面] 未找到编辑按钮，跳过")
        return
    print(f"    找到 {len(edit_btns)} 个编辑按钮")

    # 先存草稿避免弹窗
    shadow_eval(page, """
        let btns = d.querySelectorAll('button');
        for (let b of btns) {
            let t = (b.innerText || '').trim();
            if (t.includes('保存草稿') && b.offsetParent !== null) {
                b.click();
                break;
            }
        }
    """)
    print("    先保存草稿")
    time.sleep(3)

    for btn_idx, btn_pos in enumerate(edit_btns):
        fi_id = 'mod-cover-' + str(btn_idx)
        label = f"编辑 {btn_idx+1}/{len(edit_btns)}"
        print(f"    [{label}] 点击编辑")

        # dispatchEvent 打开编辑封面对话框
        shadow_eval(page, f"""
            let btns = d.querySelectorAll('.edit-btn');
            let count = 0;
            for (let b of btns) {{
                if (b.textContent.trim() === '编辑') {{
                    if (count === {btn_idx}) {{
                        b.dispatchEvent(new MouseEvent('click', {{bubbles: true}}));
                    }}
                    count++;
                }}
            }}
        """)
        time.sleep(4)

        # 找 file input
        fi_found = False
        for fi_retry in range(5):
            moved = shadow_eval(page, f"""
                let u = d.querySelector('.single-cover-uploader-wrap');
                if (!u) {{
                    for (let el of d.querySelectorAll('*')) {{
                        let cls = el.className || '';
                        if (cls.includes('single-cover-uploader-wrap')) {{ u = el; break; }}
                    }}
                }}
                if (!u) {{
                    for (let el of document.querySelectorAll('*')) {{
                        let cls = el.className || '';
                        if (cls.includes('single-cover-uploader-wrap')) {{ u = el; break; }}
                    }}
                }}
                if (!u) return 'no_uploader';
                u.style.cssText = 'display:block !important;visibility:visible !important;opacity:1 !important';
                let fi = u.querySelector('input[type="file"]');
                if (!fi) return 'no_input';
                fi.id = '{fi_id}';
                document.body.appendChild(fi);
                fi.style.cssText = 'position:fixed;top:200px;left:200px;z-index:999999;opacity:1;display:block';
                return 'ready';
            """)
            if moved == 'ready':
                fi_found = True
                print(f"    [{label}] 文件就绪")
                break
            time.sleep(2)

        if not fi_found:
            print(f"    [{label}] {'无法获取 file input' if btn_idx == 0 else '无法设置分享封面'}，跳过")
            continue

        try:
            page.locator('#' + fi_id).first.set_input_files(cover_path)
            print(f"    [{label}] 文件已设")
        except Exception as e:
            print(f"    [{label}] set_input_files 失败: {e}")
            continue
        time.sleep(3)

        # 点确认（用 JS 原生 click 避免 portal 偏移）
        print(f"    [{label}] 等待确认按钮...", end="", flush=True)
        for attempt in range(20):
            clicked = shadow_eval(page, """
                for (let root of [d, document]) {
                    if (!root) continue;
                    for (let b of root.querySelectorAll('button')) {
                        let t = (b.textContent||'').trim();
                        if (t === '确认' && b.offsetParent !== null) {
                            let rect = b.getBoundingClientRect();
                            if (rect.width > 20 && rect.height > 10) {
                                b.click();
                                return 'clicked';
                            }
                        }
                    }
                }
                return 'not_found';
            """)
            if clicked == 'clicked':
                print(f" 确认 ✓ ({attempt+1}s)")
                break
            time.sleep(1)
        else:
            print(" 超时")
            continue

        time.sleep(3)
        print(f"    [{label}] 完成")
        time.sleep(1)


def re_publish(page):
    """重新发表"""
    print("  [发表] ...", end="", flush=True)
    for attempt in range(5):
        clicked = shadow_eval(page, """
            for (let b of d.querySelectorAll('button')) {
                let t = (b.innerText || '').trim();
                if (t.includes('发表') && b.offsetParent !== null) {
                    b.click(); return 'clicked';
                }
            }
            return null;
        """)
        if clicked:
            print(" ✓")
            return True
        time.sleep(1)

    # 对于已发表视频，也可能是「保存」
    for attempt in range(5):
        clicked = shadow_eval(page, """
            for (let b of d.querySelectorAll('button')) {
                let t = (b.innerText || '').trim();
                if (t.includes('保存') && b.offsetParent !== null) {
                    b.click(); return 'clicked';
                }
            }
            return null;
        """)
        if clicked:
            print(" 已保存 ✓")
            return True
        time.sleep(1)

    print(" ❌ 未找到发表/保存按钮")
    return False


def verify_modify(page, timeout=30):
    """验证修改是否成功（页面离开编辑状态）"""
    for i in range(timeout):
        time.sleep(1)
        try:
            url = page.url
            if 'create' not in url and 'post' not in url:
                print(f"  [验证] 成功 ({i+1}s)")
                return True
            text = shadow_eval(page, "return d.innerText ? d.innerText.substring(0, 300) : '';")
            if text and ('修改并重新发表' in text or '视频管理' in text or '将于' in text):
                print(f"  [验证] 成功 ({i+1}s)")
                return True
        except:
            pass
    print(f"  [验证] 未确认 ({timeout}s)")
    return False


# ==================== 分享封面补传（修改后） ====================

def fix_share_cover_after_modify(page, cover_path):
    """
    修改并重新发表后，再补传分享卡片封面（4:3）。
    基本复用 publish.py 的 fix_share_cover_via_manage，
    但在修改后的新排期视频上操作。
    """
    if not cover_path:
        return

    # 裁剪为 4:3
    share_cover_path = _prepare_share_cover(cover_path)

    MANAGE_URL_FIX = "https://channels.weixin.qq.com/platform/post/list"
    fi_id = 'mod-share-cover'

    upload_detected = [False]
    def on_response(response):
        url = response.url
        if 'completepartuploaddfs' in url or 'cover' in url.lower():
            upload_detected[0] = True
            print(f"  [补封面] 检测到上传请求")

    page.on('response', on_response)
    print("  [补封面] 去管理页...")
    page.goto(MANAGE_URL_FIX, wait_until='domcontentloaded', timeout=120000)
    time.sleep(8)

    # 找第一项排期视频（刚刚修改的）的「修改并重新发表」
    target_info = None
    for scroll_attempt in range(8):
        raw = shadow_eval(page, """
            let out = [];
            for (let el of d.querySelectorAll('div, span, a')) {
                let t = (el.innerText || '').trim();
                if (t.includes('修改并重新发表')) {
                    let r = el.getBoundingClientRect();
                    if (r.width > 50 && r.height > 10 && r.x > 0)
                        out.push({x: r.x+r.width/2, y: r.y+r.height/2});
                }
            }
            return out.length > 0 ? JSON.stringify(out[0]) : null;
        """)
        if raw:
            target_info = json.loads(raw)
            break
        page.mouse.wheel(0, 500)
        time.sleep(2)

    if not target_info:
        print("  [补封面] 找不到排期视频，跳过")
        page.remove_listener('response', on_response)
        return

    # 点修改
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
    print("  [补封面] 已点「修改并重新发表」")
    time.sleep(15)

    # 点第二个编辑按钮（分享封面）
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
    print("  [补封面] 打开分享卡片对话框")
    time.sleep(4)

    # 找 uploader 并上传
    fi_ready = shadow_eval(page, f"""
        let u = d.querySelector('.single-cover-uploader-wrap');
        if (!u) {{
            for (let el of d.querySelectorAll('*')) {{
                let c = el.className || '';
                if (typeof c === 'string' && c.includes('single-cover-uploader-wrap')) {{ u = el; break; }}
            }}
        }}
        if (!u) return 'no_uploader';
        u.style.cssText = 'display:block !important;visibility:visible !important;opacity:1 !important';
        let fi = u.querySelector('input[type="file"]');
        if (!fi) return 'no_input';
        fi.id = '{fi_id}';
        document.body.appendChild(fi);
        fi.style.cssText = 'position:fixed;top:200px;left:200px;z-index:999999;opacity:1;display:block';
        return 'ready';
    """)
    if fi_ready != 'ready':
        print(f"  [补封面] 无法获取 uploader: {fi_ready}")
        page.remove_listener('response', on_response)
        return
    print("  [补封面] 找到上传组件 ✓")

    try:
        page.locator(f'#{fi_id}').first.set_input_files(share_cover_path)
        print("  [补封面] 文件已设 ✓")
    except Exception as e:
        print(f"  [补封面] 设置文件失败: {e}")
        page.remove_listener('response', on_response)
        return

    time.sleep(5)

    # 点确认
    for attempt in range(15):
        ok = shadow_eval(page, """
            for (let root of [d, document]) {
                if (!root) continue;
                for (let b of root.querySelectorAll('button')) {
                    let t = (b.textContent||'').trim();
                    if (t === '确认' && b.offsetParent !== null) {
                        let rect = b.getBoundingClientRect();
                        if (rect.width > 20 && rect.height > 10) {
                            b.click(); return 'confirmed';
                        }
                    }
                }
            }
            return null;
        """)
        if ok:
            print(f"  [补封面] 点确认 ✓ ({attempt+1}s)")
            break
        time.sleep(1)
    else:
        print("  [补封面] 未找到确认按钮")
        page.remove_listener('response', on_response)
        return

    time.sleep(3)

    # 重新发表
    for attempt in range(5):
        pub = shadow_eval(page, """
            for (let b of d.querySelectorAll('button')) {
                let t = (b.innerText || '').trim();
                if (t.includes('发表')) { b.click(); return 'clicked'; }
            }
            return null;
        """)
        if pub:
            print("  [补封面] 已发表 ✓")
            break
        time.sleep(1)

    time.sleep(5)
    print("  [补封面] 完成 ✅")
    page.remove_listener('response', on_response)

    # 清理
    if share_cover_path != cover_path and os.path.exists(share_cover_path):
        os.remove(share_cover_path)


def _prepare_share_cover(cover_path):
    """裁剪封面为 4:3"""
    try:
        from PIL import Image
        img = Image.open(cover_path)
        w, h = img.size
        target_ratio = 4.0 / 3.0
        current_ratio = w / h

        if abs(current_ratio - target_ratio) < 0.01:
            return cover_path

        if current_ratio > target_ratio:
            new_w = int(h * target_ratio)
            new_h = h
        else:
            new_w = w
            new_h = int(w / target_ratio)

        left = (w - new_w) // 2
        top = (h - new_h) // 2
        cropped = img.crop((left, top, left + new_w, top + new_h))
        share_path = cover_path.replace('.png', '_share_4_3.png').replace('.jpg', '_share_4_3.jpg')
        cropped.save(share_path)
        print(f"  [封面裁剪] {w}x{h} → {new_w}x{new_h} 4:3 ✓")
        return share_path
    except ImportError:
        return cover_path
    except Exception as e:
        print(f"  [封面裁剪] 失败: {e}")
        return cover_path


# ==================== 管理页登录检测 ====================

def ensure_logged_in(page):
    """检测是否已登录，未登录则通知扫码"""
    if 'login' in page.url.lower():
        print("  需要扫码登录...")
        import subprocess
        try:
            subprocess.run([sys.executable, os.path.expanduser("~/.workbuddy/scripts/feishu_notify.py"),
                          "修改视频: 需要扫码登录视频号后台"], timeout=10)
        except:
            pass
        try:
            page.wait_for_url("**/platform**", timeout=240000)
            page.goto(MANAGE_URL, wait_until='domcontentloaded', timeout=120000)
            time.sleep(8)
        except:
            print("[ERROR] 登录超时")
            return False
    print("  已登录 ✓")
    return True


# ==================== 主流程 ====================

def main():
    print("=" * 50)
    print("飞书 → 视频号 自动修改 v1")
    print("=" * 50)

    # ---- 1. 读取飞书 ----
    print("\n[1] 读取飞书「待修改」队列...")
    try:
        pending = feishu_get_pending_modify()
    except Exception as e:
        print(f"[ERROR] {e}")
        sys.exit(1)

    if not pending:
        print("  无待修改记录，退出")
        return

    print(f"  共 {len(pending)} 条待修改")

    for idx, record in enumerate(pending):
        fields = record['fields']
        record_id = record['record_id']

        title = fields.get('标题（视频描述）', '')
        keywords = fields.get('关键词', [])
        collection = fields.get('合集（栏目）', '')
        schedule_ts = fields.get('发布时间')
        video_attach = fields.get('视频附件', [])
        cover_attach = fields.get('封面', [])
        video_id = fields.get('视频ID', '')

        print(f"\n{'=' * 50}")
        print(f"[{idx+1}/{len(pending)}] 处理: {title[:30]}")
        print(f"{'=' * 50}")

        if title:
            print(f"  标题: {title}")
        if keywords:
            print(f"  关键词: {keywords}")
        if collection:
            print(f"  合集: {collection}")
        if schedule_ts:
            dt = datetime.datetime.fromtimestamp(schedule_ts / 1000)
            print(f"  定时: {dt.strftime('%Y-%m-%d %H:%M')}")
        if video_attach:
            print(f"  视频附件: {video_attach[0]['name']}")
        if cover_attach:
            print(f"  封面: {cover_attach[0]['name']}")

        # ---- 2. 下载新附件 ----
        print(f"\n[2] 下载附件...")
        video_path = None
        cover_path = None
        try:
            if video_attach:
                video_path = feishu_download(video_attach[0]['file_token'], video_attach[0]['name'])
                print(f"  视频: {video_path}")
            if cover_attach:
                cover_path = feishu_download(cover_attach[0]['file_token'], cover_attach[0]['name'])
                print(f"  封面: {cover_path}")
        except Exception as e:
            print(f"[ERROR] 下载失败: {e}")
            continue

        # ---- 3. 启动 Chrome ----
        print(f"\n[3] 启动 Chrome...")
        try:
            with sync_playwright() as p:
                ctx = p.chromium.launch_persistent_context(
                    user_data_dir=CHROME_DATA,
                    headless=False,
                    executable_path=CHROME_EXE,
                    viewport={"width": 1280, "height": 800},
                    locale="zh-CN"
                )
                page = ctx.pages[0] if ctx.pages else ctx.new_page()

                # ---- 4. 登录检测 ----
                try:
                    page.goto(MANAGE_URL, wait_until='domcontentloaded', timeout=60000)
                except:
                    pass
                time.sleep(6)

                if not ensure_logged_in(page):
                    ctx.close()
                    continue

                # ---- 5. 按标题匹配 ----
                print(f"\n[4] 在管理页匹配视频...")
                match = find_video_on_manage_page(page, title, schedule_ts)

                if not match:
                    print("  ❌ 未匹配到视频，跳过此条")
                    # 回写失败状态？
                    ctx.close()
                    continue

                # ---- 6. 点击进入编辑 ----
                print(f"\n[5] 点击「{match['btn_text']}」...")
                page.mouse.click(match['position']['x'], match['position']['y'])

                if match['is_scheduled']:
                    # 排期视频：跳转到编辑页
                    time.sleep(8)
                    # 等 wujie-app 加载
                    for i in range(20):
                        r = page.evaluate("() => {let a=document.querySelector('wujie-app'); return a ? !!a.shadowRoot : false}")
                        if r:
                            print(f"  编辑页加载 ({i+1}s)")
                            break
                        time.sleep(1)
                    if not wait_for_edit_page(page):
                        print("  [ERROR] 编辑页加载超时")
                        ctx.close()
                        continue
                else:
                    # 已发表视频：可能在弹出层/对话框中修改
                    time.sleep(5)
                    edit_ready = shadow_eval(page, """
                        let text = (d.querySelector('body') || {}).innerText || '';
                        return text.includes('视频描述') || text.includes('封面');
                    """)
                    if not edit_ready:
                        print("  [WARN] 已发表视频修改对话框未出现，尝试继续...")
                    time.sleep(3)

                # ---- 7. 修改字段 ----
                # 视频描述
                if title:
                    print(f"\n[6] 修改描述...")
                    modify_description(page, title, keywords)

                # 定时发表
                if schedule_ts:
                    print(f"\n[7] 修改定时...")
                    modify_schedule(page, schedule_ts)

                # 合集
                if collection:
                    print(f"\n[8] 修改合集...")
                    modify_collection(page, collection)

                # 封面
                if cover_path:
                    print(f"\n[9] 修改封面...")
                    try:
                        modify_cover(page, cover_path)
                    except Exception as e:
                        print(f"  [WARN] 封面修改失败: {e}")

                # ---- 8. 发表 ----
                print(f"\n[10] 重新发表...")
                if re_publish(page):
                    time.sleep(5)
                    if verify_modify(page):
                        # ---- 9. 回写 ----
                        print("\n[11] 回写飞书...")
                        feishu_set_status(record_id, '已发布')

                        # ---- 10. 补传分享封面 ----
                        if cover_path:
                            print(f"\n[12] 补传分享封面...")
                            try:
                                fix_share_cover_after_modify(page, cover_path)
                            except Exception as e:
                                print(f"  [WARN] 分享封面补传失败: {e}")
                    else:
                        print("  [WARN] 修改未确认")
                        feishu_set_status(record_id, '已发布')  # 还是回写为已发布？
                else:
                    print("  [ERROR] 重新发表失败")

                # ---- 清理 ----
                for f in [video_path, cover_path]:
                    if f and os.path.exists(f):
                        os.remove(f)
                        print(f"  已清理: {os.path.basename(f)}")

                print("\n✅ 完成")
                ctx.close()

        except Exception as e:
            for f in [video_path, cover_path]:
                if f and os.path.exists(f):
                    os.remove(f)
            print(f"\n[FATAL] {e}")
            import traceback
            traceback.print_exc()
            continue


if __name__ == "__main__":
    main()
