# Pytest plugin for Playwright [![PyPI](https://img.shields.io/pypi/v/pytest-playwright)](https://pypi.org/project/pytest-playwright/)

Write end-to-end tests for your web apps with [Playwright](https://github.com/microsoft/playwright-python) and [pytest](https://docs.pytest.org/en/stable/).

- Support for **all modern browsers** including Chromium, WebKit and Firefox.
- Support for **headless and headed** execution.
- **Built-in fixtures** that provide browser primitives to test functions.

## Documentation

See on [playwright.dev](https://playwright.dev/python/docs/test-runners) for examples and more detailed information.

To connect to an existing Chromium browser over CDP with the standard `browser`,
`context` and `page` fixtures, override `cdp_options` in `conftest.py`:

```python
import pytest


@pytest.fixture(scope="session")
def cdp_options():
    return {"endpoint_url": "http://localhost:9222"}
```

Both plugins forward these options to `browser_type.connect_over_cdp`, including
`headers`, `slow_mo` and `timeout`. CDP connections are Chromium-only and have lower
fidelity than Playwright protocol connections. The plugin creates a fresh context
for each test and disconnects at the end of the session. Configure launch options
on the browser owner; they do not apply to CDP connections. For a Playwright protocol
server, use `connect_options` instead. Do not configure both fixtures at once.
