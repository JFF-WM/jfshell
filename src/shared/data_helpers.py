import gi
import logging
from typing import Any
from gi.repository import Gtk  # pyright: ignore

gi.require_version("Gtk", "4.0")


class DataHelpers:
    def __init__(self):
        self.logger = logging.getLogger(__name__)

    def validate_method(self, obj: Any, method_name: str) -> bool:
        """
        Validate that a method or attribute exists and is callable or a valid GTK widget.
        Args:
            obj (Any): The object to check.
            method_name (str): The name of the method or attribute to validate.
        Returns:
            bool: True if the method/attribute is callable or a valid GTK widget, False otherwise.
        """
        if not hasattr(obj, method_name):
            self.logger.warning(
                f"Object {obj.__class__.__name__} does not have '{method_name}'."
            )
            return False
        attr = getattr(obj, method_name)
        if callable(attr) or isinstance(attr, Gtk.Widget):
            return True
        self.logger.warning(
            f"'{method_name}' on {obj.__class__.__name__} is neither callable nor a valid GTK widget."
        )
        return False

    def validate_widget(self, widget: Any, name: str = "widget") -> bool:
        """
        Validate that the given object is a valid widget.
        Args:
            widget (Any): The object to validate.
            name (str): Name of the widget for logging purposes.
        Returns:
            bool: True if the widget is valid, False otherwise.
        """
        if not isinstance(widget, Gtk.Widget):
            self.logger.warning(f"{name} is not a valid Gtk.Widget.")
            return False
        return True

    def validate_string(
        self, input_value: Any, name: str = "input", allow_empty: bool = False
    ) -> bool:
        """
        Validate that the input is a non-empty string.
        Args:
            input_value (Any): The value to validate.
            name (str): Name of the input for logging purposes.
            allow_empty (bool): Whether to accept empty or whitespace-only strings.
        Returns:
            bool: True if valid, False otherwise.
        """
        if not isinstance(input_value, str):
            self.logger.warning(
                f"Invalid {name}: Expected a string, got {type(input_value).__name__}."
            )
            return False
        if not allow_empty and not input_value.strip():
            self.logger.warning(f"{name} cannot be empty.")
            return False
        return True
