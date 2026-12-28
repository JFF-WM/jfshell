"""Does this computer's firewall let the phones in? ufw is read and changed, others are only named."""

import ipaddress
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from src.shared.i18n import tr

UFW = Path("/etc/ufw")
# Asked for when ufw is off
OTHERS = ("firewalld", "nftables", "iptables")
# $1: the port, then "allow" or "delete" and a network, as often as needed.
# At the end ufw tells its rules, so one password is enough for all of it.
SCRIPT = """
port=$1; shift
while [ $# -gt 1 ]; do
  case $1 in
    allow) ufw allow from "$2" to any port "$port" >&2 || exit 1 ;;
    delete) ufw delete allow from "$2" to any port "$port" >&2 || exit 1 ;;
  esac
  shift 2
done
exec ufw status verbose
"""
# $1: where the answer goes, then the command
ASK = """
answer=$1; shift
echo "The firewall (ufw) needs your password."
if sudo "$@" > "$answer.new"; then mv "$answer.new" "$answer"; else
  printf 'Press Enter to close'; read -r _
fi
"""
# They return when the program in them has ended
TERMINALS = (
    ("kitty",),
    ("foot",),
    ("alacritty", "-e"),
    ("wezterm", "start", "--always-new-process", "--"),
    ("konsole", "-e"),
    ("gnome-terminal", "--wait", "--"),
    ("xterm", "-e"),
)
_RULE = re.compile(
    r"^(?P<to>\S.*?)\s{2,}(?P<action>ALLOW|DENY|REJECT|LIMIT)(?: (?P<way>IN|OUT|FWD))?"
    r"\s+(?P<source>\S.*?)\s*(?:#.*)?$"
)


@dataclass(frozen=True)
class Rule:
    to: str
    allows: bool
    source: str


@dataclass(frozen=True)
class Firewall:
    # "ufw", another one's name, or "" when none is on
    name: str = ""
    # None: ufw is on and nobody was asked for the password yet
    rules: tuple[Rule, ...] | None = None
    # What happens to what no rule is about
    lets_in: bool = False

    def is_open(self, network: str, port: int) -> bool | None:
        """Can the network reach the port, by TCP and by UDP? None: not known."""
        if not self.name:
            return True
        if self.rules is None:
            return None
        return all(self._verdict(network, port, proto) for proto in ("tcp", "udp"))

    def _verdict(self, network, port, proto):
        for rule in self.rules:
            if _is_about(rule.to, port, proto) and covers(rule.source, network):
                return rule.allows
        return self.lets_in

    def left_open(self, networks: list[str], port: int) -> list[str]:
        """Networks with a rule of their own for the port that may not connect any more."""
        found = [
            source
            for rule in self.rules or ()
            if rule.allows
            and rule.to == str(port)
            and (source := as_network(rule.source))
            and not any(covers(source, network) for network in networks)
        ]
        return list(dict.fromkeys(found))


def as_network(text: str) -> str | None:
    """``192.168.1.7/24`` as ``192.168.1.0/24``, None when it is no network."""
    try:
        network = ipaddress.ip_network(text.strip(), strict=False)
    except ValueError:
        return None
    return str(network) if network.prefixlen else None


def inside(address: str, network: str) -> bool:
    try:
        return ipaddress.ip_address(address) in ipaddress.ip_network(network)
    except ValueError:
        return False


def covers(source: str, network: str) -> bool:
    """Is the whole network in the source of a rule?"""
    wanted = ipaddress.ip_network(network)
    if source.startswith("Anywhere"):
        return (wanted.version == 6) == ("(v6)" in source)
    try:
        given = ipaddress.ip_network(source, strict=False)
    except ValueError:
        return False
    return given.version == wanted.version and wanted.subnet_of(given)


def _is_about(to: str, port: int, proto: str) -> bool:
    """Is it a rule for the port? ``to`` is ufw's: 5000, 5000/tcp, 80,5000:5010/udp, Anywhere."""
    words = re.sub(r"\(v6\)| on \S+$", "", to).split()
    if not words:
        return False
    ports, _, only = words[-1].partition("/")
    if only and only != proto:
        return False
    if ports == "Anywhere":
        return True
    for part in ports.split(","):
        first, _, last = part.partition(":")
        if first.isdigit() and int(first) <= port <= int(last or first):
            return True
    return False


def parse_status(text: str) -> Firewall:
    """What ``ufw status verbose`` says."""
    if not re.search(r"^Status: active", text, re.MULTILINE):
        return Firewall()
    rules = []
    for line in text.splitlines():
        found = _RULE.match(line)
        if found and found["way"] in (None, "IN"):
            rules.append(
                Rule(
                    found["to"], found["action"] in ("ALLOW", "LIMIT"), found["source"]
                )
            )
    return Firewall(
        "ufw",
        tuple(rules),
        bool(re.search(r"^Default: allow \(incoming\)", text, re.MULTILINE)),
    )


