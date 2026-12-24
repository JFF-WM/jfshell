---

## For power users / developers

- **Dev mode:** When developing, `run.py` prefers installed package paths but can run from the repo (dev path). It sets `PYTHONPATH` accordingly so your local `src/` is used if running from the cloned repo. This makes iterative development simple.
- **Logging & debugging:**

- **Plugin Imports Rule:** **Plugins MUST NOT use top-level imports** (i.e., imports outside of functions or class methods). All dependencies (`gi`, `Gtk`, `BasePlugin`, etc.) must be imported inside `get_plugin_class()` to prevent loading issues and maintain a clean global namespace.

- **Plugin lifecycle:**

  Use `BasePlugin` as a superclass for common helpers (ipc, notifier, gtk helpers). It provides `enable()`, `disable()`, and safe widget removal helpers. See the plugin core docs for event subscriptions and threading details.

---

## Translations

The interface is in English; `po/<language>.po` has it in other languages, and
the one of the system (`LANG`, `LC_MESSAGES`, `LANGUAGE`) is used. Nothing has to
be compiled. To try one: `LANG=pt_BR.UTF-8 python run.py`.

Put every text the user sees in `tr`, with names instead of an f-string:

```python
from src.shared.i18n import tr, trn

tr("Notes for {name}", name=name)
trn("{n} update", "{n} updates", count)
tr("Home", ctx="folder")  # an equal text that needs another translation
```

Settings (`.kdl`) and the `description` of a plugin are found on their own.
Then run `python tools/update_po.py` and fill in what it lists. For another
language start with `python tools/update_po.py --new de`.
