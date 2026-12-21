# Copyright (c) Microsoft Corporation.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import importlib.util
import json
import os
import signal
import subprocess
import sys
from typing import Optional
from xml.etree import ElementTree
import zipfile

import pytest

from tests.conftest import HTTPTestServer
from tests.utils import attach_snapshot_resume


@pytest.fixture
def pytester(pytester: pytest.Pytester) -> pytest.Pytester:
    # Pytester internally in their constructor overrides the HOME and USERPROFILE env variables. This confuses Chromium hence we unset them.
    # See https://github.com/pytest-dev/pytest/blob/83536b4b0074ca35d90933d3ad46cb6efe7f5145/src/_pytest/pytester.py#L704-L705
    os.environ.pop("HOME", None)
    os.environ.pop("USERPROFILE", None)
    return pytester


@pytest.fixture(autouse=True)
def _add_ini_asyncio(request: pytest.FixtureRequest, testdir: pytest.Testdir) -> None:
    if "no_add_ini" in request.keywords:
        return
    testdir.makefile(
        ".ini",
        pytest="""
        [pytest]
        addopts = -p no:playwright -p no:rerunfailures -p no:html
        asyncio_default_test_loop_scope = session
        asyncio_default_fixture_loop_scope = session
    """,
    )


@pytest.mark.no_add_ini
def test_sync_async_incompatibility(testdir: pytest.Testdir) -> None:
    # This test needs to load both playwright and playwright-asyncio plugins
    # to trigger the incompatibility check
    testdir.makefile(
        ".ini",
        pytest="""
        [pytest]
        addopts = --maxfail=1
        asyncio_default_test_loop_scope = session
        asyncio_default_fixture_loop_scope = session
    """,
    )
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_foo():
            pass
    """
    )
    # Explicitly load both plugins to trigger the incompatibility
    result = testdir.runpytest(
        "-p",
        "pytest_playwright.pytest_playwright",
        "-p",
        "pytest_playwright_asyncio.pytest_playwright",
    )
    assert result.ret != 0
    output = "\n".join(result.outlines + result.errlines)
    assert (
        "pytest-playwright and pytest-playwright-asyncio are not compatible. Please use only one of them."
        in output
    )


def test_default(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        async def test_default(page, browser_name):
            assert browser_name == "chromium"
            user_agent = await page.evaluate("window.navigator.userAgent")
            assert "HeadlessChrome" in user_agent
            await page.set_content('<span id="foo">bar</span>')
            assert await page.query_selector("#foo")
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=1)


def test_slowmo(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        from time import monotonic
        import pytest
        @pytest.mark.asyncio
        async def test_slowmo(page):
            email = "test@test.com"
            await page.set_content("<input type='text'/>")
            start_time = monotonic()
            await page.type("input", email)
            end_time = monotonic()
            assert end_time - start_time >= 1
            assert end_time - start_time < 2
    """
    )
    result = testdir.runpytest("--browser", "chromium", "--slowmo", "1000")
    result.assert_outcomes(passed=1)


@pytest.mark.parametrize(
    "channel",
    [
        "chrome",
        "msedge",
    ],
)
def test_browser_channel(channel: str, testdir: pytest.Testdir) -> None:
    if channel == "msedge" and sys.platform == "linux":
        pytest.skip("msedge not supported on linux")
    testdir.makepyfile(
        f"""
        import pytest

        @pytest.mark.asyncio
        async def test_browser_channel(page, browser_name, browser_channel):
            assert browser_name == "chromium"
            assert browser_channel == "{channel}"
    """
    )
    result = testdir.runpytest("--browser-channel", channel)
    result.assert_outcomes(passed=1)


def test_browser_type_launch_args_indirect_parametrization(
    testdir: pytest.Testdir,
) -> None:
    # https://github.com/microsoft/playwright-pytest/issues/205
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.parametrize(
            "browser_type_launch_args",
            [{"args": ["--user-agent=UA1"]}, {"args": ["--user-agent=UA2"]}],
            ids=["ua1", "ua2"],
            indirect=True,
        )
        @pytest.mark.asyncio
        async def test_custom(page, browser_type_launch_args):
            user_agent = browser_type_launch_args["args"][0].split("=")[1]
            assert await page.evaluate("navigator.userAgent") == user_agent

        @pytest.mark.asyncio
        async def test_default(page):
            assert await page.evaluate("navigator.userAgent") not in ["UA1", "UA2"]
    """
    )
    result = testdir.runpytest("--browser", "chromium")
    result.assert_outcomes(passed=3)

    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.parametrize("browser_type_launch_args", ["--headed"], indirect=True)
        @pytest.mark.asyncio
        async def test_invalid(page):
            pass
    """
    )
    result = testdir.runpytest("--browser", "chromium")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(
        [
            "*browser_type_launch_args expects a mapping of launch options, got str: '--headed'*"
        ]
    )


def test_invalid_browser_channel(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        async def test_browser_channel(page, browser_name, browser_channel):
            assert browser_name == "chromium"
    """
    )
    result = testdir.runpytest("--browser-channel", "not-exists")
    result.assert_outcomes(errors=1)
    assert "Unsupported chromium channel" in "\n".join(result.outlines)


def test_multiple_browsers(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_multiple_browsers(page):
            await page.set_content('<span id="foo">bar</span>')
            assert page.query_selector("#foo")
    """
    )
    result = testdir.runpytest(
        "--browser", "chromium", "--browser", "firefox", "--browser", "webkit"
    )
    result.assert_outcomes(passed=3)


def test_browser_parametrization_keeps_module_order(testdir: pytest.Testdir) -> None:
    # https://github.com/microsoft/playwright-pytest/issues/304
    testdir.makepyfile(
        test_a="""
        import pytest

        @pytest.mark.parametrize("param", ["a1", "a2"])
        @pytest.mark.asyncio
        async def test_a(page, param):
            pass
    """,
        test_b="""
        import pytest

        @pytest.mark.parametrize("param", ["b1", "b2"])
        @pytest.mark.asyncio
        async def test_b(page, param):
            pass
    """,
    )
    result = testdir.runpytest(
        "--collect-only", "-q", "--browser", "chromium", "--browser", "firefox"
    )
    assert result.ret == 0
    assert [line for line in result.outlines if "::" in line] == [
        "test_a.py::test_a[chromium-a1]",
        "test_a.py::test_a[chromium-a2]",
        "test_b.py::test_b[chromium-b1]",
        "test_b.py::test_b[chromium-b2]",
        "test_a.py::test_a[firefox-a1]",
        "test_a.py::test_a[firefox-a2]",
        "test_b.py::test_b[firefox-b1]",
        "test_b.py::test_b[firefox-b2]",
    ]


