class SystemMonitorHelpers:
    """
    Opens a terminal with the details of the graphics card.
    """

    def __init__(self, panel_instance: any) -> None:
        """
        Initializes the helper with panel context.

        Args:
            panel_instance: The parent plugin or panel instance providing IPC.
        """
        self.run_cmd = panel_instance.ipc.run_cmd
        self.update_interval: int = 2

    def _get_terminal_env(self) -> tuple[str, str] | tuple[None, None]:
        """
        Detects an installed terminal emulator and its execution flag.

        Returns:
            tuple: (terminal_binary, exec_flag) or (None, None).
        """
        import shutil

        terminals = [
            ("kitty", "-e"),
            ("alacritty", "-e"),
            ("foot", "-e"),
            ("gnome-terminal", "--"),
            ("xfce4-terminal", "-e"),
            ("konsole", "-e"),
            ("wezterm", "start --"),
            ("xterm", "-e"),
        ]
        for term, flag in terminals:
            path = shutil.which(term)
            if path:
                return path, flag
        return None, None

    def open_terminal_with_amdgpu_top(self, *_) -> bool:
        """
        Launches amdgpu_top in an available terminal.
        """
        import shutil

        term, flag = self._get_terminal_env()
        if not term or not shutil.which("amdgpu_top"):
            return False
        try:
            self.run_cmd(f"{term} {flag} amdgpu_top")
            return True
        except Exception:
            return False
