"""The CPU history as a filled line, newest on the right."""

from collections import deque

from gi.repository import Graphene, Gsk, Gtk  # pyright: ignore

LINE_WIDTH = 2


class HistoryGraph(Gtk.Widget):
    """Drawn in its CSS ``color``; the area below the line is a tint of it."""

    __gtype_name__ = "JFShellHistoryGraph"

    def __init__(self, length: int):
        super().__init__()
        self.values: deque = deque(maxlen=length)
        self.add_css_class("system-graph")

    def add(self, percent: float) -> None:
        self.values.append(min(max(percent, 0), 100))
        self.queue_draw()

    def _path(self, width: float, height: float, closed: bool):
        step = width / (self.values.maxlen - 1)
        room = height - LINE_WIDTH
        left = width - step * (len(self.values) - 1)
        points = [
            (left + index * step, LINE_WIDTH / 2 + room * (1 - value / 100))
            for index, value in enumerate(self.values)
        ]
        builder = Gsk.PathBuilder.new()
        x, y = points[0]
        builder.move_to(x, y)
        for next_x, next_y in points[1:]:
            middle = (x + next_x) / 2
            builder.cubic_to(middle, y, middle, next_y, next_x, next_y)
            x, y = next_x, next_y
        if closed:
            builder.line_to(x, height)
            builder.line_to(left, height)
            builder.close()
        return builder.to_path()

    def do_snapshot(self, snapshot) -> None:
        width, height = self.get_width(), self.get_height()
        if len(self.values) < 2 or width <= 0 or height <= 0:
            return
        color = self.get_color()
        tint = color.copy()
        tint.alpha *= 0.28
        snapshot.push_clip(Graphene.Rect().init(0, 0, width, height))
        snapshot.append_fill(
            self._path(width, height, True), Gsk.FillRule.WINDING, tint
        )
        snapshot.append_stroke(
            self._path(width, height, False), Gsk.Stroke.new(LINE_WIDTH), color
        )
        snapshot.pop()