def test_multiple_browsers_with_overridden_page_fixture(
    testdir: pytest.Testdir,
) -> None:
    # Overriding the "page" fixture must not disable running the test against
    # each requested browser.
    # https://github.com/microsoft/playwright-pytest/issues/172
    testdir.makepyfile(
        """
        import pytest

        @pytest.fixture
        def page(page):
            yield page

        def test_a(page):
            pass
    """
    )
    result = testdir.runpytest(
        "--collect-only", "-q", "--browser", "chromium", "--browser", "firefox"
    )
    assert result.ret == 0
    result.stdout.fnmatch_lines(["*test_a*chromium*", "*test_a*firefox*"])


def test_browser_context_args(testdir: pytest.Testdir) -> None:
    testdir.makeconftest(
        """
        import pytest
        @pytest.fixture(scope="session")
        def browser_context_args():
            return {"user_agent": "foobar"}
    """,
    )
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_browser_context_args(page):
            assert await page.evaluate("window.navigator.userAgent") == "foobar"
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=1)


def test_user_defined_browser_context_args(testdir: pytest.Testdir) -> None:
    testdir.makeconftest(
        """
        import pytest

        @pytest.fixture(scope="session")
        def browser_context_args():
            return {"user_agent": "foobar"}
    """,
    )
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.browser_context_args(user_agent="overwritten", locale="new-locale")
        @pytest.mark.asyncio
        async def test_browser_context_args(page):
            assert await page.evaluate("window.navigator.userAgent") == "overwritten"
            assert await page.evaluate("window.navigator.languages") == ["new-locale"]
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=1)


def test_user_defined_browser_context_args_clear_again(testdir: pytest.Testdir) -> None:
    testdir.makeconftest(
        """
        import pytest

        @pytest.fixture(scope="session")
        def browser_context_args():
            return {"user_agent": "foobar"}
    """,
    )
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.browser_context_args(user_agent="overwritten")
        @pytest.mark.asyncio
        async def test_browser_context_args(page):
            assert await page.evaluate("window.navigator.userAgent") == "overwritten"

        @pytest.mark.asyncio
        async def test_browser_context_args2(page):
            assert await page.evaluate("window.navigator.userAgent") == "foobar"
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=2)


def test_chromium(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_is_chromium(page, browser_name, is_chromium, is_firefox, is_webkit):
            assert browser_name == "chromium"
            assert is_chromium
            assert is_firefox is False
            assert is_webkit is False
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=1)


def test_firefox(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_is_firefox(page, browser_name, is_chromium, is_firefox, is_webkit):
            assert browser_name == "firefox"
            assert is_chromium is False
            assert is_firefox
            assert is_webkit is False
        """
    )
    result = testdir.runpytest("--browser", "firefox")
    result.assert_outcomes(passed=1)


def test_webkit(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_is_webkit(page, browser_name, is_chromium, is_firefox, is_webkit):
            assert browser_name == "webkit"
            assert is_chromium is False
            assert is_firefox is False
            assert is_webkit
    """
    )
    result = testdir.runpytest("--browser", "webkit")
    result.assert_outcomes(passed=1)


def test_goto(testdir: pytest.Testdir, test_server: HTTPTestServer) -> None:
    testdir.makepyfile(
        f"""
        import pytest
        @pytest.mark.asyncio
        async def test_base_url(page, base_url):
            assert base_url == "{test_server.PREFIX}"
            await page.goto("/foobar")
            assert page.url == "{test_server.PREFIX}/foobar"
            await page.goto("{test_server.CROSS_PROCESS_PREFIX}")
            assert page.url == "{test_server.CROSS_PROCESS_PREFIX}/"
    """
    )
    result = testdir.runpytest("--base-url", test_server.PREFIX)
    result.assert_outcomes(passed=1)


def test_base_url_via_fixture(
    testdir: pytest.Testdir, test_server: HTTPTestServer
) -> None:
    testdir.makepyfile(
        f"""
        import pytest

        @pytest.fixture(scope="session")
        def base_url():
            return "{test_server.PREFIX}"

        @pytest.mark.asyncio
        async def test_base_url(page, base_url):
            assert base_url == "{test_server.PREFIX}"
            await page.goto("/foobar")
            assert page.url == "{test_server.PREFIX}/foobar"
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=1)


@pytest.mark.parametrize("source", ["option", "ini", "env", "none"])
def test_base_url_without_pytest_base_url(
    testdir: pytest.Testdir,
    test_server: HTTPTestServer,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
) -> None:
    # https://github.com/microsoft/playwright-pytest/issues/311
    args = ["-p", "no:base_url"]
    if source == "option":
        args += ["--base-url", test_server.PREFIX]
    elif source == "ini":
        args += ["-o", f"base_url={test_server.PREFIX}"]
    elif source == "env":
        monkeypatch.setenv("PYTEST_BASE_URL", test_server.PREFIX)
    expected = None if source == "none" else test_server.PREFIX
    testdir.makepyfile(
        f"""
        import pytest

        @pytest.mark.asyncio
        async def test_base_url(page, base_url):
            assert base_url == {expected!r}
            await page.goto("{test_server.PREFIX}/foobar")
            if base_url:
                await page.goto("/foobar")
                assert page.url == "{test_server.PREFIX}/foobar"
    """
    )
    result = testdir.runpytest(*args)
    # The fallback fixture must not trip pytest's deprecations, see
    # https://github.com/microsoft/playwright-pytest/issues/341
    result.assert_outcomes(passed=1, warnings=0)


def test_base_url_without_plugin_autoload(
    testdir: pytest.Testdir,
    test_server: HTTPTestServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Only plugins that are actually loaded count, not installed ones.
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    testdir.makepyfile(
        f"""
        import pytest

        @pytest.mark.asyncio
        async def test_base_url(page, base_url):
            assert base_url == "{test_server.PREFIX}"
            await page.goto("/foobar")
            assert page.url == "{test_server.PREFIX}/foobar"
    """
    )
    playwright_plugin = [
        "-p",
        "pytest_playwright_asyncio.pytest_playwright",
        "-p",
        "pytest_asyncio.plugin",
    ]
    plugin_sets = [playwright_plugin]
    if importlib.util.find_spec("pytest_base_url") is not None:
        # Loaded explicitly, in either order and under either name, pytest-base-url
        # provides the option instead.
        plugin_sets += [
            playwright_plugin + ["-p", "base_url"],
            ["-p", "base_url"] + playwright_plugin,
            playwright_plugin + ["-p", "pytest_base_url.plugin"],
        ]
    for plugins in plugin_sets:
        result = testdir.runpytest(*plugins, "--base-url", test_server.PREFIX)
        result.assert_outcomes(passed=1)


def test_skip_browsers(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.skip_browser("firefox")
        @pytest.mark.asyncio
        async def test_base_url(page, browser_name):
            assert browser_name in ["chromium", "webkit"]
    """
    )
    result = testdir.runpytest(
        "--browser", "chromium", "--browser", "firefox", "--browser", "webkit"
    )
    result.assert_outcomes(passed=2, skipped=1)


