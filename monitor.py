from dataclasses import dataclass, asdict
from datetime import datetime, timezone

@dataclass
class Event:
    stage: str
    data: dict
    ts: str

class Monitor:
    def __init__(self):
        self.events: list[Event] = []

    def log(self, stage: str, data: dict):
        ts = datetime.now(timezone.utc).isoformat()
        self.events.append(Event(stage=stage, data=data, ts=ts))

    def to_list(self):
        return [asdict(e) for e in self.events]
