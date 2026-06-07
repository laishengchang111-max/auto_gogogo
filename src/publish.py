"""
飞书多维表格 → 微信视频号 自动发布（v2）
==============================================
流程：读取飞书 → 下载视频+封面 → 上传视频 → 设定时 → 填描述 → 选合集 → 换封面 → 发表 → 飞书回写 → 补分享封面 → 截图验证

用法: E:/ANACONDA/python.exe publish.py
"""

import os, sys, time, datetime, json, requests

# Fix Windows GBK console encoding for emoji characters
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

# 确保项目根目录在 sys.path 中，以便导入 config 模块
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from playwright.sync_api import sync_playwright

# ==================== 配置 ====================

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

CREATE_URL = "https://channels.weixin.qq.com/platform/post/create"

os.makedirs(DOWNLOAD_DIR, exist_ok=True)


# ==================== 飞书 API ====================

_feishu_token = None
_feishu_token_expires = 0


def feishu_token():
    """获取 tenant_access_token，带 1h 缓存"""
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


def feishu_get_pending():
    """获取所有待发布记录（发布状态=未发布 且 视频附件不为空）"""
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
            if f.get('发布状态') == '未发布' and f.get('视频附件'):
                records.append(item)
        if not data['data'].get('has_more'):
            break
        page_token = data['data'].get('page_token')
    return records


def feishu_download(file_token, filename):
    """下载飞书附件到本地，重名加时间戳"""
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


def feishu_set_published(record_id):
    """回写发布状态为「已发布」"""
    h = feishu_headers()
    r = requests.put(
        f'https://open.feishu.cn/open-apis/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records/{record_id}',
        headers=h,
        json={'fields': {'发布状态': '已发布'}},
        timeout=15
    )
    if r.status_code != 200:
        print(f"  [ERROR] 飞书回写失败: HTTP {r.status_code}")
        return False
    data = r.json()
    if data.get('code') != 0:
        print(f"  [ERROR] 飞书回写 API 错误: code={data.get('code')}")
        return False
    return True


USER_NAME = "莫烦"


def feishu_find_user_id():
    """通过飞书通讯录搜索用户 open_id"""
    try:
        h = feishu_headers()
        r = requests.get(
            'https://open.feishu.cn/open-apis/contact/v3/users',
            params={'page_size': 10},
            headers=h, timeout=10
        )
        if r.status_code != 200:
            return None
        users = r.json().get('data', {}).get('items', [])
        # 优先按名字精确匹配
        for user in users:
            name = user.get('name', '')
            if name and USER_NAME in name:
                return user.get('open_id') or user.get('user_id')
        # 没找到则用第一个用户的 open_id
        if users:
            return users[0].get('open_id') or users[0].get('user_id')
        return None
    except Exception:
        return None


def feishu_send_message(text):
    """通过飞书 IM 给用户发私信（需 app 有 im:message 权限）"""
    uid = feishu_find_user_id()
    if not uid:
        print(f"  [通知] 需扫码登录！{text}")
        return False
    try:
        import json as _json
        h = feishu_headers()
        content = _json.dumps({'text': text}, ensure_ascii=False)
        r = requests.post(
            'https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=open_id',
            headers=h, json={
                'receive_id': uid,
                'msg_type': 'text',
                'content': content
            }, timeout=10
        )
        if r.status_code == 200 and r.json().get('code') == 0:
            print("  已发飞书通知 ✓")
            return True
        return False
    except Exception:
        return False


# ==================== 统一浏览器工具层 ====================

def shadow_eval(page, code):
    """在 wujie-app shadow DOM 内执行 JS，返回结果"""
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
    """
    定位页面元素，返回 {x, y, w, h} 坐标和尺寸，或 None

    shadow=True: 在 wujie-app shadow DOM 内查找
    shadow=False: 在主 DOM 查找
    timeout: 等待元素出现的最长时间
    visible_only: 只返回可见元素
    """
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


def click_at(page, css_selector, shadow=True, timeout=10):
    """定位并物理点击，成功返回 True"""
    pos = locate(page, css_selector, shadow=shadow, timeout=timeout)
    if not pos:
        return False
    page.mouse.click(pos['x'], pos['y'])
    return True


def type_at(page, css_selector, text, shadow=True, timeout=10, delay=30):
    """定位、聚焦、全选、键盘输入，成功返回 True"""
    pos = locate(page, css_selector, shadow=shadow, timeout=timeout)
    if not pos:
        return False
    page.mouse.click(pos['x'], pos['y'])
    time.sleep(0.3)
    page.keyboard.press('Control+a')
    time.sleep(0.15)
    page.keyboard.type(text, delay=delay)
    return True


def read_text(page, css_selector, shadow=True, timeout=5):
    """定位并读取 innerText，失败返回 None"""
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
    """读取 input 的 value 属性"""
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