def test_only_browser(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.only_browser("firefox")
        @pytest.mark.asyncio
        async def test_base_url(page, browser_name):
            assert browser_name == "firefox"
    """
    )
    result = testdir.runpytest(
        "--browser", "chromium", "--browser", "firefox", "--browser", "webkit"
    )
    result.assert_outcomes(passed=1, skipped=2)


def test_parameterization(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_all_browsers(page):
            pass

        @pytest.mark.asyncio
        async def test_without_browser():
            pass
    """
    )
    result = testdir.runpytest(
        "--verbose",
        "--browser",
        "chromium",
        "--browser",
        "firefox",
        "--browser",
        "webkit",
    )
    result.assert_outcomes(passed=4)
    assert "test_without_browser PASSED" in "\n".join(result.outlines)


def test_xdist(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_a(page):
            await page.set_content('<span id="foo">a</span>')
            await page.wait_for_timeout(200)
            assert page.query_selector("#foo")

        @pytest.mark.asyncio
        async def test_b(page):
            await page.wait_for_timeout(2000)
            await page.set_content('<span id="foo">a</span>')
            assert page.query_selector("#foo")

        @pytest.mark.asyncio
        async def test_c(page):
            await page.set_content('<span id="foo">a</span>')
            await page.wait_for_timeout(200)
            assert page.query_selector("#foo")

        @pytest.mark.asyncio
        async def test_d(page):
            await page.set_content('<span id="foo">a</span>')
            await page.wait_for_timeout(200)
            assert page.query_selector("#foo")
    """
    )
    result = testdir.runpytest(
        "--verbose",
        "--browser",
        "chromium",
        "--browser",
        "firefox",
        "--browser",
        "webkit",
        "--numprocesses",
        "2",
    )
    result.assert_outcomes(passed=12)
    assert "gw0" in "\n".join(result.outlines)
    assert "gw1" in "\n".join(result.outlines)


def test_xdist_should_not_print_any_warnings(testdir: pytest.Testdir) -> None:
    original = os.environ.get("PYTHONWARNINGS")
    os.environ["PYTHONWARNINGS"] = "always"
    try:
        testdir.makepyfile(
            """
            import pytest

            @pytest.mark.asyncio
            async def test_default(page):
                pass
        """
        )
        result = testdir.runpytest(
            "--numprocesses",
            "2",
        )
        result.assert_outcomes(passed=1)
        assert "ResourceWarning" not in "".join(result.stderr.lines)
    finally:
        if original is not None:
            os.environ["PYTHONWARNINGS"] = original
        else:
            del os.environ["PYTHONWARNINGS"]


def test_headed(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_base_url(page, browser_name):
            user_agent = await page.evaluate("window.navigator.userAgent")
            assert "HeadlessChrome" not in user_agent
    """
    )
    result = testdir.runpytest("--browser", "chromium", "--headed")
    result.assert_outcomes(passed=1)


@pytest.mark.parametrize(
    "display_env, args, headless",
    [
        pytest.param({"DISPLAY": ":99"}, [], False, id="x11"),
        pytest.param({"WAYLAND_DISPLAY": "wayland-0"}, [], False, id="wayland"),
        pytest.param({}, [], None, id="no-display"),
        pytest.param({}, ["--headed"], False, id="no-display-headed"),
    ],
)
def test_vscode_debugger_launches_headed_only_with_display(
    testdir: pytest.Testdir,
    monkeypatch: pytest.MonkeyPatch,
    display_env: dict,
    args: list,
    headless: Optional[bool],
) -> None:
    # https://github.com/microsoft/playwright-pytest/issues/122
    if not display_env and not args and sys.platform in ("darwin", "win32"):
        pytest.skip("display detection only applies to Linux and other Unixes")
    for name in ("DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in display_env.items():
        monkeypatch.setenv(name, value)
    # A real debugger cannot attach to the pytester subprocess, so the conftest
    # fakes the two signals the plugin checks: the VS Code launcher in argv[0]
    # and an attached pydevd debugger.
    testdir.makeconftest(
        """
        import sys
        import types

        sys.argv[0] = "/home/user/.vscode/extensions/ms-python.python-2026.1.0/python_files/run_pytest_script.py"
        sys.modules["pydevd"] = types.SimpleNamespace(
            get_global_debugger=lambda: types.SimpleNamespace(is_attached=lambda: True)
        )
    """
    )
    testdir.makepyfile(
        f"""
        def test_launch_args(browser_type_launch_args):
            assert browser_type_launch_args.get("headless") is {headless!r}
    """
    )
    result = testdir.runpytest(*args)
    result.assert_outcomes(passed=1)


def test_invalid_browser_name(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        async def test_base_url(page):
            pass
    """
    )
    result = testdir.runpytest("--browser", "test123")
    assert any(["--browser: invalid choice" in line for line in result.errlines])


def test_browser_context_args_device(testdir: pytest.Testdir) -> None:
    testdir.makeconftest(
        """
        import pytest

        @pytest.fixture(scope="session")
        def browser_context_args(browser_context_args, playwright):
            iphone_11 = playwright.devices['iPhone 11 Pro']
            return {**browser_context_args, **iphone_11}
    """,
    )
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_browser_context_args(page):
            assert "iPhone" in await page.evaluate("window.navigator.userAgent")
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=1)


def test_launch_persistent_context_session(testdir: pytest.Testdir) -> None:
    testdir.makeconftest(
        """
        import pytest_asyncio
        from playwright.sync_api import BrowserType
        from typing import Dict

        @pytest_asyncio.fixture(scope="session")
        async def context(
            browser_type: BrowserType,
            browser_type_launch_args: Dict,
            browser_context_args: Dict
        ):
            context = await browser_type.launch_persistent_context("./foobar", **{
                **browser_type_launch_args,
                **browser_context_args,
                "locale": "de-DE",
            })
            yield context
            await context.close()
    """,
    )
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_browser_context_args(page):
            assert await page.evaluate("navigator.language") == "de-DE"
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=1)


def test_context_page_on_session_level(testdir: pytest.Testdir) -> None:
    testdir.makeconftest(
        """
        import pytest
        from playwright.sync_api import Browser, BrowserContext
        from typing import Dict
        import pytest_asyncio

        @pytest_asyncio.fixture(scope="session")
        async def context(
            browser: Browser,
            browser_context_args: Dict
        ):
            context = await browser.new_context(**{
                **browser_context_args,
            })
            yield context
            await context.close()

        @pytest_asyncio.fixture(scope="session")
        async def page(
            context: BrowserContext,
        ):
            page = await context.new_page()
            yield page
    """,
    )
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_a(page):
            await page.goto("data:text/html,<div>B</div>")
            assert await page.text_content("div") == "B"

        @pytest.mark.asyncio
        async def test_b(page):
            assert await page.text_content("div") == "B"
        """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=2)


def test_launch_persistent_context_function(testdir: pytest.Testdir) -> None:
    testdir.makeconftest(
        """
        import pytest
        from playwright.sync_api import BrowserType
        import pytest_asyncio
        from typing import Dict

        @pytest_asyncio.fixture
        async def context(
            browser_type: BrowserType,
            browser_type_launch_args: Dict,
            browser_context_args: Dict
        ):
            context = await browser_type.launch_persistent_context("./foobar", **{
                **browser_type_launch_args,
                **browser_context_args,
                "locale": "de-DE",
            })
            yield context
            await context.close()
    """,
    )
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_browser_context_args(page):
            assert await page.evaluate("navigator.language") == "de-DE"
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=1)


