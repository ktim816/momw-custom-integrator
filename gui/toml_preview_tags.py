"""TomlPreview tagging mixin: syntax tags for keys, values and content."""
from gui.toml_preview import _KEY, _LITERAL, _SCAN, _STRING


class TomlPreviewTags:
    def _tag(self, buf, name, start, end):
        if end > start:
            buf.apply_tag_by_name(
                name, buf.get_iter_at_offset(start), buf.get_iter_at_offset(end))

    def _tag_content(self, buf, text, off):
        """Syntax tags for one TOML line; offset is its buffer position."""
        if self._in_block:
            close = text.find(self._in_block)
            if close == -1:
                self._tag(buf, "string", off, off + len(text))
                return
            self._tag(buf, "string", off, off + close + 3)
            self._in_block = ""
            self._tag_content(buf, text[close + 3:], off + close + 3)
            return
        stripped = text.lstrip()
        lead = len(text) - len(stripped)
        if not stripped:
            return
        if stripped.startswith("#"):
            self._tag(buf, "comment", off + lead, off + len(text))
            return
        if stripped.startswith("["):
            close = text.find("]", off + lead)
            end = close + 1 if close != -1 else len(text)
            self._tag(buf, "heading", off + lead, off + end)
            return
        m = _KEY.match(text, lead)
        if m:
            self._tag(buf, "key", off + m.start(1), off + m.end(1))
            eq = text.find("=", m.end(1))
            self._tag(buf, "punct", off + eq, off + eq + 1)
            self._tag_value(buf, text, m.end(), off)
            return
        self._tag_scan(buf, text, off)

    def _tag_value(self, buf, text, vs, off):
        # _KEY ends at '=', so the value may start after spaces or a tab
        while vs < len(text) and text[vs] in " \t":
            vs += 1
        value = text[vs:]
        if value.startswith(('"""', "'''")):
            delim = value[:3]
            close = text.find(delim, vs + 3)
            if close == -1:
                self._tag(buf, "string", off + vs, off + vs + 3)
                self._in_block = delim
                self._tag(buf, "string", off + vs + 3, off + len(text))
            else:
                # triple-quoted string closed on its own line
                self._tag(buf, "string", off + vs, off + close + 3)
                self._tag_content(buf, text[close + 3:], off + close + 3)
        elif value.startswith('"'):
            m = _STRING.match(text, vs)
            end = m.end() if m else len(text)
            self._tag(buf, "string", off + vs, off + end)
        elif value.startswith("'"):
            m = _LITERAL.match(text, vs)
            end = m.end() if m else len(text)
            self._tag(buf, "string", off + vs, off + end)
        elif value.startswith("["):
            self._tag_scan(buf, text, off, start=vs)

    def _tag_scan(self, buf, text, off, start=0):
        for m in _SCAN.finditer(text, start):
            tok = m.group(0)
            if tok.startswith("#"):
                self._tag(buf, "comment", off + m.start(), off + len(text))
                break
            role = "string" if tok[0] in ('"', "'") else "punct"
            self._tag(buf, role, off + m.start(), off + m.end())
