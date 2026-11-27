"""AR035 F3 (T006-T009): BrowserSession ephemeral / persistent / cdp access modes.

Pure unit tests (AC3.1-3.3, 3.6-3.11) need no browser; AC3.3 needs the real
``playwright`` package (connect attempt against a closed port).  AC3.4 / AC3.5
drive a real Edge and skip when it is unavailable.  AC3.4 only ever touches the
Edge process this test starts itself.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from step_rl.edge.adapters.amazon import AmazonAdapter
from step_rl.edge.adapters.base import Observation
from step_rl.edge.adapters.jd import JDAdapter
from step_rl.edge.adapters.remote import RemoteReadOnlyAdapter
from step_rl.edge.adapters.session import BrowserSession
from step_rl.edge.adapters.taobao import TaobaoAdapter
from step_rl.edge.site import LocalShopServer
from step_rl.edge.system import HybridSystem

ROOT = Path(__file__).resolve().parent.parent
BROWSER_HINTS = ("msedge", "browser", "playwright", "executable")


# ---------------------------------------------------------------- helpers


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def playwright_calls(monkeypatch):
    """Replace ``async_playwright`` with a counting stub that raises when called."""
    api = pytest.importorskip("playwright.async_api")
    calls: list[int] = []

    def _fake_async_playwright(*_args, **_kwargs):
        calls.append(1)
        raise AssertionError("Playwright must not be started for this scenario")

    monkeypatch.setattr(api, "async_playwright", _fake_async_playwright)
    return calls


@pytest.fixture(autouse=True)
def _clean_cdp_env(monkeypatch):
    monkeypatch.delenv("STEP_RL_ALLOW_CDP", raising=False)


def _http_json(url: str, timeout: float = 2.0):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _find_msedge() -> str | None:
    candidates = [os.environ.get("STEP_RL_BROWSER_PATH")]
    for var in ("ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(var)
        if base:
            candidates.append(str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"))
    for path in candidates:
        if path and Path(path).is_file():
            return path
    return None


def _stop_process_tree(proc: subprocess.Popen) -> None:
    """Terminate only the process this test started (and its children)."""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            check=False,
        )
    else:
        proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


# ---------------------------------------------------------------- AC3.8 / AC3.11 / constructor


def test_ac3_8_unknown_mode_raises_value_error_at_construction():
    with pytest.raises(ValueError):
        BrowserSession(site_name="t", mode="foo")


def test_modes_constant_lists_three_modes():
    from step_rl.edge.adapters import session as session_module

    assert tuple(session_module.MODES) == ("ephemeral", "persistent", "cdp")


def test_ac3_11_default_mode_is_ephemeral_and_headless_true():
    session = BrowserSession(site_name="t")
    assert session.mode == "ephemeral"
    assert session.headless is True


def test_ac3_11_persistent_defaults_to_headed():
    session = BrowserSession(site_name="t", mode="persistent")
    assert session.mode == "persistent"
    assert session.headless is False


def test_ephemeral_explicit_mode_defaults_to_headless():
    assert BrowserSession(site_name="t", mode="ephemeral").headless is True


@pytest.mark.parametrize("mode", ["ephemeral", "persistent", "cdp"])
@pytest.mark.parametrize("headless", [True, False])
def test_explicit_headless_overrides_mode_default(mode, headless):
    session = BrowserSession(site_name="t", mode=mode, headless=headless)
    assert session.mode == mode
    assert session.headless is headless


# ---------------------------------------------------------------- AC3.7 default profile dir


def test_ac3_7_default_profile_dir_uses_localappdata(monkeypatch, tmp_path):
    from step_rl.edge.adapters.session import default_profile_dir

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    result = default_profile_dir("jd")
    assert isinstance(result, Path)
    assert result == tmp_path / "StepRL" / "profiles" / "jd"


def test_ac3_7_default_profile_dir_falls_back_to_home(monkeypatch):
    from step_rl.edge.adapters.session import default_profile_dir

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    result = default_profile_dir("jd")
    assert result == Path.home() / ".step_rl" / "profiles" / "jd"


def test_default_profile_dir_is_per_site(monkeypatch, tmp_path):
    from step_rl.edge.adapters.session import default_profile_dir

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert default_profile_dir("taobao") == tmp_path / "StepRL" / "profiles" / "taobao"
    assert default_profile_dir("taobao") != default_profile_dir("jd")


# ---------------------------------------------------------------- AC3.1 cdp switch


def test_ac3_1_cdp_without_switch_raises_permission_error_and_no_playwright(playwright_calls):
    session = BrowserSession(site_name="t", mode="cdp")
    with pytest.raises(PermissionError):
        asyncio.run(session.open_session())
    assert playwright_calls == []


def test_ac3_1_explicit_allow_cdp_false_is_denied(playwright_calls):
    session = BrowserSession(site_name="t", mode="cdp", allow_cdp=False)
    with pytest.raises(PermissionError):
        asyncio.run(session.open_session())
    assert playwright_calls == []


def test_ac3_1_env_switch_other_than_one_is_denied(monkeypatch, playwright_calls):
    monkeypatch.setenv("STEP_RL_ALLOW_CDP", "0")
    session = BrowserSession(site_name="t", mode="cdp")
    with pytest.raises(PermissionError):
        asyncio.run(session.open_session())
    assert playwright_calls == []


def test_ac3_1_switch_is_checked_before_endpoint_host(playwright_calls):
    session = BrowserSession(site_name="t", mode="cdp", cdp_endpoint="http://10.0.0.5:9222")
    with pytest.raises(PermissionError):
        asyncio.run(session.open_session())
    assert playwright_calls == []


# ---------------------------------------------------------------- AC3.2 cdp host allow-list


def test_ac3_2_non_local_endpoint_raises_value_error_with_host(playwright_calls):
    session = BrowserSession(
        site_name="t",
        mode="cdp",
        cdp_endpoint="http://10.0.0.5:9222",
        allow_cdp=True,
    )
    with pytest.raises(ValueError) as info:
        asyncio.run(session.open_session())
    assert "10.0.0.5" in str(info.value)
    assert playwright_calls == []


def test_ac3_2_env_switch_enables_cdp_then_host_check_applies(monkeypatch, playwright_calls):
    monkeypatch.setenv("STEP_RL_ALLOW_CDP", "1")
    session = BrowserSession(site_name="t", mode="cdp", cdp_endpoint="http://10.0.0.5:9222")
    with pytest.raises(ValueError) as info:
        asyncio.run(session.open_session())
    assert "10.0.0.5" in str(info.value)
    assert playwright_calls == []


@pytest.mark.parametrize(
    ("endpoint", "host"),
    [
        ("http://example.com:9222", "example.com"),
        ("http://127.0.0.1.evil.com:9222", "127.0.0.1.evil.com"),
        ("http://0.0.0.0:9222", "0.0.0.0"),
        ("http://192.168.1.10:9222", "192.168.1.10"),
    ],
)
def test_ac3_2_other_non_local_hosts_rejected(endpoint, host, playwright_calls):
    session = BrowserSession(site_name="t", mode="cdp", cdp_endpoint=endpoint, allow_cdp=True)
    with pytest.raises(ValueError) as info:
        asyncio.run(session.open_session())
    assert host in str(info.value)
    assert playwright_calls == []


# ---------------------------------------------------------------- AC3.3 cdp connect failure


def _assert_cdp_connect_fails_with_hint(endpoint: str) -> None:
    pytest.importorskip("playwright.async_api")
    session = BrowserSession(site_name="t", mode="cdp", cdp_endpoint=endpoint, allow_cdp=True)

    async def run() -> None:
        with pytest.raises(RuntimeError) as info:
            await session.open_session()
        assert "--remote-debugging-port" in str(info.value)
        # A failed connect must leave the session safely closable.
        await session.close()

    asyncio.run(run())


def test_ac3_3_cdp_connect_failure_runtime_error_mentions_debug_port():
    _assert_cdp_connect_fails_with_hint(f"http://127.0.0.1:{_free_port()}")


def test_cdp_without_existing_context_creates_and_closes_only_its_own(monkeypatch):
    api = pytest.importorskip("playwright.async_api")
    log: list[str] = []

    class _Page:
        def set_default_timeout(self, _ms):
            pass

        async def close(self):
            log.append("page.close")

    class _Context:
        async def new_page(self):
            return _Page()

        async def close(self):
            log.append("context.close")

    class _Browser:
        contexts: list = []

        async def new_context(self):
            log.append("new_context")
            return _Context()

        async def close(self):
            log.append("browser.close")

    class _Chromium:
        async def connect_over_cdp(self, endpoint, timeout=None):
            return _Browser()

    class _PW:
        chromium = _Chromium()

        async def stop(self):
            log.append("pw.stop")

    class _Starter:
        async def start(self):
            return _PW()

    monkeypatch.setattr(api, "async_playwright", lambda: _Starter())
    session = BrowserSession(
        site_name="t", mode="cdp", cdp_endpoint="http://127.0.0.1:9222", allow_cdp=True
    )

    async def run() -> None:
        await session.open_session()
        await session.close()

    asyncio.run(run())
    assert log == ["new_context", "page.close", "context.close", "pw.stop"]
    assert "browser.close" not in log


def test_cdp_endpoint_without_port_hints_default_debug_port():
    pytest.importorskip("playwright.async_api")
    session = BrowserSession(
        site_name="t", mode="cdp", cdp_endpoint="http://127.0.0.1", allow_cdp=True
    )

    async def run() -> None:
        with pytest.raises(RuntimeError) as info:
            await session.open_session()
        assert "--remote-debugging-port=9222" in str(info.value)
        await session.close()

    asyncio.run(run())


@pytest.mark.parametrize("host", ["localhost", "[::1]"])
def test_cdp_local_host_variants_pass_host_check_and_fail_at_connect(host):
    """localhost / [::1] are accepted by the host check (no ValueError)."""
    _assert_cdp_connect_fails_with_hint(f"http://{host}:{_free_port()}")


# ---------------------------------------------------------------- AC3.6 profile path is a file


def test_ac3_6_profile_path_is_file_raises_runtime_error_with_path(tmp_path, playwright_calls):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    session = BrowserSession(site_name="t", mode="persistent", profile_dir=str(blocker))
    with pytest.raises(RuntimeError) as info:
        asyncio.run(session.open_session())
    assert str(blocker) in str(info.value)
    assert playwright_calls == []


def test_ac3_6_profile_dir_under_a_file_raises_runtime_error_with_path(tmp_path, playwright_calls):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    target = blocker / "profile"
    session = BrowserSession(site_name="t", mode="persistent", profile_dir=str(target))
    with pytest.raises(RuntimeError) as info:
        asyncio.run(session.open_session())
    assert str(target) in str(info.value)
    assert playwright_calls == []


# ---------------------------------------------------------------- AC3.9 / T008 async rate limit


def test_t008_rate_limit_is_a_coroutine_function():
    assert inspect.iscoroutinefunction(BrowserSession._rate_limit)


def test_ac3_9_rate_limit_does_not_block_event_loop():
    session = BrowserSession(site_name="t", min_action_interval=1.0)
    session._last_action = time.monotonic()

    async def run() -> tuple[int, float]:
        done = False
        ticks = 0

        async def limited() -> None:
            nonlocal done
            await session._rate_limit()
            done = True

        async def ticker() -> None:
            nonlocal ticks
            while not done:
                await asyncio.sleep(0.05)
                ticks += 1

        started = time.monotonic()
        await asyncio.gather(limited(), ticker())
        return ticks, time.monotonic() - started

    ticks, elapsed = asyncio.run(run())
    # A blocking time.sleep yields 0-1 ticks; under CI load an awaited sleep
    # still yields several, so the bound separates the two without timing flakes.
    assert ticks >= 5
    assert elapsed >= 0.9


def test_rate_limit_zero_interval_does_not_wait():
    session = BrowserSession(site_name="t", min_action_interval=0)
    session._last_action = time.monotonic()
    started = time.monotonic()
    asyncio.run(session._rate_limit())
    assert time.monotonic() - started < 0.2


def test_rate_limit_updates_last_action():
    session = BrowserSession(site_name="t", min_action_interval=0)
    session._last_action = 0.0
    before = time.monotonic()
    asyncio.run(session._rate_limit())
    assert session._last_action >= before


# ---------------------------------------------------------------- adapters: mode / headless / passthrough


def test_jd_adapter_default_mode_ephemeral_and_persistent_headed():
    assert JDAdapter().mode == "ephemeral"
    adapter = JDAdapter(mode="persistent")
    assert adapter.mode == "persistent"
    assert adapter.headless is False


def test_jd_adapter_explicit_headless_still_wins():
    adapter = JDAdapter(mode="ephemeral", headless=True)
    assert adapter.mode == "ephemeral"
    assert adapter.headless is True


def test_taobao_adapter_defaults_to_ephemeral_headless():
    adapter = TaobaoAdapter()
    assert adapter.mode == "ephemeral"
    assert adapter.headless is True


def test_taobao_adapter_persistent_defaults_to_headed():
    adapter = TaobaoAdapter(mode="persistent")
    assert adapter.mode == "persistent"
    assert adapter.headless is False


def test_taobao_adapter_explicit_headless_overrides_mode_default():
    adapter = TaobaoAdapter(mode="persistent", headless=True)
    assert adapter.headless is True


def test_amazon_adapter_mode_defaults():
    assert AmazonAdapter().mode == "ephemeral"
    assert AmazonAdapter().headless is True
    persistent = AmazonAdapter(mode="persistent")
    assert persistent.headless is False


def test_remote_read_only_adapter_headless_default_resolves_by_mode():
    base = {"site_name": "x", "search_template": "https://example.invalid/?q={query}"}
    ephemeral = RemoteReadOnlyAdapter(**base)
    assert ephemeral.mode == "ephemeral"
    assert ephemeral.headless is True
    persistent = RemoteReadOnlyAdapter(mode="persistent", **base)
    assert persistent.headless is False
    forced = RemoteReadOnlyAdapter(mode="persistent", headless=True, **base)
    assert forced.headless is True


_ADAPTER_FACTORIES = [
    pytest.param(JDAdapter, id="jd"),
    pytest.param(TaobaoAdapter, id="taobao"),
    pytest.param(AmazonAdapter, id="amazon"),
]


@pytest.mark.parametrize("factory", _ADAPTER_FACTORIES)
def test_adapters_forward_session_kwargs_to_browser_session(factory, monkeypatch, tmp_path):
    captured: dict = {}
    original_init = BrowserSession.__init__

    def _spy(self, **kwargs):
        captured.update(kwargs)
        original_init(self, **kwargs)

    monkeypatch.setattr(BrowserSession, "__init__", _spy)
    profile = str(tmp_path / "profile")
    adapter = factory(
        mode="cdp",
        profile_dir=profile,
        cdp_endpoint="http://127.0.0.1:9333",
        allow_cdp=True,
    )
    assert adapter.mode == "cdp"
    assert captured["mode"] == "cdp"
    assert captured["profile_dir"] == profile
    assert captured["cdp_endpoint"] == "http://127.0.0.1:9333"
    assert captured["allow_cdp"] is True


@pytest.mark.parametrize("factory", _ADAPTER_FACTORIES)
def test_adapters_cdp_denied_without_switch(factory, playwright_calls):
    adapter = factory(mode="cdp")
    with pytest.raises(PermissionError):
        asyncio.run(adapter.open_session())
    assert playwright_calls == []


@pytest.mark.parametrize("factory", _ADAPTER_FACTORIES)
def test_adapters_allow_cdp_and_endpoint_reach_host_validation(factory, playwright_calls):
    adapter = factory(mode="cdp", cdp_endpoint="http://10.0.0.5:9222", allow_cdp=True)
    with pytest.raises(ValueError) as info:
        asyncio.run(adapter.open_session())
    assert "10.0.0.5" in str(info.value)
    assert playwright_calls == []


@pytest.mark.parametrize("factory", _ADAPTER_FACTORIES)
def test_adapters_profile_dir_reaches_persistent_validation(factory, tmp_path, playwright_calls):
    blocker = tmp_path / "file_profile"
    blocker.write_text("x", encoding="utf-8")
    adapter = factory(mode="persistent", profile_dir=str(blocker))
    with pytest.raises(RuntimeError) as info:
        asyncio.run(adapter.open_session())
    assert str(blocker) in str(info.value)
    assert playwright_calls == []


# ---------------------------------------------------------------- AC3.10 CLI + run_remote


def test_ac3_10_cli_help_exposes_browser_mode_options():
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["COLUMNS"] = "240"
    proc = subprocess.run(
        [sys.executable, "scripts/ar029_jd_dryrun.py", "--help"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    text = " ".join(proc.stdout.split())
    for option in ("--browser-mode", "--cdp-endpoint", "--profile-dir", "--sku"):
        assert option in text, option
    assert "default: persistent" in text


class _CaptureAdapter:
    """Stub adapter (same shape as test_hybrid_system._StubAdapter)."""

    def __init__(self) -> None:
        self.closed = False

    async def open_session(self, **_kwargs):
        return None

    async def close(self):
        self.closed = True

    async def search(self, _query):
        return Observation(
            url="https://example.invalid/search",
            title="stub search",
            page_type="search",
            signals={"blocked": ""},
        )

    async def product_links(self):
        return ["https://example.invalid/item/1"]


def _capture_create_adapter(monkeypatch) -> dict:
    import step_rl.edge.system as system_module

    captured: dict = {}

    def _factory(site, **kwargs):
        captured["site"] = site
        captured["kwargs"] = kwargs
        return _CaptureAdapter()

    monkeypatch.setattr(system_module, "create_adapter", _factory)
    return captured


def test_ac3_10_run_remote_defaults_to_persistent_headed(monkeypatch):
    captured = _capture_create_adapter(monkeypatch)
    result = asyncio.run(HybridSystem().run_remote("jd", "x"))
    kwargs = captured["kwargs"]
    assert captured["site"] == "jd"
    assert kwargs["mode"] == "persistent"
    assert kwargs["headless"] is False
    assert "cdp_endpoint" not in kwargs
    assert "profile_dir" not in kwargs
    assert result["ok"] is True


def test_ac3_10_run_remote_ephemeral_is_headless(monkeypatch):
    captured = _capture_create_adapter(monkeypatch)
    asyncio.run(HybridSystem().run_remote("jd", "x", mode="ephemeral"))
    kwargs = captured["kwargs"]
    assert kwargs["mode"] == "ephemeral"
    assert kwargs["headless"] is True


def test_ac3_10_run_remote_forwards_cdp_endpoint_and_profile_dir(monkeypatch, tmp_path):
    captured = _capture_create_adapter(monkeypatch)
    profile = str(tmp_path / "prof")
    asyncio.run(
        HybridSystem().run_remote(
            "taobao",
            "x",
            mode="cdp",
            cdp_endpoint="http://127.0.0.1:9333",
            profile_dir=profile,
        )
    )
    kwargs = captured["kwargs"]
    assert captured["site"] == "taobao"
    assert kwargs["mode"] == "cdp"
    assert kwargs["headless"] is False
    assert kwargs["cdp_endpoint"] == "http://127.0.0.1:9333"
    assert kwargs["profile_dir"] == profile


# ---------------------------------------------------------------- AC3.4 real Edge over CDP


def test_ac3_4_cdp_session_leaves_user_browser_and_preopened_tab_alone(tmp_path):
    pytest.importorskip("playwright.async_api")
    msedge = _find_msedge()
    if msedge is None:
        pytest.skip("msedge.exe not found")

    port = _free_port()
    proc = subprocess.Popen(
        [
            msedge,
            "--headless=new",
            f"--remote-debugging-port={port}",
            f"--user-data-dir={tmp_path / 'edge'}",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    server = None
    try:
        endpoint = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 20
        ready = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                _http_json(f"{endpoint}/json/version")
                pages = _http_json(f"{endpoint}/json/list")
                if any(p.get("type") == "page" and p.get("url") == "about:blank" for p in pages):
                    ready = True
                    break
            except Exception:
                pass
            time.sleep(0.3)
        if not ready:
            pytest.skip("test-owned Edge did not expose a CDP endpoint with an about:blank tab in 20s")

        server = LocalShopServer().start()
        base_url = server.base_url
        session = BrowserSession(
            site_name="t",
            mode="cdp",
            cdp_endpoint=endpoint,
            allow_cdp=True,
            min_action_interval=0,
        )

        async def flow() -> str:
            await session.open_session()
            try:
                await session.goto(base_url + "/")
                return session.page.url
            finally:
                await session.close()

        landed = asyncio.run(flow())
        assert landed.startswith(base_url)

        # The user's browser must survive the session.
        assert proc.poll() is None
        assert _http_json(f"{endpoint}/json/version")

        def own_pages_gone() -> bool:
            listing = _http_json(f"{endpoint}/json/list")
            return not any(p.get("type") == "page" and str(p.get("url", "")).startswith(base_url) for p in listing)

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not own_pages_gone():
            time.sleep(0.2)

        listing = _http_json(f"{endpoint}/json/list")
        page_urls = [p.get("url") for p in listing if p.get("type") == "page"]
        assert "about:blank" in page_urls
        assert not any(str(url).startswith(base_url) for url in page_urls)
        assert proc.poll() is None
    finally:
        if server is not None:
            server.stop()
        _stop_process_tree(proc)


# ---------------------------------------------------------------- AC3.5 persistent profile keeps cookies


def test_ac3_5_persistent_profile_keeps_cookie_across_sessions(tmp_path):
    pytest.importorskip("playwright.async_api")
    profile = tmp_path / "prof"
    server = LocalShopServer().start()
    try:
        base_url = server.base_url

        def make_session() -> BrowserSession:
            return BrowserSession(
                site_name="t",
                mode="persistent",
                profile_dir=str(profile),
                headless=True,
                min_action_interval=0,
            )

        async def write_cookie() -> None:
            session = make_session()
            try:
                await session.open_session()
            except Exception as exc:
                if any(key in str(exc).lower() for key in BROWSER_HINTS):
                    pytest.skip(f"browser unavailable: {exc}")
                raise
            try:
                await session.goto(base_url + "/")
                await session.page.evaluate("document.cookie='ar035=persist; max-age=86400; path=/'")
            finally:
                await session.close()

        async def read_cookie() -> str:
            session = make_session()
            await session.open_session()
            try:
                await session.goto(base_url + "/")
                return await session.page.evaluate("document.cookie")
            finally:
                await session.close()

        asyncio.run(write_cookie())
        assert profile.exists()
        assert "ar035=persist" in asyncio.run(read_cookie())
    finally:
        server.stop()