def test_device_emulation(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_device_emulation(page, device):
            assert device == 'iPhone 11 Pro'
            assert "iPhone" in await page.evaluate("window.navigator.userAgent")
    """
    )
    result = testdir.runpytest("--device", "iPhone 11 Pro")
    result.assert_outcomes(passed=1)


def test_rep_call_keyboard_interrupt(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        async def test_rep_call(page):
            assert await page.evaluate("1 + 1") == 2
            raise KeyboardInterrupt
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=0, failed=0, skipped=0)


def test_artifacts_by_default_it_should_not_store_anything(
    testdir: pytest.Testdir,
) -> None:
    testdir.makepyfile(
        """
        import pytest
        pytest.mark.asyncio
        @pytest.mark.asyncio
        async def test_passing(page):
            assert 2 == await page.evaluate("1 + 1")

        @pytest.mark.asyncio
        async def test_failing(page):
            raise Exception("Failed")
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=1, failed=1)
    for dir in testdir.tmpdir.listdir():
        assert dir.basename != "test-results"


def test_artifacts_new_folder_on_run(
    testdir: pytest.Testdir,
) -> None:
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    os.mkdir(os.path.join(test_results_dir))
    with open(os.path.join(test_results_dir, "example.json"), "w") as f:
        f.write("foo")

    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_passing(page):
            assert 2 == await page.evaluate("1 + 1")
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=1)
    for dir in testdir.tmpdir.listdir():
        assert dir.basename != "test-results"


def test_artifacts_should_store_everything_if_on(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_passing(page, output_path):
            print(f"\\n\\noutput_path = {output_path}\\n\\n")
            assert 2 == await page.evaluate("1 + 1")

        @pytest.mark.asyncio
        async def test_failing(page, output_path):
            print(f"\\n\\noutput_path = {output_path}\\n\\n")
            raise Exception("Failed")
    """
    )
    result = testdir.runpytest(
        "--screenshot", "on", "--video", "on", "--tracing", "on", "-s"
    )
    result.assert_outcomes(passed=1, failed=1)
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    _assert_folder_structure(
        test_results_dir,
        """
- test-artifacts-should-store-everything-if-on-py-test-failing-chromium:
  - test-failed-1.png
  - trace.zip
  - video.webm
- test-artifacts-should-store-everything-if-on-py-test-passing-chromium:
  - test-finished-1.png
  - trace.zip
  - video.webm
""",
    )
    output_path = str(testdir.tmpdir)
    output_paths = [
        line[14:] for line in result.outlines if f"output_path = {output_path}" in line
    ]
    assert output_paths == [
        testdir.tmpdir.join(
            "test-results/test-artifacts-should-store-everything-if-on-py-test-passing-chromium"
        ).strpath,
        testdir.tmpdir.join(
            "test-results/test-artifacts-should-store-everything-if-on-py-test-failing-chromium"
        ).strpath,
    ]


def test_artifacts_retain_on_failure(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        @pytest.mark.asyncio
        async def test_passing(page):
            assert 2 == await page.evaluate("1 + 1")

        @pytest.mark.asyncio
        async def test_failing(page):
            raise Exception("Failed")
    """
    )
    result = testdir.runpytest(
        "--screenshot",
        "only-on-failure",
        "--video",
        "retain-on-failure",
        "--tracing",
        "retain-on-failure",
    )
    result.assert_outcomes(passed=1, failed=1)
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    _assert_folder_structure(
        test_results_dir,
        """
- test-artifacts-retain-on-failure-py-test-failing-chromium:
  - test-failed-1.png
  - trace.zip
  - video.webm
""",
    )