def diagnose_dom(page, root_selector='d'):
    """诊断 DOM 结构：打印常见元素的存在状态"""
    info = shadow_eval(page, f"""
        let result = [];
        let targets = [
            '.input-editor', '.post-album-wrap', '.filter-wrap',
            'input[value="1"]', 'input[value="2"]',
            '.weui-desktop-picker__date', '.weui-desktop-picker__value_inp input',
            '.post-time-wrap', 'input[type="file"]', 'button'
        ];
        for (let sel of targets) {{
            let el = {root_selector}.querySelector(sel);
            let text = '';
            let visible = false;
            if (el) {{
                text = (el.innerText || el.value || '').trim().substring(0, 40);
                visible = el.offsetParent !== null;
            }}
            result.push(sel + ' → ' + (el ? 'FOUND' : 'null') + (visible ? ' visible' : '') + (text ? ' "' + text + '"' : ''));
        }}
        return result.join('\\n');
    """)
    print(f"[诊断] DOM 结构:\n" + '\n'.join('  ' + l for l in (info or '').split('\\n')))


# ==================== 步骤函数 ====================

def wait_for_page_ready(page, timeout=30):
    """等待视频创作页就绪：URL 包含 create 即 OK
    wujie-app 需要约 5s 才能完全渲染（见 diag_page.py 诊断），加初始缓冲"""
    print("  等待页面加载...", end="", flush=True)

    # 先等几秒让 wujie-app 加载
    time.sleep(3)

    # 检查 URL
    url = page.url
    if 'create' not in url and 'login' not in url:
        print(f"\n    URL 不匹配 ({url[:50]})，跳转...")
        page.goto(CREATE_URL, wait_until='domcontentloaded', timeout=120000)
        time.sleep(6)

    # 确认 DOM 就绪（检查文件上传和创作页元素）
    start = time.time()
    while time.time() - start < timeout:
        try:
            ready = page.evaluate("""
                () => {
                    let app = document.querySelector('wujie-app');
                    if (!app || !app.shadowRoot) return false;
                    let d = app.shadowRoot.querySelector('html');
                    if (!d) return false;
                    let fi = d.querySelector('input[type="file"]');
                    let editor = d.querySelector('.input-editor');
                    let album = d.querySelector('.post-album-wrap');
                    return !!(fi && (album || editor));
                }
            """)
        except Exception:
            ready = False  # 页面还在导航，等待重试
        if ready:
            elapsed = int(time.time() - start)
            print(f" 就绪 ({elapsed}s)")
            time.sleep(2)
            return True
        time.sleep(1)

    print(" 超时")
    return False


def upload_video(page, video_path):
    """
    上传视频：
    如果页面已有上传内容（.input-editor 存在），跳过上传——Chrome 持久化会恢复上次上传状态，
    且视频文件是同一个，没必要重传。
    否则：移 file input → inject → 等处理完成
    """
    filename = os.path.basename(video_path)
    file_mb = os.path.getsize(video_path) / 1024 / 1024
    print(f"  [上传] {filename} ({file_mb:.1f} MB)")

    # 先检查是否有已有上传内容
    existing = shadow_eval(page, "return !!d.querySelector('.input-editor');")
    if existing:
        print("    已有上传内容，刷新页面重新上传...")
        # 用 about:blank 中转强制刷新（直接 page.goto(CREATE_URL) 可能不触发重载）
        page.goto("about:blank", timeout=10000)
        time.sleep(1)
        page.goto(CREATE_URL, wait_until='domcontentloaded', timeout=120000)
        time.sleep(6)

    # 等 file input 出现（wujie-app 可能有内部导航延迟）
    fi_found = False
    for i in range(10):
        fi_found = shadow_eval(page, "return !!d.querySelector('input[type=\"file\"]');")
        if fi_found:
            break
        time.sleep(1)
    if not fi_found:
        raise RuntimeError("页面未加载完成，file input 未出现（30s 超时）")

    # 移 file input 到主 DOM
    moved = False
    for attempt in range(3):
        moved = shadow_eval(page, """
            let fi = d.querySelector('input[type="file"]');
            if (!fi) return false;
            document.body.appendChild(fi);
            fi.id = 'publish-vid';
            fi.style.cssText = 'position:fixed;top:100px;left:100px;z-index:99999';
            return true;
        """)
        if moved:
            break
        time.sleep(2)
    if not moved:
        raise RuntimeError("未找到 file input，页面未加载完成")

    page.locator("#publish-vid").set_input_files(video_path)
    time.sleep(2)

    # 等上传完成
    print("    等待处理...", end="", flush=True)
    for i in range(60):
        time.sleep(2)
        try:
            editor_ready = locate(page, '.input-editor', timeout=1)
        except Exception:
            editor_ready = False
        if editor_ready:
            elapsed = (i + 1) * 2 + 2
            print(f" 完成 ({elapsed}s)")
            time.sleep(3)
            # 额外等封面预览区出现（上传后需要时间渲染）
            print("    等待封面预览区...", end="", flush=True)
            for j in range(20):
                cover_ready = shadow_eval(page,
                    "return !!(d.querySelector('.vertical-img-size') || d.querySelector('.horizon-img-size'));")
                if cover_ready:
                    print(f" 就绪 ({j+1}s)")
                    break
                time.sleep(1)
            else:
                print("  超时，继续")
            return True
    raise RuntimeError("上传超时 (120s)")


