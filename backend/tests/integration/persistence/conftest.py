import asyncio
import os
from collections.abc import Callable, Mapping

from _pytest.config import Config
from _pytest.nodes import Item


def pytest_asyncio_loop_factories(
    config: Config,
    item: Item,
) -> Mapping[str, Callable[[], asyncio.AbstractEventLoop]]:
    del config, item
    if os.name == "nt":
        return {"selector": asyncio.SelectorEventLoop}
    return {"default": asyncio.new_event_loop}

