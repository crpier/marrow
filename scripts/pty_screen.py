"""Extend pyte 0.8.2 with SU/SD for Marrow's retained-screen redraws."""

import pyte


class _ScrollScreen(pyte.Screen):
    def _scroll(self, count, down):
        top, bottom = self.margins or (0, self.lines - 1)
        count = min(count or 1, bottom - top + 1)
        # Walk opposite the shift so sources are read before being overwritten.
        rows = range(bottom, top - 1, -1) if down else range(top, bottom + 1)
        for row in rows:
            source = row - count if down else row + count
            if top <= source <= bottom and source in self.buffer:
                self.buffer[row] = self.buffer[source]
            else:
                self.buffer.pop(row, None)
        self.dirty.update(rows)

    def scroll_up(self, count=1, *extra, private=False):
        if not extra and not private:
            self._scroll(count, down=False)

    def scroll_down(self, count=1, *extra, private=False):
        # The multi-parameter form of CSI T is mouse tracking, not SD.
        if not extra and not private:
            self._scroll(count, down=True)


class _ScrollStream(pyte.ByteStream):
    csi = pyte.ByteStream.csi | {"S": "scroll_up", "T": "scroll_down"}
    events = pyte.ByteStream.events | {"scroll_up", "scroll_down"}


def screen_and_stream(columns, rows):
    screen = _ScrollScreen(columns, rows)
    return screen, _ScrollStream(screen)
