"""
微信视频号 - Playwright 有头浏览器登录 + 数据提取一体化脚本。

使用场景：agent-browser 检测到 session 过期后调用此脚本。
流程：打开有头 Chrome → 等待扫码 → 从 iframe MobX store 提取数据 → 输出 JSON。
"""
import asyncio, json, sys
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"]
        )
        ctx = await browser.new_context(viewport={"width": 1280, "height": 800})
        page = await ctx.new_page()

        await page.goto(
            "https://channels.weixin.qq.com/platform/post/list",
            wait_until="networkidle"
        )
        print("⏳ 浏览器窗口已打开，请扫码登录...", flush=True)

        for i in range(60):
            await asyncio.sleep(3)
            try:
                url = page.url
                if "login" not in url and "platform" in url:
                    print(f"✅ 登录成功！(第{i+1}轮)", flush=True)
                    break
                print(f"  ⏳ 等待扫码...({i+1}/60)", flush=True)
            except Exception:
                print(f"  ⏳ 等待扫码...({i+1}/60)", flush=True)
        else:
            print("❌ 登录超时", flush=True)
            await browser.close()
            sys.exit(1)

        await asyncio.sleep(4)

        data = await page.evaluate("""
            () => {
                try {
                    let ifr = document.querySelector('iframe');
                    if (!ifr) return {error: 'no iframe'};
                    let cw = ifr.contentWindow;
                    if (!cw._store || !cw._store.postStore) return {error: 'no store'};
                    return cw._store.postStore.list.map(function(p) {
                        return {
                            标题: p.desc && p.desc.description ? p.desc.description.trim() : '无描述',
                            发表时间: new Date(p.createTime * 1000).toLocaleString('zh-CN'),
                            播放量: p.readCount,
                            点赞: p.likeCount,
                            评论: p.commentCount,
                            转发: p.forwardCount,
                            收藏: p.favCount,
                            阅后关注: p.followCount,
                            完播率: p.fullPlayRate ? (p.fullPlayRate * 100).toFixed(2) + '%' : '-',
                            前2秒跳出率: p.fastFlipRate ? (p.fastFlipRate * 100).toFixed(2) + '%' : '-',
                            "3秒完播率": p.fastFlipRate ? (100 - p.fastFlipRate * 100).toFixed(2) + '% (估算)' : '-',
                            平均播放: p.avgPlayTimeSec ? p.avgPlayTimeSec.toFixed(2) + '秒' : '-',
                            视频时长: p.desc && p.desc.media && p.desc.media[0] ? p.desc.media[0].videoPlayLen + '秒' : '-',
                            昨日播放: p.yesterdayReadCount,
                        };
                    });
                } catch(e) {
                    return {error: e.toString()};
                }
            }
        """)

        await browser.close()

        if isinstance(data, list):
            print("\n" + json.dumps(data, ensure_ascii=False, indent=2), flush=True)
            print(f"\n✅ 提取 {len(data)} 条视频数据", flush=True)
            return data
        else:
            print(f"❌ 提取失败: {data}", flush=True)
            sys.exit(1)

if __name__ == "__main__":
    asyncio.run(main())