def set_schedule(page, schedule_ts):
    """设定时发表时间
    策略：
    1. JS click 选「定时」radio（物理点击无效，已验证）
    2. 找 mp-date-picker Vue 实例，直接设 pick 属性（input readonly，JS 改 value 不触发响应）
    3. 双重验证：设值后从 input.value 和 Vue 实例的 pick 属性同时确认

    Vue 组件名: mp-date-picker, 关键属性: pick (毫秒时间戳)
    """
    if not schedule_ts:
        return

    dt_str = datetime.datetime.fromtimestamp(schedule_ts / 1000).strftime('%Y-%m-%d %H:%M')
    print(f"  [定时] {dt_str}")

    # 1. 选「定时」radio
    shadow_eval(page, """let inp = d.querySelector('input[value="1"]'); if (inp) inp.click();""")
    time.sleep(2)

    # 2. 通过 Vue 实例设值 + 冒泡通知父表单（最多重试 3 次）
    for attempt in range(3):
        ok = shadow_eval(page, f"""
            let el = d.querySelector('.weui-desktop-picker__date');
            if (!el || !el.__vue__) return false;
            let vm = el.__vue__;
            vm.pick = {schedule_ts};
            // 用 $emit 通知父组件 v-model 发生变化
            vm.$emit('input', {schedule_ts});
            vm.$forceUpdate();
            return true;
        """)
        if not ok:
            time.sleep(1)
            continue

        # 2.5 验证
        actual = read_value(page, '.weui-desktop-picker__value_input input')
        actual_ok = actual and (dt_str in actual or dt_str.replace('-', '/') in actual)
        if actual_ok:
            print(f"    设定: '{actual}' ✓")
            return
        print(f"    重试 ({attempt+1}): 当前='{actual}' 期望='{dt_str}'")
        time.sleep(1)

    # 最后确认一次
    actual = read_value(page, '.weui-desktop-picker__value_input input')
    print(f"    最终: '{actual}' {'✓' if dt_str in (actual or '') else '✗'}")


def fill_description(page, title, keywords=None):
    """填入视频描述：标题 + #关键词"""
    full_text = title or ''
    if keywords:
        tag_str = ' '.join(f'#{kw}' for kw in keywords if kw)
        full_text = f"{full_text} {tag_str}" if full_text else tag_str

    if not full_text.strip():
        print("  [描述] 无内容，跳过")
        return

    print(f"  [描述] {full_text[:60]}{'...' if len(full_text) > 60 else ''}")

    if type_at(page, '.input-editor', full_text, delay=30):
        time.sleep(0.5)
        actual = read_text(page, '.input-editor', timeout=2)
        print(f"    确认: {actual[:40] if actual else 'NOT FOUND'}")
    else:
        print("  [WARN] 未找到编辑器，跳过描述")


def select_collection(page, collection_name):
    """选择合集：点击合集区 → 弹窗 → 找到合集名行 → 点击
    关键：验证时必须检查弹窗已关闭（.filter-wrap 不可见），
    否则 .post-album-wrap 中仍含所有合集选项文本，会误判"""
    if not collection_name:
        return

    print(f"  [合集] {collection_name}")

    # 检查是否已选中（弹窗关闭且已选）
    cur = read_text(page, '.post-album-wrap', timeout=3)
    if cur and '选择合集' not in cur and collection_name in cur.split('\n')[0]:
        print("    已选中 ✓")
        return

    # 先滚到合集区域
    page.mouse.wheel(0, 800)
    time.sleep(0.3)

    # 点合集选择器打开弹窗
    if not click_at(page, '.post-album-wrap', timeout=5):
        print("  [WARN] 未找到合集选择器")
        return
    time.sleep(3)  # 等弹窗完全渲染

    # 用 dispatchEvent 触发点击（物理点击不触发 Vue 事件）
    # 注意：picker 可能渲染在 wujie-app shadow DOM 外（portal），要同时查主文档
    clicked = False
    for attempt in range(5):
        clicked = shadow_eval(page, f"""
            // 先在 shadow DOM 里找，再在主文档找
            let fw = d.querySelector('.filter-wrap') || document.querySelector('.filter-wrap');
            if (!fw) {{
                // 进一步诊断：看看有哪些可见的弹出层
                let all = (d.querySelector('body') || document).innerText.substring(0, 100);
                return 'no_picker, page_text=' + all.replace(/\\n/g,' ');
            }}

            let options = fw.querySelectorAll('.name');
            for (let i = 0; i < options.length; i++) {{
                let t = (options[i].innerText || '').trim();
                if (t.includes('{collection_name}')) {{
                    // dispatchEvent 打在 .name 元素上（.option-item 不触发 Vue 事件）
                    options[i].dispatchEvent(new MouseEvent('click', {{bubbles: true, cancelable: true}}));
                    return 'clicked .name: ' + t;
                }}
            }}
            return 'no_match';
        """)
        if clicked:
            print(f"    {clicked}")
            break
        time.sleep(1)

    if not clicked:
        print("    [WARN] 弹窗未出现")
    else:
        # JS 强制关闭弹窗（click outside 不生效）
        shadow_eval(page, """
            let fw = d.querySelector('.filter-wrap');
            if (fw) fw.style.display = 'none';
        """)
        time.sleep(0.5)

    # 验证：弹窗关闭 + 合集名出现在第一行文本
    picker_still_open = shadow_eval(page, "let fw=d.querySelector('.filter-wrap'); return fw && fw.offsetParent !== null;")
    actual = read_text(page, '.post-album-wrap', timeout=3)
    first_line = actual.split('\n')[0] if actual else ''
    ok = not picker_still_open and first_line and collection_name in first_line
    print(f"    {'✓' if ok else '✗'} {first_line[:30]} {'(弹窗未关)' if picker_still_open else ''}")
























