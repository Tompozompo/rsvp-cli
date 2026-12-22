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
    """Reads the Lumo desktop chat transcript through the AT-SPI accessibility tree."""

    def __init__(self, app_name: str = "lumo-desktop"):
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        self._A = Atspi
        self._app_name = app_name

    def entries(self) -> list[Entry]:
        app = self._app()
        if app is None:
            return []
        composer = self._find_composer(app)
        if composer is None:
            return []
        container = self._A.Accessible.get_parent(composer)
        entries: list[Entry] = []
        for i in range(container.get_child_count()):
            child = container.get_child_at_index(i)
            if child is None or child.get_role() == self._A.Role.LANDMARK:
                break
            entries.extend(self._entries(child))
        if self._has_stop_button(composer):
            entries.append(Entry("stop", ""))
        return entries

    def _app(self):
        desktop = self._A.get_desktop(0)
        for i in range(desktop.get_child_count()):
            child = desktop.get_child_at_index(i)
            if child is not None and child.get_name() == self._app_name:
                return child
        return None

    def _find_composer(self, node):
        if node.get_role() == self._A.Role.LANDMARK and (node.get_name() or "").startswith(COMPOSER_PREFIX):
            return node
        for i in range(min(node.get_child_count(), 400)):
            found = self._find_composer(node.get_child_at_index(i)) if node.get_child_at_index(i) else None
            if found is not None:
                return found
        return None

    def _has_stop_button(self, node) -> bool:
        if node.get_role() == self._A.Role.BUTTON and node.get_name() == STOP_BUTTON:
            return True
        for i in range(min(node.get_child_count(), 400)):
            child = node.get_child_at_index(i)
            if child is not None and self._has_stop_button(child):
                return True
        return False

    def _entries(self, node) -> list[Entry]:
        role = node.get_role()
        if role == self._A.Role.SECTION:
            text = self._text(node)
            return [Entry("user", text)] if text else []
        if role == self._A.Role.PARAGRAPH:
            text = self._text(node)
            return [Entry("paragraph", text)] if text and text != _OBJECT_REPLACEMENT else []
        if role == self._A.Role.HEADING:
            return [Entry("heading", (node.get_name() or "").strip())]
        if role == self._A.Role.LIST:
            items = []
            for i in range(node.get_child_count()):
                item = node.get_child_at_index(i)
                text = (item.get_name() or "").strip() if item else ""
                if text:
                    items.append(Entry("list_item", text))
            return items
        return []

    def _text(self, node) -> str:
        iface = node.get_text_iface()
        if iface is None:
            return ""
        count = iface.get_character_count()
        if not count:
            return ""
        text = self._A.Text.get_text(node, 0, count).replace(_OBJECT_REPLACEMENT, "").strip()
        return text
