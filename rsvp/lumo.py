from dataclasses import dataclass

STOP_BUTTON = "Stop generating"
COMPOSER_PREFIX = "Ask anything"
_OBJECT_REPLACEMENT = "\ufffc"


@dataclass(frozen=True)
class Entry:
    role: str
    text: str


def latest_reply(entries: list[Entry]) -> str | None:
    """The last assistant reply in transcript order, or None while it is still generating."""
    if any(e.role == "stop" for e in entries):
        return None
    start = 0
    for i, e in enumerate(entries):
        if e.role == "user":
            start = i + 1
    blocks = [e.text for e in entries[start:] if e.role in ("paragraph", "list_item", "heading")]
    return "\n".join(blocks) or None


class AtspiSource:
    """Reads the Lumo desktop chat transcript through the AT-SPI accessibility tree.

    Nodes disappear while they are being walked (the UI re-renders constantly),
    so every tree access is guarded and a half-read tree is treated as no data.
    """

    def __init__(self, app_name: str = "lumo-desktop"):
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        self._A = Atspi
        self._app_name = app_name

    def entries(self) -> list[Entry]:
        try:
            app = self._app()
            if app is None:
                return []
            composer = self._find_composer(app)
            if composer is None:
                return []
            container = self._A.Accessible.get_parent(composer)
            entries: list[Entry] = []
            index = 0
            while True:
                try:
                    child = container.get_child_at_index(index)
                except Exception:
                    break
                if child is None:
                    break
                if self._role(child) == self._A.Role.LANDMARK:
                    break
                entries.extend(self._entries(child))
                index += 1
            if self._has_stop_button(composer):
                entries.append(Entry("stop", ""))
            return entries
        except Exception:
            return []

    def _role(self, node):
        try:
            return node.get_role()
        except Exception:
            return None

    def _name(self, node) -> str:
        try:
            return node.get_name() or ""
        except Exception:
            return ""

    def _children(self, node, limit: int = 400):
        try:
            count = node.get_child_count()
        except Exception:
            return
        for i in range(min(count, limit)):
            try:
                child = node.get_child_at_index(i)
            except Exception:
                child = None
            if child is not None:
                yield child

    def _app(self):
        desktop = self._A.get_desktop(0)
        for child in self._children(desktop):
            if self._name(child) == self._app_name:
                return child
        return None

    def _find_composer(self, node):
        if self._role(node) == self._A.Role.LANDMARK and self._name(node).startswith(COMPOSER_PREFIX):
            return node
        for child in self._children(node):
            found = self._find_composer(child)
            if found is not None:
                return found
        return None

    def _has_stop_button(self, node) -> bool:
        if self._role(node) == self._A.Role.BUTTON and self._name(node) == STOP_BUTTON:
            return True
        return any(self._has_stop_button(child) for child in self._children(node))

    def _entries(self, node) -> list[Entry]:
        role = self._role(node)
        if role == self._A.Role.SECTION:
            text = self._text(node)
            return [Entry("user", text)] if text else []
        if role == self._A.Role.PARAGRAPH:
            text = self._text(node)
            return [Entry("paragraph", text)] if text else []
        if role == self._A.Role.HEADING:
            name = self._name(node).strip()
            return [Entry("heading", name)] if name else []
        if role == self._A.Role.LIST:
            items = []
            for item in self._children(node):
                name = self._name(item).strip()
                if name:
                    items.append(Entry("list_item", name))
            return items
        return []

    def _text(self, node) -> str:
        try:
            iface = node.get_text_iface()
            if iface is None:
                return ""
            count = iface.get_character_count()
            if not count:
                return ""
            text = self._A.Text.get_text(node, 0, count)
            return text.replace(_OBJECT_REPLACEMENT, "").strip()
        except Exception:
            return ""