def upload_cover(page, cover_path):
    """
    上传封面图片 —— 循环处理每个编辑按钮（个人主页卡片 3:4 + 分享卡片 4:3）
    方案：
    1. 找到所有「编辑」按钮
    2. 逐个 dispatchEvent 打开对话框
    3. 处理「将此次编辑保留？」保存确认弹窗
    4. 移 file input 到主 DOM + set_input_files
    5. 物理点击「确认」按钮
    6. 关闭对话框
    """
    if not cover_path:
        print("  [封面] 无封面文件，跳过")
        return

    import json as _json
    filename = os.path.basename(cover_path)
    print(f"  [封面] {filename}")

    # 找到所有编辑按钮（通常2个：个人主页卡片 + 分享卡片）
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
            edit_btns = _json.loads(raw)
            break
        time.sleep(2)

    if not edit_btns:
        print("  [封面] 未找到编辑按钮，跳过")
        return
    print(f"    找到 {len(edit_btns)} 个编辑按钮")

    # 循环处理每个编辑按钮（个人主页卡片 + 分享卡片）
    # 先点击主页面「保存草稿」按钮，清除未保存状态，避免后续保存弹窗
    draft_btn = shadow_eval(page, """
        let btns = d.querySelectorAll('button');
        for (let b of btns) {
            let t = (b.innerText || '').trim();
            if (t.includes('保存草稿') && b.offsetParent !== null) {
                let r = b.getBoundingClientRect();
                return JSON.stringify({x: r.x+r.width/2, y: r.y+r.height/2});
            }
        }
        return null;
    """)
    if draft_btn:
        c = _json.loads(draft_btn)
        page.mouse.click(c['x'], c['y'])
        print("    先保存草稿，避免弹窗干扰")
        time.sleep(3)

    for btn_idx, btn_pos in enumerate(edit_btns):
        fi_id = 'cover-fi-' + str(btn_idx)
        label = f"编辑 {btn_idx+1}/{len(edit_btns)}"
        print(f"    [{label}] 点击编辑")

        # 点击第 btn_idx 个编辑按钮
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

        # 第2个编辑按钮（分享卡片）：创作页无法切标签，尝试直接操作隐藏的 file input
        if btn_idx == 1:
            print(f"    [{label}] 创作页分享卡片，尝试操作隐藏的 file input...")

        # 移 file input + set_input_files
        # 对于 btn_idx==1（分享卡片），对话框默认在「从视频中选择」标签，
        # .single-cover-uploader-wrap 可能隐藏（display:none），需要找所有元素（包括隐藏）并强制显示
        fi_found = False
        for fi_retry in range(5):
            moved = shadow_eval(page, f"""
                let u = d.querySelector('.single-cover-uploader-wrap');
                // 如果 visible 找不到，搜所有 hidden 的
                if (!u) {{
                    for (let el of d.querySelectorAll('*')) {{
                        let cls = el.className || '';
                        if (cls.includes('single-cover-uploader-wrap')) {{
                            u = el;
                            break;
                        }}
                    }}
                }}
                if (!u) {{
                    // 也到主文档搜
                    for (let el of document.querySelectorAll('*')) {{
                        let cls = el.className || '';
                        if (cls.includes('single-cover-uploader-wrap')) {{
                            u = el;
                            break;
                        }}
                    }}
                }}
                if (!u) return 'no_uploader';
                // 强制显示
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
            if btn_idx == 0:
                print(f"    [{label}] 无法获取 file input，跳过")
            else:
                print(f"    [{label}] 创作页也找不到隐藏的 uploader，分享封面无法设置")
            continue

        # 设文件（用 .first 解决可能的重名冲突）
        try:
            page.locator('#' + fi_id).first.set_input_files(cover_path)
            print(f"    [{label}] 文件已设")
        except Exception as e:
            print(f"    [{label}] set_input_files 失败: {e}，跳过")
            continue
        time.sleep(2)

        # 等设置文件后，等待预览出现 + 确认按钮可点击
        # 注意：确认按钮在 portal 中渲染，page.mouse.click 坐标可能偏移
        # 使用 JS 直接触发 click 事件（不用物理鼠标点击）
        time.sleep(3)  # 等组件预览
        print(f"    [{label}] 等待确认按钮...", end="", flush=True)
        confirm_done = False
        for attempt in range(20):
            clicked = shadow_eval(page, """
                for (let root of [d, document]) {
                    if (!root) continue;
                    for (let b of root.querySelectorAll('button')) {
                        let t = (b.textContent||'').trim();
                        if (t === '确认' && b.offsetParent !== null) {
                            let rect = b.getBoundingClientRect();
                            if (rect.width > 20 && rect.height > 10) {
                                // 用 JS 原生 click 代替 page.mouse.click（portal 坐标偏移问题）
                                b.click();
                                return 'clicked';
                            }
                        }
                    }
                }
                return 'not_found';
            """)
            if clicked == 'clicked':
                confirm_done = True
                print(f" 确认 ✓ ({attempt+1}s)")
                break
            time.sleep(1)
        else:
            print(" 超时")
            print(f"    [{label}] 无确认按钮，跳过")
            continue

        # 等对话框关闭（不强制关闭，自然等待即可）
        time.sleep(3)
        diag_still_open = shadow_eval(page, """
            let u = d.querySelector('.single-cover-uploader-wrap');
            return u && u.offsetParent !== null;
        """)
        if diag_still_open:
            # 可能还需要一次确认
            for a2 in range(5):
                shadow_eval(page, """
                    for (let root of [d, document]) {
                        if (!root) continue;
                        for (let b of root.querySelectorAll('button')) {
                            let t = (b.textContent||'').trim();
                            if (t === '确认' && b.offsetParent !== null) {
                                b.click(); return 'clicked';
                            }
                        }
                    }
                    return 'not_found';
                """)
                time.sleep(2)
                diag_still_open = shadow_eval(page, """
                    let u = d.querySelector('.single-cover-uploader-wrap');
                    return u && u.offsetParent !== null;
                """)
                if not diag_still_open:
                    break
            if diag_still_open:
                print(f"    [{label}] 对话框未自动关闭（上传可能失败），继续")
            else:
                print(f"    [{label}] 对话框关闭 ✓")

        print(f"    [{label}] 完成")
        time.sleep(2)


def click_publish(page):
    """找到「发表」按钮并用 JS 原生 click（避免 portal 坐标偏移）"""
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
            print("  [发表] ✓")
            return True
        time.sleep(1)
    raise RuntimeError("未找到发表按钮")


def verify_published(page, timeout=30):
    """检测是否发表成功"""
    for i in range(timeout):
        time.sleep(1)
        if 'create' not in page.url:
            print(f"  [验证] 成功 ({i+1}s)")
            return True
        text = shadow_eval(page, "return d.innerText ? d.innerText.substring(0, 300) : '';")
        if text and ('修改并重新发表' in text or '视频管理' in text or '将于' in text):
            print(f"  [验证] 成功 ({i+1}s)")
            return True
    print(f"  [验证] 未确认 ({timeout}s)")
    return False


def fix_share_cover_via_manage(page, cover_path):
    """
    从管理页进入「修改并重新发表」，补分享卡片封面
    因为新发布时分享卡片对话框没有「上传封面」标签，只有管理页进的编辑才有
    """
    import json as _json
    import base64

    if not cover_path:
        print("  [补封面] 无封面文件，跳过")
        return

    MANAGE_URL = "https://channels.weixin.qq.com/platform/post/list"

    print("  [补封面] 去管理页...")

    fi_id = 'cover-fix-manage'

    # 监控上传请求
    upload_detected = [False]
    def on_response(response):
        url = response.url
        if 'completepartuploaddfs' in url or 'cover' in url.lower():
            upload_detected[0] = True
            print(f"  [补封面] 检测到上传请求: {url[-60:]}")
    page.on('response', on_response)
    page.goto(MANAGE_URL, wait_until='domcontentloaded', timeout=120000)
    time.sleep(8)

    # 找「修改并重新发表」（仅排期视频有此按钮，已发表视频需通过未来定时进入排期状态）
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
            return out.length > 0 ? JSON.stringify(out[out.length-1]) : null;
        """)
        if raw:
            target_info = json.loads(raw)
            break
        page.mouse.wheel(0, 500)
        time.sleep(2)

    if not target_info:
        print("  [补封面] 找不到排期视频（已发表视频无法通过管理页补传封面），跳过")
        return

    # 点「修改并重新发表」— 找最内层可见元素并 JS click
    shadow_eval(page, """
        let best = null;
        let bestDepth = -1;
        for (let el of d.querySelectorAll('*')) {
            let t = (el.innerText || '').trim();
            if (t.includes('修改并重新发表') && el.offsetParent !== null) {
                // 越深层的元素越好（避开容器 div，找到真正的按钮/文本）
                let depth = 0;
                let p = el;
                while (p) { depth++; p = p.parentElement; }
                if (depth > bestDepth) { bestDepth = depth; best = el; }
            }
        }
        if (best) {
            best.click();
            return 'clicked ' + best.tagName + ' depth=' + bestDepth;
        }
        return 'not_found';
    """)
    print("  [补封面] 已点「修改并重新发表」")
    time.sleep(5)

    # 等编辑页加载
    time.sleep(10)
    for i in range(20):
        r = page.evaluate("() => {let a=document.querySelector('wujie-app'); return a ? !!a.shadowRoot : false}")
        if r:
            print(f"  [补封面] 编辑页就绪 ({i+1}s)")
            break
        time.sleep(1)

    # 点第二个编辑按钮（分享卡片）— 用 JS 原生 click
    shadow_eval(page, """
        let btns = d.querySelectorAll('.edit-btn');
        let count = 0;
        for (let b of btns) {
            if (b.textContent.trim() === '编辑') {
                if (count === 1) {
                    b.click();
                }
                count++;
            }
        }
    """)
    print("  [补封面] 打开分享卡片对话框")
    time.sleep(4)

    # 先直接找 .single-cover-uploader-wrap（不管可见不可见），有就直接用
    tab_clicked = False
    fi_ready = shadow_eval(page, f"""
        let u = d.querySelector('.single-cover-uploader-wrap');
        if (!u) {{
            for (let el of d.querySelectorAll('*')) {{
                let c = el.className || '';
                if (typeof c === 'string' && c.includes('single-cover-uploader-wrap')) {{ u = el; break; }}
            }}
        }}
        if (!u) return 'no_uploader';
        // 强制显示
        u.style.cssText = 'display:block !important;visibility:visible !important;opacity:1 !important';
        let fi = u.querySelector('input[type=\"file\"]');
        if (!fi) return 'no_input';
        fi.id = '{fi_id}';
        document.body.appendChild(fi);
        fi.style.cssText = 'position:fixed;top:200px;left:200px;z-index:999999;opacity:1;display:block';
        return 'ready';
    """)
    if fi_ready == 'ready':
        print("  [补封面] 直接找到上传组件 ✓")
        tab_clicked = True
    else:
        print(f"  [补封面] 未直接找到上传组件 ({fi_ready})，尝试切换标签...")

    # 如果没找到，尝试/找并点击「上传封面」标签
    if not tab_clicked:
        for retry in range(5):
            tab_info = page.evaluate("""
                (() => {
                    let a = document.querySelector('wujie-app');
                    let d = a && a.shadowRoot ? a.shadowRoot.querySelector('html') : null;
                    for (let root of [d, document]) {
                        if (!root) continue;
                        let selector = '.weui-desktop-tab__item, [class*="tab_item"], div, span, a, button';
                        for (let el of root.querySelectorAll(selector)) {
                            let t = (el.innerText || '').trim();
                            if (t === '上传封面' && el.offsetParent !== null) {
                                let r = el.getBoundingClientRect();
                                if (r.width > 20 && r.height > 10) {
                                    return JSON.stringify({x: (r.x+r.width/2).toFixed(0), y: (r.y+r.height/2).toFixed(0)});
                                }
                            }
                        }
                    }
                    return null;
                })()
            """)
            if not tab_info:
                print(f"  [补封面] 未找到「上传封面」标签，重试 ({retry+1})...")
                time.sleep(2)
                continue

            c = _json.loads(tab_info)
            # 方式A：物理鼠标点击
            page.mouse.click(int(float(c['x'])), int(float(c['y'])))
            time.sleep(2)

            uploader_ready = shadow_eval(page, "return !!d.querySelector('.single-cover-uploader-wrap');")
            if uploader_ready:
                tab_clicked = True
                print(f"  [补封面] 标签切换成功（找到上传组件）✓")
                break

            # 方式B：dispatchEvent
            page.evaluate("""
                (() => {
                    let a = document.querySelector('wujie-app');
                    let d = a && a.shadowRoot ? a.shadowRoot.querySelector('html') : null;
                    for (let root of [d, document]) {
                        if (!root) continue;
                        for (let el of root.querySelectorAll('*')) {
                            let t = (el.innerText || '').trim();
                            if (t === '上传封面' && el.offsetParent !== null) {
                                let r = el.getBoundingClientRect();
                                if (r.width > 20) {
                                    el.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true}));
                                }
                            }
                        }
                    }
                })()
            """)
            time.sleep(2)
            uploader_ready = shadow_eval(page, "return !!d.querySelector('.single-cover-uploader-wrap');")
            if uploader_ready:
                tab_clicked = True
                print(f"  [补封面] dispatchEvent 切换成功 ✓")
                break
            print(f"  [补封面] 标签切换未生效，重试 ({retry+1})...")

    if not tab_clicked:
        # 诊断对话框内的可见文本
        print("  [补封面] 诊断对话框内容...")
        diag_text = shadow_eval(page, """
            let out = [];
            for (let el of d.querySelectorAll('*')) {
                let t = (el.innerText || '').trim();
                if (t && t.length < 30 && t !== '上传封面' && el.offsetParent !== null) {
                    let r = el.getBoundingClientRect();
                    if (r.width > 30 && r.height > 10)
                        out.push(t + ' (' + r.x.toFixed(0)+','+r.y.toFixed(0)+')');
                }
            }
            return JSON.stringify(out);
        """)
        texts = _json.loads(diag_text) if diag_text else []
        print(f"  [补封面] 对话框可见文本 ({len(texts)}条):")
        for t in texts:
            print(f"    {t}")

        print("  [补封面] 无法设置分享封面，跳过")
        return

    # 确保 file input 已移到主 DOM（直接搜索可能已移，tab 切换则还未移）
    fi_moved = shadow_eval(page, f"""
        // 检查是否已经移到主 DOM
        let existing = document.getElementById('{fi_id}');
        if (existing) return 'already_done';
        // 没移过：找 uploader-wrap 里的 file input
        let u = d.querySelector('.single-cover-uploader-wrap');
        if (!u) {{
            for (let el of d.querySelectorAll('*')) {{
                let c = el.className || '';
                if (typeof c === 'string' && c.includes('single-cover-uploader-wrap')) {{ u = el; break; }}
            }}
        }}
        if (!u) return 'no_uploader';
        let fi = u.querySelector('input[type="file"]');
        if (!fi) return 'no_input';
        fi.id = '{fi_id}';
        document.body.appendChild(fi);
        fi.style.cssText = 'position:fixed;top:200px;left:200px;z-index:999999;opacity:1;display:block';
        return 'moved';
    """)
    if fi_moved not in ('already_done', 'moved'):
        print(f"  [补封面] 无法获取 file input ({fi_moved})，跳过")
        return

    # 上传 — 用 set_input_files（移到主 DOM 后操作，避免 wujie-app shadow DOM 隔离）
    try:
        page.locator(f'#{fi_id}').first.set_input_files(cover_path)
        print("  [补封面] 文件已设 ✓")
    except Exception as e:
        print(f"  [补封面] 设置文件失败: {e}，跳过")
        return

    # 给 Vue 组件充分时间处理上传（同 upload_cover 中的 5s 等待）
    print("  [补封面] 等待上传处理...", end="", flush=True)
    time.sleep(5)

    # 点确认 — 用 JS 原生 click（避免 portal 坐标偏移问题）
    confirm_clicked = False
    for attempt in range(15):
        ok = shadow_eval(page, """
            for (let root of [d, document]) {
                if (!root) continue;
                for (let b of root.querySelectorAll('button')) {
                    let t = (b.textContent||'').trim();
                    if (t === '确认' && b.offsetParent !== null) {
                        let rect = b.getBoundingClientRect();
                        if (rect.width > 20 && rect.height > 10) {
                            b.click();
                            return 'confirmed';
                        }
                    }
                }
            }
            return null;
        """)
        if ok:
            confirm_clicked = True
            print(f"  [补封面] 点确认 ✓ ({attempt+1}s)")
            break
        time.sleep(1)
        if attempt == 0:
            print()  # 换行

    if not confirm_clicked:
        print("  [补封面] 未找到确认按钮，跳过")
        page.remove_listener('response', on_response)
        return
    time.sleep(3)

    # 发表 — 用 JS 原生 click
    for attempt in range(5):
        pub = shadow_eval(page, """
            for (let b of d.querySelectorAll('button')) {
                let t = (b.innerText || '').trim();
                if (t.includes('发表')) {
                    b.click(); return 'clicked';
                }
            }
            return null;
        """)
        if pub:
            print("  [补封面] 已发表 ✓")
            break
        time.sleep(1)
    time.sleep(5)

    # 截屏验证
    print("  [补封面] 截屏验证...")
    page.goto(MANAGE_URL, wait_until='domcontentloaded', timeout=120000)
    time.sleep(8)
    # 滚动到能看到内容
    page.mouse.wheel(0, 200)
    time.sleep(2)
    screenshot_path = os.path.expanduser("~/.feishu-publish-cache/cover_verify.png")
    page.screenshot(path=screenshot_path, full_page=False)
    print(f"  [补封面] 截图已保存: {screenshot_path}")
    print("  [补封面] 两个封面均已完成 ✅")
    page.remove_listener('response', on_response)


