"""豆包扫码只走独立窗口，验证和入池复用 Cookie 账号。"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException


@pytest.fixture
def srv(monkeypatch):
    import server

    monkeypatch.setattr(server, "_admin_auth", lambda key: None)
    monkeypatch.setattr(server, "JOBS", {})
    monkeypatch.setattr(server, "ADD_ACCOUNT_SEM", asyncio.Semaphore(1))
    monkeypatch.setattr(server, "ADD_SEM_HOLDER", {"what": ""})
    monkeypatch.setattr(server, "pool", Mock(accounts=[]))
    monkeypatch.setattr(server, "validate_proxy_ids", lambda ids: ids)
    monkeypatch.setattr(server, "get_account_proxy", lambda name: None)
    monkeypatch.setattr(server, "set_account_proxy", Mock())
    monkeypatch.setattr(server.cred_store, "store", Mock(side_effect=AssertionError))
    return server


@pytest.mark.parametrize("fields", [
    {"site": "dola", "login_method": "qr"},
    {"site": "doubao", "email": "user@example.invalid"},
    {"site": "doubao", "login_method": "apple", "password": "x"},
    {"site": "doubao", "login_method": "qr", "cookie_skip_verify": True},
    {"site": "doubao", "login_method": "qr", "cookies": "[]"},
    {"site": "doubao", "login_method": "cookie", "cookies": '[{"name":"a","value":"x","domain":".dola.com"}]'},
    {"site": "dola", "cookies": '[{"name":"a","value":"x","domain":".doubao.com"}]'},
])
def test_incompatible_method_rejected_before_job(srv, fields):
    with pytest.raises(HTTPException) as error:
        asyncio.run(srv.admin_account_add(srv.AccountAdd(name="newqr", **fields)))
    assert error.value.status_code == 400
    assert not srv.JOBS


@pytest.mark.parametrize("site", ["dola", "doubao"])
def test_single_site_cookie_bundle(site):
    from dola_pool.identity.cookie_login import validate_cookie_site

    entry = {"name": "test", "value": "dummy", "domain": f"www.{site}.com"}
    validate_cookie_site({"cookies": [entry]}, site)
    other = "dola" if site == "doubao" else "doubao"
    with pytest.raises(ValueError):
        validate_cookie_site([entry, {**entry, "domain": f".{other}.com"}], site)
    with pytest.raises(ValueError):
        validate_cookie_site([{**entry, "domain": f"{site}.com.example.org"}], site)


@pytest.mark.parametrize("verified", [True, False])
def test_qr_add_uses_cookie_verification(srv, monkeypatch, verified):
    cookies = [{"name": "sessionid", "domain": ".doubao.com", "value": "private-test"}]
    bind = Mock()
    monkeypatch.setattr(srv, "bind_selected_proxy", bind)
    monkeypatch.setattr(srv, "import_cookie_account", AsyncMock(return_value={"verified": verified}))

    async def login(name, stage):
        bind.assert_called_once_with(name, "proxy1")
        stage("等待扫码")
        assert srv.JOBS[name]["stage"] == "等待扫码"
        return cookies

    monkeypatch.setattr(srv, "doubao_login_flow", login)

    async def run():
        result = await srv.admin_account_add(srv.AccountAdd(
            name="newqr", site="doubao", login_method="qr", proxy_id="proxy1"))
        assert result["job"] == "running"
        async with asyncio.timeout(3):
            while srv.JOBS["newqr"]["status"] == "running":
                await asyncio.sleep(0.01)

    asyncio.run(run())
    assert srv.JOBS["newqr"]["status"] == "success"
    assert "private-test" not in json.dumps(srv.JOBS)
    srv.import_cookie_account.assert_awaited_once_with("newqr", cookies, require_login=True)
    srv.pool.set_source.assert_called_once_with("newqr", "cookie")
    srv.pool.set_login_status.assert_called_once_with("newqr", verified)


def test_closed_window_does_not_add_account(srv, monkeypatch):
    from dola_pool.identity.doubao_login import WindowClosed

    monkeypatch.setattr(srv, "doubao_login_flow", AsyncMock(side_effect=WindowClosed("已取消")))
    monkeypatch.setattr(srv, "bind_selected_proxy", Mock())
    async def add():
        await srv.admin_account_add(srv.AccountAdd(name="newqr", site="doubao", login_method="qr", proxy_id="p1"))
        await srv.LOGIN_TASKS["newqr"]
    asyncio.run(add())
    srv.set_account_proxy.assert_called_once_with("newqr", None)
    assert srv.JOBS["newqr"]["status"] == "failed"
    assert srv.JOBS["newqr"]["phase"] == "cancelled"
    srv.pool.ensure_account.assert_not_called()
    assert not srv.ADD_ACCOUNT_SEM.locked()


def test_wait_for_confirmation(monkeypatch):
    from dola_pool.identity import doubao_login

    cookies = [{"name": "sessionid", "value": "test"}]
    context = SimpleNamespace(pages=[object()], cookies=AsyncMock(side_effect=[[], cookies]))
    monkeypatch.setattr(doubao_login.asyncio, "sleep", AsyncMock())
    assert asyncio.run(doubao_login._wait_for_login(context)) == cookies
    context.cookies.assert_called_with(doubao_login.DOUBAO_CHAT)
    context.pages.clear()
    with pytest.raises(doubao_login.DoubaoLoginError):
        asyncio.run(doubao_login._wait_for_login(context))
