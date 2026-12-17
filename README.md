# Pytest plugin for Playwright [![PyPI](https://img.shields.io/pypi/v/pytest-playwright)](https://pypi.org/project/pytest-playwright/)

Write end-to-end tests for your web apps with [Playwright](https://github.com/microsoft/playwright-python) and [pytest](https://docs.pytest.org/en/stable/).

- Support for **all modern browsers** including Chromium, WebKit and Firefox.
- Support for **headless and headed** execution.
- **Built-in fixtures** that provide browser primitives to test functions.

## Documentation

See on [playwright.dev](https://playwright.dev/python/docs/test-runners) for examples and more detailed information.

To use an existing Chromium browser with the standard `page` and `context` fixtures,
override the session-scoped `cdp_endpoint` in your `conftest.py`. Both the synchronous
and asynchronous plugins accept an HTTP or WebSocket CDP endpoint.

```python
import pytest


@pytest.fixture(scope="session")
def cdp_endpoint():
    return "http://127.0.0.1:9222"
```

The plugin creates a fresh context for each test and disconnects at the end of the
session. Configure launch-time options on the browser owner. For a Playwright
protocol server, use the existing `connect_options` fixture.