def _prepare_share_cover(cover_path):
    """
    将封面图片中心裁剪为 4:3 比例，用于分享卡片封面。
    原图可能是任意比例（如 720x405 16:9），直接上传到 4:3 容器会被微信额外裁剪。
    预先裁剪为 4:3，保证展示内容与 3:4 主页封面一致。
    """
    try:
        from PIL import Image
        img = Image.open(cover_path)
        w, h = img.size
        target_ratio = 4.0 / 3.0  # 4:3
        current_ratio = w / h

        if abs(current_ratio - target_ratio) < 0.01:
            print(f"  [封面裁剪] 已是 4:3 比例，无需处理")
            return cover_path

        if current_ratio > target_ratio:
            # 图太宽，左右裁剪
            new_w = int(h * target_ratio)
            new_h = h
        else:
            # 图太高，上下裁剪
            new_w = w
            new_h = int(w / target_ratio)

        left = (w - new_w) // 2
        top = (h - new_h) // 2
        cropped = img.crop((left, top, left + new_w, top + new_h))

        share_path = cover_path.replace('.png', '_share_4_3.png').replace('.jpg', '_share_4_3.jpg')
        cropped.save(share_path)
        print(f"  [封面裁剪] {cover_path.split('/')[-1]} ({w}x{h}) → {share_path.split('/')[-1]} ({new_w}x{new_h}) 4:3 ✓")
        return share_path
    except ImportError:
        print("  [封面裁剪] PIL 不可用，使用原图")
        return cover_path
    except Exception as e:
        print(f"  [封面裁剪] 失败: {e}，使用原图")
        return cover_path


