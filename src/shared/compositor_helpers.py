from typing import Dict, Optional, Tuple, Union, Any


class CompositorHelpers:
    """
    A class containing helper methods for interacting with the jff IPC.
    """

    def __init__(self, panel_instance):
        """
        Initializes the CompositorHelpers instance with an IPC object.
        Args:
            ipc: An object representing the jff IPC connection, which
                 is expected to have a `list_windows()` method.
        """
        self.ipc = panel_instance.ipc
        self.logger = panel_instance.logger

    def find_view_middle_cursor_position(
        self,
        view_geometry: Dict[str, int],
        monitor_geometry: Dict[str, int],
    ) -> Tuple[int, int]:
        """
        Calculate the cursor position at the center of the given view relative to the monitor.
        Args:
            view_geometry: A dictionary containing the keys "x", "y", "width", and "height"
                           representing the geometry of the view/window.
            monitor_geometry: A dictionary containing the keys "x" and "y" representing
                              the monitor's top-left corner coordinates.
        Returns:
            A tuple (cursor_x, cursor_y) representing the calculated cursor position.
        """
        view_center_x = view_geometry["x"] + view_geometry["width"] // 2
        view_center_y = view_geometry["y"] + view_geometry["height"] // 2
        cursor_x = monitor_geometry["x"] + view_center_x
        cursor_y = monitor_geometry["y"] + view_center_y
        return cursor_x, cursor_y

    def move_cursor_middle(self, view_id: str) -> None:
        """
        Move the cursor to the center of the specified view on its output (monitor).
        Args:
            view_id (str): The unique identifier of the view/window.
        """
        view = self.ipc.get_window(view_id)
        if not view:
            self.logger.warning(f"View with ID '{view_id}' not found.")
            return
        output_id = view["output-id"]
        view_geometry = view["geometry"]
        output = self.ipc.get_output(output_id)
        if not output:
            self.logger.warning(f"Output with ID '{output_id}' not found.")
            return
        output_geometry = output["geometry"]
        cursor_x, cursor_y = self.find_view_middle_cursor_position(
            view_geometry, output_geometry
        )
        self.ipc.move_cursor(cursor_x, cursor_y)

    def is_view_valid(
        self, view: Union[int, Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """
        Validate if a view is valid based on its ID or dictionary.
        If the view is valid and exists in the compositor, returns its details (dict).
        Otherwise, returns None.
        Args:
            view (Union[int, dict]): The ID of the view or a dictionary containing view details.
        Returns:
            Optional[dict]: The view object if valid, otherwise None.
        """
        view_id: Optional[int] = None
        if isinstance(view, dict):
            view_id = view.get("id")
        elif isinstance(view, int):
            view_id = view
        if not isinstance(view_id, int) or view_id is None:
            self.logger.warning(
                "Input is not a valid view ID (int) or dictionary with an 'id'."
            )
            return None
        fetched_view: Optional[Dict[str, Any]] = None
        try:
            fetched_view = self.ipc.get_window(view_id)
            if not fetched_view:
                self.logger.debug(
                    f"View details not found via IPC for ID: {view_id}. View is likely closed."
                )
                return None
        except Exception as e:
            self.logger.error(
                f"Failed to fetch view details for ID {view_id}: {e}", exc_info=True
            )
            return None
        role = fetched_view.get("role")
        app_id = fetched_view.get("app-id")
        pid = fetched_view.get("pid")
        if role and app_id:
            if role != "toplevel":
                self.logger.debug(f"View ID {view_id} has an invalid role: {role}")
                return None
            if pid == -1:
                self.logger.debug(f"View ID {view_id} has an invalid PID: {pid}")
                return None
            if app_id in ["", "nil"]:
                self.logger.debug(f"View ID {view_id} has an invalid app-id: {app_id}")
                return None
        return fetched_view