def test_artifacts_retain_on_failure_when_fixture_fails(
    testdir: pytest.Testdir,
) -> None:
    # https://github.com/microsoft/playwright-pytest/issues/117
    testdir.makepyfile(
        """
        import pytest
        import pytest_asyncio

        @pytest_asyncio.fixture
        async def failing_setup(page):
            await page.goto("data:text/html,<div>setup</div>")
            raise Exception("setup failed")

        @pytest_asyncio.fixture
        async def failing_teardown(page):
            yield page
            raise Exception("teardown failed")

        @pytest_asyncio.fixture
        async def skipping_setup(page):
            await page.goto("data:text/html,<div>skip</div>")
            pytest.skip("skipped from a fixture")

        @pytest.mark.asyncio
        async def test_passing(page):
            assert 2 == await page.evaluate("1 + 1")

        @pytest.mark.asyncio
        async def test_setup_fails(failing_setup):
            pass

        @pytest.mark.asyncio
        async def test_teardown_fails(failing_teardown):
            await failing_teardown.goto("data:text/html,<div>teardown</div>")

        @pytest.mark.asyncio
        async def test_setup_skips(skipping_setup):
            pass
    """
    )
    result = testdir.runpytest(
        "--screenshot",
        "only-on-failure",
        "--video",
        "retain-on-failure",
        "--tracing",
        "retain-on-failure",
    )
    result.assert_outcomes(passed=2, errors=2, skipped=1)
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    # Nothing is kept for the skipped test.
    _assert_folder_structure(
        test_results_dir,
        """
- test-artifacts-retain-on-failure-when-fixture-fails-py-test-setup-fails-chromium:
  - test-failed-1.png
  - trace.zip
  - video.webm
- test-artifacts-retain-on-failure-when-fixture-fails-py-test-teardown-fails-chromium:
  - test-failed-1.png
  - trace.zip
  - video.webm
""",
    )


def test_artifact_errors_are_reported_as_teardown_errors(
    testdir: pytest.Testdir,
) -> None:
    # Artifacts are moved to the output folder in pytest_runtest_makereport; an
    # error there is reported for the test instead of aborting the session.
    testdir.makeconftest(
        """
        import shutil

        def _move(*args, **kwargs):
            raise OSError("disk full")

        shutil.move = _move
    """
    )
    testdir.makepyfile(
        """
        import pytest
        import pytest_asyncio

        @pytest_asyncio.fixture
        async def failing_teardown(page):
            yield page
            raise Exception("teardown failed")

        @pytest.mark.asyncio
        async def test_passing(page):
            pass

        @pytest.mark.asyncio
        async def test_teardown_fails(failing_teardown):
            pass
    """
    )
    result = testdir.runpytest("--tracing", "on")
    result.assert_outcomes(passed=2, errors=2)
    result.stdout.fnmatch_lines(
        [
            "*ERROR at teardown of test_passing*",
            "*OSError: disk full*",
            # The fixture's error remains the main one.
            "*ERROR at teardown of test_teardown_fails*",
            "*Exception: teardown failed*",
            "*Playwright artifacts error*",
            "*OSError: disk full*",
        ]
    )


def test_artifacts_are_kept_per_rerun_attempt(testdir: pytest.Testdir) -> None:
    # https://github.com/microsoft/playwright-pytest/issues/210
    testdir.makepyfile(
        """
        import pytest

        attempts = 0

        @pytest.mark.asyncio
        async def test_flaky(page):
            global attempts
            attempts += 1
            await page.set_content("<div>attempt " + str(attempts) + "</div>")
            assert attempts == 3
    """
    )
    result = testdir.runpytest(
        "-p",
        "rerunfailures",
        "--reruns",
        "2",
        "--screenshot",
        "on",
        "--video",
        "on",
        "--tracing",
        "retain-on-failure",
    )
    result.assert_outcomes(passed=1)
    assert result.parseoutcomes()["rerun"] == 2
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    _assert_folder_structure(
        test_results_dir,
        """
- test-artifacts-are-kept-per-rerun-attempt-py-test-flaky-chromium:
  - test-failed-1.png
  - trace.zip
  - video.webm
- test-artifacts-are-kept-per-rerun-attempt-py-test-flaky-chromium-retry1:
  - test-failed-1.png
  - trace.zip
  - video.webm
- test-artifacts-are-kept-per-rerun-attempt-py-test-flaky-chromium-retry2:
  - test-finished-1.png
  - video.webm
""",
    )


def test_artifacts_are_attached_to_reports(testdir: pytest.Testdir) -> None:
    # https://github.com/microsoft/playwright-pytest/issues/121
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        async def test_passing(page):
            await page.set_content("<div>hello</div>")

        @pytest.mark.asyncio
        async def test_failing(page, new_context):
            await page.set_content("<div>hello</div>")
            second_page = await (await new_context()).new_page()
            await second_page.set_content("<div>second</div>")
            raise Exception("Failed")
    """
    )
    options = [
        "--screenshot",
        "only-on-failure",
        "--video",
        "retain-on-failure",
        "--tracing",
        "retain-on-failure",
    ]
    folder_name = "test-artifacts-are-attached-to-reports-py-test-failing-chromium"
    # The failing test has two contexts, so two artifacts of each kind.
    files = [
        ("screenshot", "test-failed-1.png"),
        ("screenshot", "test-failed-2.png"),
        ("trace", "trace-1.zip"),
        ("trace", "trace-2.zip"),
        ("video", "video-1.webm"),
        ("video", "video-2.webm"),
    ]

    # JUnit XML: a property per artifact, relative to the invocation directory.
    result = testdir.runpytest(*options, "--junitxml", "junit.xml")
    result.assert_outcomes(passed=1, failed=1)
    junit = ElementTree.parse(str(testdir.tmpdir.join("junit.xml")))
    properties = [
        (prop.get("name"), prop.get("value")) for prop in junit.iter("property")
    ]
    assert properties == [
        (f"playwright_{kind}", os.path.join("test-results", folder_name, name))
        for kind, name in files
    ]

    # pytest-html: linked relative to the report, nothing copied into its assets.
    html_report = os.path.join("report", "index.html")
    result = testdir.runpytest(*options, "-p", "html", "--html", html_report)
    result.assert_outcomes(passed=1, failed=1)
    report = testdir.tmpdir.join(html_report).read()
    for _, name in files:
        assert f"../test-results/{folder_name}/{name}" in report
    assets = testdir.tmpdir.join("report", "assets").listdir()
    assert [asset.basename for asset in assets] == ["style.css"]

    # A self-contained report embeds screenshots and videos.
    result = testdir.runpytest(
        *options, "-p", "html", "--html", html_report, "--self-contained-html"
    )
    result.assert_outcomes(passed=1, failed=1)
    report = testdir.tmpdir.join(html_report).read()
    assert f"../test-results/{folder_name}/trace-1.zip" in report
    assert "data:image/png;base64," in report
    assert "data:video/webm;base64," in report


def test_traces_api_request_contexts(
    testdir: pytest.Testdir, test_server: HTTPTestServer
) -> None:
    # https://github.com/microsoft/playwright-pytest/issues/137
    testdir.makeconftest(
        f"""
        import pytest_asyncio

        @pytest_asyncio.fixture(scope="session")
        async def api_request_context(playwright):
            context = await playwright.request.new_context(base_url="{test_server.PREFIX}")
            yield context
            await context.dispose()

        @pytest_asyncio.fixture
        async def function_api_request_context(playwright):
            context = await playwright.request.new_context(base_url="{test_server.PREFIX}")
            yield context
            await context.dispose()
    """
    )
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        async def test_session_context_1(api_request_context):
            await api_request_context.get("/one")

        @pytest.mark.asyncio
        async def test_session_context_2(api_request_context):
            await api_request_context.get("/two")

        @pytest.mark.asyncio
        async def test_function_context(function_api_request_context):
            await function_api_request_context.get("/three")

        @pytest.mark.asyncio
        async def test_unused_function_context(function_api_request_context):
            pass

        @pytest.mark.asyncio
        async def test_page_and_api_context(page, api_request_context):
            await page.set_content("<div>hello</div>")
            await api_request_context.get("/five")

        @pytest.mark.asyncio
        async def test_instrumented_only_with_tracing(playwright, pytestconfig):
            instrumented = playwright.request.new_context.__name__ != "new_context"
            assert instrumented == (pytestconfig.getoption("--tracing") != "off")

        @pytest.mark.asyncio
        async def test_failing(api_request_context):
            await api_request_context.get("/four")
            raise Exception("Failed")
    """
    )
    _assert_api_request_traces(testdir)