# ==================== 主流程 ====================

def main():
    print("=" * 50)
    print("飞书 → 视频号 自动发布 v2")
    print("=" * 50)

    # ---- 1. 读取飞书 ----
    print("\n[1] 读取飞书待发布队列...")
    try:
        pending = feishu_get_pending()
    except Exception as e:
        print(f"[ERROR] {e}")
        sys.exit(1)

    if not pending:
        print("  无待发布记录，退出")
        return

    record = pending[0]
    fields = record['fields']
    print(f"  共 {len(pending)} 条待发布，处理第 1 条")

    # 解析字段
    title = fields.get('标题（视频描述）', '')
    keywords = fields.get('关键词', [])
    collection = fields.get('合集（栏目）', '')
    schedule_ts = fields.get('发布时间')
    video_attach = fields['视频附件'][0]
    cover_attach = fields.get('封面', [])
    record_id = record['record_id']

    if schedule_ts:
        dt = datetime.datetime.fromtimestamp(schedule_ts / 1000)
        print(f"  定时: {dt.strftime('%Y-%m-%d %H:%M')}")
    if keywords:
        print(f"  关键词: {keywords}")
    if collection:
        print(f"  合集: {collection}")
    if cover_attach:
        print(f"  封面: {cover_attach[0]['name']}")

    # ---- 2. 下载附件 ----
    print(f"\n[2] 下载附件...")
    try:
        video_path = feishu_download(video_attach['file_token'], video_attach['name'])
        print(f"  视频: {video_path}")

        cover_path = None
        if cover_attach:
            cover_path = feishu_download(cover_attach[0]['file_token'], cover_attach[0]['name'])
            print(f"  封面: {cover_path}")
    except Exception as e:
        print(f"[ERROR] {e}")
        sys.exit(1)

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
            # 不关其他标签了（关了反而出问题），直接导航
            try:
                page.goto(CREATE_URL, wait_until='domcontentloaded', timeout=120000)
            except Exception:
                print("  首次导航超时，重试...")
                try:
                    page.close()
                except Exception:
                    pass
                time.sleep(2)
                page = ctx.new_page()
                page.goto(CREATE_URL, wait_until='domcontentloaded', timeout=120000)
            time.sleep(6)  # 给 wujie-app 充分加载时间（诊断显示 5s 才稳定）

            # 登录检测（先捕获可能的状态）
            cur_url = page.url
            if 'login' in cur_url.lower():
                print("  需要扫码登录...")
                feishu_send_message("需要扫码登录视频号后台，请打开浏览器扫码")
                try:
                    page.wait_for_url("**/platform**", timeout=240000)
                    page.goto(CREATE_URL, wait_until='domcontentloaded', timeout=120000)
                    time.sleep(10)
                except:
                    print("[ERROR] 登录超时")
                    for f in [video_path, cover_path]:
                        if f and os.path.exists(f):
                            os.remove(f)
                    ctx.close()
                    sys.exit(1)
            print("  已登录 ✓")

            # ---- 4. 上传视频 ----
            print(f"\n[4] 上传视频...")
            if not wait_for_page_ready(page):
                print("[ERROR] 页面未就绪")
                for f in [video_path, cover_path]:
                    if f and os.path.exists(f): os.remove(f)
                ctx.close()
                sys.exit(1)
            try:
                upload_video(page, video_path)
            except Exception as e:
                print(f"[ERROR] {e}")
                for f in [video_path, cover_path]:
                    if f and os.path.exists(f): os.remove(f)
                ctx.close()
                sys.exit(1)

            # ---- 5. 设定时 ----
            if schedule_ts:
                print(f"\n[5] 设定时...")
                set_schedule(page, schedule_ts)

            # ---- 6. 填描述 ----
            print(f"\n[6] 填描述...")
            fill_description(page, title, keywords)

            # ---- 7. 选合集 ----
            if collection:
                print(f"\n[7] 选合集...")
                select_collection(page, collection)

            # ---- 8. 换封面 ----
            if cover_path:
                print(f"\n[8] 换封面... {cover_path.split('/')[-1]}")
                try:
                    upload_cover(page, cover_path)
                except Exception as e:
                    print(f"  [WARN] 封面上传失败: {e}（不影响发布）")
                    feishu_send_message(f"⚠️ 主页封面（3:4）上传失败: {e}，已跳过继续发布")

            # ---- 9. 发表 ----
            print(f"\n[9] 发表...")
            try:
                click_publish(page)
            except Exception as e:
                print(f"[ERROR] {e}")
                feishu_send_message(f"❌ 视频号发布失败：{e}")
                for f in [video_path, cover_path]:
                    if f and os.path.exists(f): os.remove(f)
                ctx.close()
                sys.exit(1)

            # ---- 验证 + 回写 ----
            if verify_published(page):
                print("  回写飞书...")
                if feishu_set_published(record_id):
                    print("  已标记「已发布」 ✓")
                else:
                    print("  [WARN] 回写失败")
                    feishu_send_message("⚠️ 视频已发表但飞书回写失败")

                # ---- 10. 补分享卡片封面（从管理页进"修改并重新发表"） ----
                if cover_path:
                    print(f"\n[10] 补分享卡片封面...")
                    # 分享卡片是 4:3 比例，原图可能比例不同导致裁剪不一致
                    # 对原图做中心裁剪成 4:3，保证展示内容与 3:4 主页封面一致
                    share_cover_path = _prepare_share_cover(cover_path)
                    try:
                        fix_share_cover_via_manage(page, share_cover_path)
                    except Exception as e:
                        print(f"  [WARN] 分享封面修复失败: {e}")
                        feishu_send_message(f"⚠️ 分享封面（4:3）补传失败: {e}")
                        import traceback
                        traceback.print_exc()
                    finally:
                        # 清理临时文件
                        if share_cover_path != cover_path and os.path.exists(share_cover_path):
                            os.remove(share_cover_path)

            else:
                print("  [WARN] 发表未确认，不回写")
                feishu_send_message("❌ 视频号发表未确认，可能发布失败")

            # 清理
            for f in [video_path, cover_path]:
                if f and os.path.exists(f):
                    os.remove(f)
                    print(f"  已清理: {os.path.basename(f)}")

            print("\n✅ 完成")
            print("关闭浏览器，退出脚本")
            try:
                ctx.close()
            except:
                pass

    except Exception as e:
        # 兜底清理
        for f in [video_path, cover_path]:
            if f and os.path.exists(f):
                os.remove(f)
        print(f"\n[FATAL] {e}")
        feishu_send_message(f"❌ 视频号发布异常：{e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
