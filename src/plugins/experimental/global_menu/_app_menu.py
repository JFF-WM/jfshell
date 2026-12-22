"""The menu of one window, for a part of the panel other than the menu bar."""

from typing import Any, Callable, List

from ._menu_model import MenuEntry


class AppMenu:
    """Rows of an app's menu. ``run`` starts a coroutine, as ``run_in_async_task``."""

    def __init__(self, client: Any, top: List[MenuEntry], run: Callable[..., None]):
        self.top = top
        self._client = client
        self._run = run

    def children(self, entry: MenuEntry, show: Callable[[List[MenuEntry]], None]) -> None:
        """Calls ``show`` with what is below ``entry``."""
        if entry.children:
            show(list(entry.children))
        else:
            self._run(self._client.fetch(entry.id, -1), on_finish=show)

    def click(self, entry_id: int) -> None:
        self._run(self._client.click(entry_id))

    def close(self) -> None:
        self._client.close()