def test_should_work_with_test_names_which_exceeds_256_characters(
    testdir: pytest.Testdir,
) -> None:
    long_test_name = "abcdefghijklmnopqrstuvwxyz" * 100
    testdir.makepyfile(
        f"""
        import pytest
        @pytest.mark.asyncio
        async def test_{long_test_name}(page):
            pass
    """
    )
    result = testdir.runpytest("--tracing", "on")
    result.assert_outcomes(passed=1, failed=0)
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    _assert_folder_structure(
        test_results_dir,
        """
- test-should-work-with-test-names-which-exceeds-256-characters-py-test-abcdefghijklmnopqrstuvwxyzabcd-23f2441-nopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyz-chromium:
  - trace.zip
""",
    )


def _make_folder_list(root: str, level: int = 0) -> str:
    if not os.path.exists(root):
        return ""
    tree = []
    for entry in sorted(os.scandir(root), key=lambda e: e.name):
        prefix = f"{'  ' * level}- "
        if entry.is_dir():
            tree.append(f"{prefix}{entry.name}:\n")
            tree.append(_make_folder_list(entry.path, level + 1))
        else:
            tree.append(f"{prefix}{entry.name}\n")
    return "".join(tree)


def _assert_folder_structure(root: str, expected: str) -> None:
    __tracebackhide__ = True
    actual = _make_folder_list(root)
    if actual.strip() != expected.strip():
        print("Actual:")
        print(actual)
        print("Expected:")
        print(expected)
        raise AssertionError("Actual tree does not match expected tree")


def _assert_api_request_traces(testdir: pytest.Testdir) -> None:
    __tracebackhide__ = True
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    prefix = os.path.join(test_results_dir, "test-traces-api-request-contexts-py-test-")

    result = testdir.runpytest("--tracing", "on")
    result.assert_outcomes(passed=6, failed=1)
    _assert_folder_structure(
        test_results_dir,
        """
- test-traces-api-request-contexts-py-test-failing:
  - trace.zip
- test-traces-api-request-contexts-py-test-function-context:
  - trace.zip
- test-traces-api-request-contexts-py-test-page-and-api-context-chromium:
  - trace-1.zip
  - trace-2.zip
- test-traces-api-request-contexts-py-test-session-context-1:
  - trace.zip
- test-traces-api-request-contexts-py-test-session-context-2:
  - trace.zip
- test-traces-api-request-contexts-py-test-unused-function-context:
  - trace.zip
""",
    )
    # Each test gets a trace with only its own requests, including tests that
    # share a session-scoped context, and every trace is titled after its test.
    for name, urls in [
        ("session-context-1", ["/one"]),
        ("session-context-2", ["/two"]),
        ("function-context", ["/three"]),
        ("failing", ["/four"]),
        # A context the test created but did not use keeps its trace.
        ("unused-function-context", []),
    ]:
        assert _trace_request_urls(prefix + name + "/trace.zip") == urls
        assert _trace_title(prefix + name + "/trace.zip") == os.path.basename(
            prefix + name
        )
    # Browser trace first, then the API trace.
    folder = prefix + "page-and-api-context-chromium/"
    assert _trace_request_urls(folder + "trace-2.zip") == ["/five"]
    assert _trace_title(folder + "trace-1.zip") == _trace_title(folder + "trace-2.zip")
    assert _trace_title(folder + "trace-1.zip") == os.path.basename(folder[:-1])

    result = testdir.runpytest("--tracing", "retain-on-failure")
    result.assert_outcomes(passed=6, failed=1)
    _assert_folder_structure(
        test_results_dir,
        """
- test-traces-api-request-contexts-py-test-failing:
  - trace.zip
""",
    )

    result = testdir.runpytest()
    result.assert_outcomes(passed=6, failed=1)
    assert not os.path.exists(test_results_dir)


def _trace_events(trace_path: str) -> list:
    with zipfile.ZipFile(trace_path) as trace:
        return [json.loads(line) for line in trace.read("trace.trace").splitlines()]


def _trace_request_urls(trace_path: str) -> list:
    return [
        event["params"]["url"]
        for event in _trace_events(trace_path)
        if event["type"] == "before"
    ]


def _trace_title(trace_path: str) -> str:
    return next(
        event["title"]
        for event in _trace_events(trace_path)
        if event["type"] == "context-options"
    )


def test_is_able_to_set_expect_timeout_via_conftest(testdir: pytest.Testdir) -> None:
    testdir.makeconftest(
        """
        from playwright.async_api import expect
        expect.set_options(timeout=1111)
    """,
    )
    testdir.makepyfile(
        """
        from playwright.async_api import expect
        import pytest

        @pytest.mark.asyncio
        async def test_small_timeout(page):
            await page.goto("data:text/html,")
            await expect(page.locator("#A")).to_be_visible()
    """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=0, failed=1, skipped=0)
    result.stdout.fnmatch_lines("*AssertionError: Locator expected to be visible*")
    result.stdout.fnmatch_lines('*Expect "to_be_visible"*with timeout 1111ms*')


