"""Optional outbox adapter, independent of the event transport."""


class ChangeAdapter:
    def __init__(self, monitor):
        self.monitor = monitor

    def deliver(self, event):
        """Outbox event per commit. Only the current acknowledged token can be deduplicated."""
        m = self.monitor
        if (
            not m.dirty
            and m.position
            and event["position"] == m.cursor
        ):
            try:
                current = m.position()
            except Exception as err:
                return m._hold(type(err).__name__, True)
            if current == m.cursor:
                return dict(action="duplicate", position=m.cursor, revision=m.revision)
        return m.refresh(
            event["changes"], previous=event["previous"], position=event["position"]
        )
