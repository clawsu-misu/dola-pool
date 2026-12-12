"""在服务主机的独立浏览器窗口中完成豆包官网登录。"""
import asyncio
from pathlib import Path

from dola_pool.automation.browser import proxy_kwargs_for

from .login.interaction import LoginCancelled, LoginTimeout
from .login.platforms import DOUBAO
from .login.runtime import login_window

DOUBAO_CHAT = DOUBAO.chat_url
LOGIN_SECONDS = 300


class DoubaoLoginError(RuntimeError):
    """仅向面板返回固定提示，避免暴露浏览器请求内容。"""


class WindowClosed(DoubaoLoginError, LoginCancelled):
    pass


async def _open_login(page):
    await page.goto(DOUBAO_CHAT, wait_until="domcontentloaded", timeout=45000)
    # 官网偶尔会先显示客户端下载弹窗。页面改版时仍允许用户手动点登录。
    try:
        login = page.get_by_role("button", name="登录", exact=True).first
        await login.wait_for(state="visible", timeout=8000)
        promo = page.get_by_role("dialog").filter(has_text="立即下载")
        if await promo.is_visible():
            await promo.get_by_role("button", name="关闭").click(timeout=2000)
        await login.click(timeout=3000)
    except Exception:
        pass


async def _wait_for_login(context):
    while context.pages:
        # 只使用本次新建的隔离上下文中属于豆包的登录态。
        cookies = await context.cookies(DOUBAO_CHAT)
        if DOUBAO.signed_in(cookies):
            return cookies
        await asyncio.sleep(1)
    raise WindowClosed("豆包登录窗口已关闭，未添加账号")


async def doubao_login_flow(name: str, stage) -> list[dict]:
    if (Path("accounts") / name).exists():
        raise DoubaoLoginError("账号资料目录已存在，请使用新的账号名")
    try:
        proxy = await asyncio.to_thread(proxy_kwargs_for, name)
        async with login_window(DOUBAO, proxy) as context:
            page = await context.new_page()
            await _open_login(page)
            stage("请在服务主机的豆包窗口中点击登录并扫码，关闭窗口可取消")
            try:
                return await asyncio.wait_for(_wait_for_login(context), timeout=LOGIN_SECONDS)
            except TimeoutError:
                raise LoginTimeout("豆包扫码等待超时，请重新添加") from None
    except (DoubaoLoginError, LoginTimeout):
        raise
    except Exception:
        raise DoubaoLoginError("豆包登录窗口已关闭或无法打开，请检查桌面、Chromium 和代理，或使用 Cookie 导入") from None