def command(name: str, network: str, port: int) -> str:
    """What to type in a terminal, "" for a firewall without one line for it."""
    if name == "ufw":
        return f"sudo ufw allow from {network} to any port {port}"
    if name == "firewalld":
        rules = " ".join(
            f"--add-rich-rule='rule family=ipv4 source address={network} "
            f"port port={port} protocol={proto} accept'"
            for proto in ("tcp", "udp")
        )
        return f"sudo firewall-cmd --permanent {rules} && sudo firewall-cmd --reload"
    return ""


def _as_root(words: list[str]) -> tuple[str | None, str]:
    """What SCRIPT prints, or None and what went wrong ("" when it was cancelled).

    The desktop's password dialog asks, or sudo in a terminal where there is none.
    """
    env = {**os.environ, "LC_ALL": "C"}
    env.pop("LD_PRELOAD", None)
    script = ["/bin/sh", "-c", SCRIPT, "ufw", *words]
    pkexec = shutil.which("pkexec")
    if pkexec:
        done = subprocess.run(
            # Its own agent would wait for the password in the panel's terminal
            [pkexec, "--disable-internal-agent", *script],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode == 0:
            return done.stdout, ""
        if done.returncode == 126:
            return None, ""
        if done.returncode != 127 or "agent" not in done.stderr:
            lines = done.stderr.strip().splitlines()
            return None, lines[-1][:300] if lines else f"pkexec: {done.returncode}"
    return _in_terminal(script, env)


def _in_terminal(script: list[str], env: dict[str, str]) -> tuple[str | None, str]:
    found = next((t for t in TERMINALS if shutil.which(t[0])), None)
    if found is None:
        return None, tr("No terminal found to ask for the password in")
    with tempfile.TemporaryDirectory(prefix="jfremote-") as folder:
        answer = Path(folder, "status")
        subprocess.run(
            [*found, "/bin/sh", "-c", ASK, "sudo", str(answer), *script],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        # Not there when the terminal was closed or the password was wrong
        return (answer.read_text("utf-8") if answer.exists() else None), ""


@dataclass
class Reader:
    """Reads the firewall. ufw's rules need the password, so what it said is
    kept for as long as its files stay the same. Blocking: use a thread."""

    cache: Path
    folder: Path = UFW
    _others: str | None = field(default=None, init=False)

    def read(self) -> Firewall:
        if self._ufw_is_on():
            try:
                kept = json.loads(self.cache.read_text("utf-8"))
                if kept["stamp"] == self._stamp():
                    return parse_status(kept["status"])
            except (OSError, ValueError, KeyError, TypeError):
                pass
            return Firewall("ufw")
        if self._others is None:
            self._others = self._other()
        return Firewall(self._others)

    def _ufw_is_on(self) -> bool:
        try:
            text = (self.folder / "ufw.conf").read_text("utf-8")
        except OSError:
            return False
        return bool(
            re.search(
                r"^\s*ENABLED\s*=\s*[\"']?yes", text, re.MULTILINE | re.IGNORECASE
            )
        )

    def _stamp(self) -> list[int]:
        """Anyone may see when the rules changed, only root what they are."""
        found = []
        for name in ("ufw.conf", "user.rules", "user6.rules"):
            try:
                found.append((self.folder / name).stat().st_mtime_ns)
            except OSError:
                found.append(0)
        return found

    @staticmethod
    def _other() -> str:
        for name in OTHERS:
            try:
                done = subprocess.run(
                    ["systemctl", "is-active", "--quiet", name], timeout=5
                )
            except (OSError, subprocess.TimeoutExpired):
                return ""
            if done.returncode == 0:
                return name
        return ""

    def ask(self, port: int, changes=()) -> tuple[Firewall | None, str]:
        """Changes ufw's rules and reads them, with the password.

        Args:
            port: jfremote's port.
            changes: ``("allow" or "delete", network)`` pairs.

        Returns:
            The firewall, or None and what went wrong ("" when it was cancelled).
        """
        words = [str(int(port))]
        for action, network in changes:
            known = as_network(network)
            if known is None or action not in ("allow", "delete"):
                return None, network
            words += [action, known]
        try:
            status, error = _as_root(words)
        except OSError as problem:
            return None, str(problem)
        if status is None:
            return None, error
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            self.cache.write_text(
                json.dumps({"stamp": self._stamp(), "status": status}), "utf-8"
            )
        except OSError:
            pass
        return parse_status(status), ""