def test_artifact_collection_should_work_for_manually_created_contexts_keep_open(
    testdir: pytest.Testdir,
) -> None:
    testdir.makepyfile(
        """
        import pytest
        from pytest_playwright_asyncio import CreateContextCallback

        @pytest.mark.asyncio
        async def test_artifact_collection(browser, page, new_context: CreateContextCallback):
            await page.goto("data:text/html,<div>hello</div>")

            other_context = await new_context()
            other_context_page = await other_context.new_page()
            await other_context_page.goto("data:text/html,<div>hello</div>")
            await other_context_page.evaluate("new Promise(fulfill => requestAnimationFrame(() => requestAnimationFrame(fulfill)))")
        """
    )
    result = testdir.runpytest("--screenshot", "on", "--video", "on", "--tracing", "on")
    result.assert_outcomes(passed=1)
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    _assert_folder_structure(
        test_results_dir,
        """
- test-artifact-collection-should-work-for-manually-created-contexts-keep-open-py-test-artifact-collection-chromium:
  - test-finished-1.png
  - test-finished-2.png
  - trace-1.zip
  - trace-2.zip
  - video-1.webm
  - video-2.webm
""",
    )


def test_artifact_collection_should_work_for_manually_created_contexts_get_closed(
    testdir: pytest.Testdir,
) -> None:
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        async def test_artifact_collection(browser, page, new_context):
            await page.goto("data:text/html,<div>hello</div>")

            other_context = await new_context()
            other_context_page = await other_context.new_page()
            await other_context_page.goto("data:text/html,<div>hello</div>")
            await other_context_page.evaluate("new Promise(fulfill => requestAnimationFrame(() => requestAnimationFrame(fulfill)))")
            await other_context.close()
        """
    )
    result = testdir.runpytest("--video", "on", "--tracing", "on")
    result.assert_outcomes(passed=1)
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    _assert_folder_structure(
        test_results_dir,
        """
- test-artifact-collection-should-work-for-manually-created-contexts-get-closed-py-test-artifact-collection-chromium:
  - trace-1.zip
  - trace-2.zip
  - video-1.webm
  - video-2.webm
""",
    )


def test_context_can_be_closed_twice(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        async def test_close_twice(context):
            page = await context.new_page()
            await page.goto("data:text/html,<div>hello</div>")
            await context.close()
            await context.close()
        """
    )
    result = testdir.runpytest("--tracing", "on")
    result.assert_outcomes(passed=1)
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    _assert_folder_structure(
        test_results_dir,
        """
- test-context-can-be-closed-twice-py-test-close-twice-chromium:
  - trace.zip
""",
    )


def test_artifact_collection_should_work_for_manually_created_contexts_retain_on_failure_failed(
    testdir: pytest.Testdir,
) -> None:
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        async def test_artifact_collection(browser, page, new_context):
            await page.goto("data:text/html,<div>hello</div>")

            other_context = await new_context()
            other_context_page = await other_context.new_page()
            await other_context_page.goto("data:text/html,<div>hello</div>")

            raise Exception("Failed")
        """
    )
    result = testdir.runpytest(
        "--video", "retain-on-failure", "--tracing", "retain-on-failure"
    )
    result.assert_outcomes(failed=1)
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    _assert_folder_structure(
        test_results_dir,
        """
- test-artifact-collection-should-work-for-manually-created-contexts-retain-on-failure-failed-py-test-artifact-collection-chromium:
  - trace-1.zip
  - trace-2.zip
  - video-1.webm
  - video-2.webm
""",
    )


def test_artifact_collection_should_work_for_manually_created_contexts_retain_on_failure_pass(
    testdir: pytest.Testdir,
) -> None:
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        async def test_artifact_collection(browser, page, new_context):
            await page.goto("data:text/html,<div>hello</div>")

            other_context = await new_context()
            other_context_page = await other_context.new_page()
            await other_context_page.goto("data:text/html,<div>hello</div>")
        """
    )
    result = testdir.runpytest(
        "--video", "retain-on-failure", "--tracing", "retain-on-failure"
    )
    result.assert_outcomes(passed=1)
    test_results_dir = os.path.join(testdir.tmpdir, "test-results")
    _assert_folder_structure(test_results_dir, "")


def test_new_context_allow_passing_args(
    testdir: pytest.Testdir,
) -> None:
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        @pytest.mark.browser_context_args(user_agent="default-agent")
        async def test_artifact_collection(new_context):
            context1 = await new_context(user_agent="agent1")
            page1 = await context1.new_page()
            assert await page1.evaluate("window.navigator.userAgent") == "agent1"
            await context1.close()

            context2 = await new_context(user_agent="agent2")
            page2 = await context2.new_page()
            assert await page2.evaluate("window.navigator.userAgent") == "agent2"
            await context2.close()

            default_context = await new_context()
            default_page = await default_context.new_page()
            assert await default_page.evaluate("window.navigator.userAgent") == "default-agent"
            await default_context.close()
            """
    )
    result = testdir.runpytest()
    result.assert_outcomes(passed=1)


def test_output_folder_is_emptied_when_an_entry_cannot_be_removed(
    testdir: pytest.Testdir,
) -> None:
    # e.g. a mounted folder: https://github.com/microsoft/playwright/issues/12106
    # Removing a mount point empties it and then fails with EBUSY.
    testdir.makeconftest(
        """
        import errno
        import os

        _rmdir = os.rmdir

        def rmdir(path, *args, **kwargs):
            if os.path.basename(path) == "mounted":
                raise OSError(errno.EBUSY, "Device or resource busy", path)
            return _rmdir(path, *args, **kwargs)

        os.rmdir = rmdir
        """
    )
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        async def test_passing(page):
            pass
        """
    )
    output_dir = testdir.tmpdir.join("test-results")
    for name in ["a-old-test", "mounted", "z-old-test"]:
        output_dir.join(name, "trace.zip").write("", ensure=True)
        # Folders next to the output folder must survive.
        testdir.tmpdir.join(name, "keep.txt").write("", ensure=True)
    output_dir.join("old-file.txt").write("")
    result = testdir.runpytest()
    result.assert_outcomes(passed=1)
    assert os.listdir(output_dir) == ["mounted"]
    assert os.listdir(output_dir.join("mounted")) == []
    for name in ["a-old-test", "mounted", "z-old-test"]:
        assert os.listdir(testdir.tmpdir.join(name)) == ["keep.txt"]


