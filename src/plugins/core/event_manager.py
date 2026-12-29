import collections
from gi.repository import GLib

EVENTS = (
    "view-focused",
    "view-mapped",
    "view-unmapped",
    "view-title-changed",
    "view-app-id-changed",
    "workspace-changed",
    "overview-changed",
    "view-drag-changed",
    "view-state-changed",
    "view-geometry-changed",
    "output-changed",
    "config-reloaded",
)


def get_plugin_metadata(_):
    return {
        "id": "org.jfshell.plugin.event_manager",
        "name": "Event Manager",
        "version": "2.3.0",
        "enabled": True,
        "description": "Passes the events of jff on to the plugins.",
    }


def get_plugin_class():
    from src.plugins.core._base import BasePlugin

    class EventManagerPlugin(BasePlugin):
        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.event_subscribers = collections.defaultdict(list)

        def on_start(self):
            try:
                for event in EVENTS:
                    self.ipc_server.add_event_subscriber(event, self._on_event)
            except Exception as e:
                self.logger.error(f"event_manager could not subscribe: {e}")

        def _on_event(self, msg):
            # Re-broadcast through the plugin's own subscribe_to_event path
            ev = msg.get("event")
            self.event_subscribers[ev] and GLib.idle_add(
                self._notify_subscribers, ev, msg
            )

        def _notify_subscribers(self, event_type, msg):
            subs = self.event_subscribers.get(event_type)
            if not subs:
                return False

            for callback, plugin_name in subs:
                try:
                    # Logic Check: If the plugin uses a decorator that expects msg['type']
                    # and it's missing, it crashes here.
                    callback(msg)
                except Exception as e:
                    self.logger.error(
                        f"CRASH in subscriber '{plugin_name}' for event '{event_type}': {e}\n"
                        f"Message content: {msg}",
                        exc_info=True,
                    )
            return False

        def subscribe_to_event(self, event_type, callback, plugin_name=None) -> None:
            self.event_subscribers[event_type].append((callback, plugin_name))
            self.logger.debug(f"New sub: {plugin_name} -> {event_type}")

        def unsubscribe_from_event(self, event_type, callback) -> None:
            if event_type in self.event_subscribers:
                self.event_subscribers[event_type] = [
                    s for s in self.event_subscribers[event_type] if s[0] != callback
                ]

    return EventManagerPlugin
