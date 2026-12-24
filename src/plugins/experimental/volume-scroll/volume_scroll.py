def get_plugin_metadata(_):
    about = (
        "A plugin that allows volume control via the scroll wheel and",
        "displays a floating on-screen display (OSD).",
    )
    return {
        "id": "org.jfshell.plugin.volume_scroll",
        "name": "Volume Scroll",
        "version": "1.0.6",
        "deps": ["top_panel", "css_generator"],
        "enabled": True,
        "defer_start": True,  # the OSD only shows on scroll
        "description": about,
    }


def get_plugin_class():
    """
    The main plugin class entry point. ALL imports are deferred here
    to comply with the JFShell loading architecture.

    Returns:
        type: The VolumeScrollPlugin class.
    """
    import threading
    import typing

    import pulsectl

    from src.core.panel_mode import is_single_mode
    from src.plugins.core._base import BasePlugin
    from src.shared.beside_clock import place_beside_clock
    from src.shared.level_capsule import LevelCapsule

    STEP = 5.0
    TOUCHPAD_PIXELS = 30  # as much as one notch of a wheel

    class VolumeState(typing.NamedTuple):
        percent: float
        muted: bool
        output: str

    class VolumeScrollPlugin(BasePlugin):
        """
        Changes the volume with the wheel over the panel, and shows it in a capsule.
        """

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.widget = None
            self.capsule = None
            self.hide_timeout_id = None
            self.shown_output = None  # what the capsule named last
            self.name_shown = ""
            self.pointer_inside = False
            # What the worker has to do; more requests join the ones that wait.
            self._lock = threading.Lock()
            self._working = False
            self._steps = 0.0
            self._target = None
            self._toggle_mute = False

        def on_start(self):
            """
            Setup configuration, lifecycle-dependent objects, and UI hooks.
            """
            self.timeout_in_seconds = self.setting(["popup_timeout"])
            self.max_volume_limit = self.setting(["max_volume"])

            # Layout Settings
            self.default_anchor_edge = self.setting(["layout", "anchor_edge", "default"])
            self.anchor_edge_top = self.setting(["layout", "anchor_edge", "top"])
            self.anchor_edge_bottom = self.setting(["layout", "anchor_edge", "bottom"])
            self.anchor_edge_left = self.setting(["layout", "anchor_edge", "left"])
            self.anchor_edge_right = self.setting(["layout", "anchor_edge", "right"])
            self.popup_width = self.setting(["layout", "popup_size", "width"])

            self.plugins["css_generator"].install_css("volume-scroll.css")
            self.run_in_thread(self.setup_scroll_event)

        def setup_scroll_event(self) -> None:
            """
            Initialize the GTK event controller for scroll handling on the panel.
            """
            scroll_controller = self.gtk.EventControllerScroll.new(
                self.gtk.EventControllerScrollFlags.BOTH_AXES
            )
            scroll_controller.connect("scroll", self.on_scroll)
            self.obj.top_panel_box_full.add_controller(scroll_controller)

        def on_scroll(self, controller, dx: float, dy: float) -> bool:
            """A notch of the wheel is one step; a touchpad moves in small parts."""
            if controller.get_unit() == self.gdk.ScrollUnit.SURFACE:
                dy /= TOUCHPAD_PIXELS
            if dy:
                self._request(steps=-dy * STEP)
            return False

        def adjust_volume(self, target_volume: typing.Union[str, float]) -> None:
            """Sets the volume, as a number or like ``50%``, and shows it."""
            self._request(target=float(str(target_volume).rstrip("%")))

        def toggle_mute(self) -> None:
            self._request(mute=True)

        def _request(self, steps=0.0, target=None, mute=False) -> None:
            with self._lock:
                if target is not None:
                    self._target, self._steps = target, 0.0
                self._steps += steps
                self._toggle_mute ^= mute
                if self._working:
                    return
                self._working = True
            self.run_in_thread(self._work)

        def _work(self) -> None:
            """Thread: does what is asked for until nothing waits."""
            try:
                with pulsectl.Pulse("jfshell-volume") as pulse:
                    while True:
                        with self._lock:
                            steps, target = self._steps, self._target
                            mute = self._toggle_mute
                            if not steps and target is None and not mute:
                                self._working = False
                                return
                            self._steps, self._target = 0.0, None
                            self._toggle_mute = False
                        state = self._change(pulse, steps, target, mute)
                        self.schedule_in_gtk_thread(self._show_state, state)
            except Exception as e:
                self.logger.error(f"Volume not changed: {e}")
                with self._lock:
                    self._working = False

        def _change(self, pulse, steps, target, mute) -> VolumeState:
            sink = pulse.get_sink_by_name(pulse.server_info().default_sink_name)
            now = sink.volume.values[0] * 100
            muted = bool(sink.mute)
            wanted = (now if target is None else target) + steps
            wanted = min(max(wanted, 0.0), float(self.max_volume_limit))
            if steps or target is not None:
                pulse.volume_set_all_chans(sink, wanted / 100)
                now = wanted
            if mute:
                muted = not muted
                pulse.mute(sink, muted)
            port = getattr(sink.port_active, "description", "") or ""
            return VolumeState(now, muted, port or sink.description or "")

        def _show_state(self, state: VolumeState) -> None:
            if not self.widget:
                self.create_floating_widget()
            fresh = not self.widget.get_visible()
            if self.shown_output not in (None, state.output):
                self.name_shown = state.output
            elif fresh:
                self.name_shown = ""
            self.shown_output = state.output
            if not self.capsule.dragging:
                if state.muted or state.percent < 1:
                    icon = "volume-off"
                else:
                    icon = "volume" if state.percent > 50 else "volume-2"
                self.capsule.show_level(
                    state.percent,
                    float(self.max_volume_limit),
                    state.muted,
                    f"tabler-{icon}-symbolic",
                    self.name_shown,
                    glide=not fresh,
                )
            self.show_widget()

        def create_floating_widget(self) -> None:
            """
            Construct the OSD window using the Layer Shell protocol.
            """
            self.widget = self.gtk.Window()
            self.widget.add_css_class("floating-volume-window")
            self.layer_shell.init_for_window(self.widget)
            self.layer_shell.set_layer(self.widget, self.layer_shell.Layer.TOP)

            self.capsule = LevelCapsule(self.adjust_volume, self.toggle_mute)
            # The top is the default edge, which only the classic layout has a panel at.
            if is_single_mode(self.config_handler) and self.default_anchor_edge == ["TOP"]:
                place_beside_clock(
                    self.layer_shell, self.widget, self.capsule, self.config_handler
                )
            else:
                self._place_at_edges()

            wheel = self.gtk.EventControllerScroll.new(
                self.gtk.EventControllerScrollFlags.VERTICAL
            )
            wheel.connect("scroll", self.on_scroll)
            self.capsule.add_controller(wheel)
            pointer = self.gtk.EventControllerMotion()
            pointer.connect("enter", lambda *_: setattr(self, "pointer_inside", True))
            pointer.connect("leave", lambda *_: setattr(self, "pointer_inside", False))
            self.capsule.add_controller(pointer)
            self.widget.set_child(self.capsule)
            self.widget.set_default_size(self.popup_width, 1)

        def _place_at_edges(self) -> None:
            """Where the ``layout`` settings say."""
            for edge in ["TOP", "BOTTOM", "LEFT", "RIGHT"]:
                if edge in self.default_anchor_edge:
                    self.layer_shell.set_anchor(
                        self.widget, getattr(self.layer_shell.Edge, edge), True
                    )

            self.layer_shell.set_margin(
                self.widget, self.layer_shell.Edge.LEFT, self.anchor_edge_left
            )
            self.layer_shell.set_margin(
                self.widget, self.layer_shell.Edge.RIGHT, self.anchor_edge_right
            )
            self.layer_shell.set_margin(
                self.widget, self.layer_shell.Edge.TOP, self.anchor_edge_top
            )
            self.layer_shell.set_margin(
                self.widget, self.layer_shell.Edge.BOTTOM, self.anchor_edge_bottom
            )

        def show_widget(self) -> None:
            """
            Show the OSD with a visibility timeout.
            """
            if not self.widget:
                self.create_floating_widget()
            self.widget.present()  # pyright: ignore
            if self.hide_timeout_id:
                self.glib.source_remove(self.hide_timeout_id)
            self.hide_timeout_id = self.glib.timeout_add_seconds(
                self.timeout_in_seconds, self.hide_widget
            )

        def hide_widget(self) -> bool:
            """
            Hide the OSD widget.
            """
            if self.pointer_inside or self.capsule.dragging:
                return True  # in use, look again later
            self.widget.set_visible(False)
            self.hide_timeout_id = None
            return False

    return VolumeScrollPlugin
