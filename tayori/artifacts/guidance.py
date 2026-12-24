"""Advisory checks for declarative artifact references (not authorization)."""
from html.parser import HTMLParser


class References(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.data_aliases = set()
        self.action_aliases = set()

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if not value:
                continue
            if name == "data-tayori-action":
                self.action_aliases.add(value.strip())
            elif name in ("data-tayori-text", "data-tayori-value", "data-tayori-repeat", "data-tayori-image-field", "data-tayori-thumbnail-field", "data-tayori-href-field", "data-tayori-recipe-field"):
                alias, sep, _ = value.strip().partition(".")
                if sep and alias != "item":
                    self.data_aliases.add(alias)


def binding_warnings(html, bindings, actions):
    """Report aliases only; never expose underlying channel data or grant access."""
    refs = References()
    refs.feed(html)
    refs.close()
    warnings = []
    for kind, used, configured in (
        ("binding", refs.data_aliases, bindings),
        ("action", refs.action_aliases, actions),
    ):
        for alias in sorted(used - configured.keys()):
            warnings.append({"code": "INVALID_BINDING_REFERENCE" if kind == "binding"
                             else "ACTION_NOT_CONNECTED", "alias": alias})
        for alias in sorted(used & configured.keys()):
            if configured[alias] != "approved":
                warnings.append({"code": "BINDING_NOT_APPROVED", "alias": alias,
                                 "kind": kind})
        for alias in sorted(configured.keys() - used):
            warnings.append({"code": "UNUSED_BINDING", "alias": alias, "kind": kind})
    return warnings