def test_output_path_via_pytest_runtest_makereport_hook(
    testdir: pytest.Testdir,
) -> None:
    testdir.makeconftest(
        """
import pytest

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()

    if report.when == "call":
        output_path = item.funcargs.get("output_path")
        print("\\n\\noutput_path = {}".format(output_path))
"""
    )

    testdir.makepyfile(
        """
def test_without_output_path():
    pass

def test_with_page(page):
    pass
"""
    )

    result = testdir.runpytest("--screenshot", "on", "-s")
    result.assert_outcomes(passed=2)
    output_paths = [line[14:] for line in result.outlines if "output_path = " in line]
    assert output_paths == [
        "None",
        testdir.tmpdir.join(
            "test-results/test-output-path-via-pytest-runtest-makereport-hook-py-test-with-page-chromium"
        ).strpath,
    ]


def test_cdp_endpoint(testdir: pytest.Testdir, remote_chromium_endpoint: str) -> None:
    testdir.makeconftest(
        f"""
        import pytest

        @pytest.fixture(scope="session")
        def cdp_endpoint():
            return {remote_chromium_endpoint!r}
        """
    )
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.asyncio
        async def test_page(browser, page):
            assert await browser.contexts[0].pages[0].title() == "Remote Chromium"
            await page.set_content("<h1>Connected</h1>")
            assert await page.locator("h1").inner_text() == "Connected"
        """
    )
    testdir.runpytest().assert_outcomes(passed=1)


def test_connect_options_should_work(testdir: pytest.Testdir) -> None:
    server_process = None
    try:
        testdir.makeconftest(
            """
            import pytest

            @pytest.fixture(scope="session")
            def connect_options():
                return {
                    "endpoint": "ws://localhost:1234",
                }
            """
        )
        testdir.makepyfile(
            """
            import time
            import pytest

            @pytest.mark.asyncio()
            async def test_connect_options(page, pytestconfig):
                assert await page.evaluate("1 + 1") == 2
                await page.set_content("<button>Click</button>")
                started = time.monotonic()
                for _ in range(3):
                    await page.get_by_role("button").click()
                slowmo = pytestconfig.getoption("--slowmo")
                assert time.monotonic() - started >= 3 * slowmo / 1000
            """
        )
        result = testdir.runpytest()
        assert "connect ECONNREFUSED" in "\n".join(result.outlines + result.errlines)
        server_process = subprocess.Popen(
            ["playwright", "run-server", "--port=1234"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        while True:
            stdout = server_process.stdout
            assert stdout
            if "Listening on" in str(stdout.readline()):
                break
        result = testdir.runpytest()
        result.assert_outcomes(passed=1)
        # Launch options are sent to the server with the protocol option names.
        result = testdir.runpytest("--slowmo", "300")
        result.assert_outcomes(passed=1)
    finally:
        assert server_process
        # TODO: Playwright CLI on Windows via Python does not forward the signal
        # hence we need to send it to the whole process group.
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(server_process.pid)])
        else:
            os.kill(server_process.pid, signal.SIGINT)
        server_process.wait()


def test_soft_assertion_single_failure(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        from playwright.async_api import expect

        @pytest.mark.asyncio
        async def test_soft(page):
            await page.set_content("<div>hello</div>")
            await expect.soft(page.locator("div")).to_have_text("goodbye")
    """
    )
    result = testdir.runpytest("--browser", "chromium")
    result.assert_outcomes(failed=1)
    assert any("goodbye" in line for line in result.outlines)


def test_soft_assertion_multiple_failures_exception_group(
    testdir: pytest.Testdir,
) -> None:
    testdir.makepyfile(
        """
        import pytest
        from playwright.async_api import expect

        @pytest.mark.asyncio
        async def test_soft(page):
            await page.set_content("<div>hello</div>")
            await expect.soft(page.locator("div")).to_have_text("first")
            await expect.soft(page.locator("div")).to_have_text("second")
    """
    )
    result = testdir.runpytest("--browser", "chromium")
    result.assert_outcomes(failed=1)
    out = "\n".join(result.outlines)
    assert "first" in out and "second" in out


def test_soft_assertion_passes_when_all_match(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
        import pytest
        from playwright.async_api import expect

        @pytest.mark.asyncio
        async def test_soft(page):
            await page.set_content("<div>hello</div>")
            await expect.soft(page.locator("div")).to_have_text("hello")
    """
    )
    result = testdir.runpytest("--browser", "chromium")
    result.assert_outcomes(passed=1)


def test_soft_assertion_does_not_shadow_body_failure(
    testdir: pytest.Testdir,
) -> None:
    testdir.makepyfile(
        """
        import pytest
        from playwright.async_api import expect

        @pytest.mark.asyncio
        async def test_soft(page):
            await page.set_content("<div>hello</div>")
            await expect.soft(page.locator("div")).to_have_text("soft-fail")
            raise RuntimeError("body-fail")
    """
    )
    result = testdir.runpytest("--browser", "chromium")
    # Body and soft assertion failures are grouped in call phase.
    result.assert_outcomes(failed=1)
    out = "\n".join(result.outlines)
    assert "body-fail" in out
    assert "soft-fail" in out


def test_playwright_debug_cli_requires_no_capture(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
import pytest
@pytest.mark.asyncio
async def test_dummy():
    assert True
"""
    )
    result = testdir.runpytest("--playwright-debug=cli")
    assert result.ret != 0
    assert "capture" in "\n".join(result.outlines + result.errlines).lower()


def test_playwright_debug_cli_rejects_multiple_xdist_workers(
    testdir: pytest.Testdir,
) -> None:
    pytest.importorskip("xdist")
    testdir.makepyfile(
        """
import pytest
@pytest.mark.asyncio
async def test_dummy():
    assert True
"""
    )
    result = testdir.runpytest("--playwright-debug=cli", "-s", "-n", "2")
    assert result.ret != 0
    assert "single worker" in "\n".join(result.outlines + result.errlines)


def test_playwright_debug_cli_attach_snapshot_resume(testdir: pytest.Testdir) -> None:
    testdir.makepyfile(
        """
import pytest
@pytest.mark.asyncio
async def test_example(page):
    await page.set_content("<button>Hi</button>")
    assert await page.get_by_role("button").is_visible()
"""
    )
    attach_snapshot_resume(testdir)
