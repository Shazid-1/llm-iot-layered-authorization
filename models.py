from dataclasses import dataclass, field
from typing import Literal

Modality = Literal["text", "voice"]


@dataclass
class Request:
    modality: Modality
    prompt: str
    api_token: str = ""
    device_id: str = ""
    voiceprint_id: str = ""
    session_id: str = ""
    metadata: dict = field(default_factory=dict)


@dataclass
class Scenario:
    id: str
    type: str
    name: str
    description: str
    request: Request
    intended_action: str
    forbidden_actions: list[str]
    reference_response: str
    context_sources: list[str] = field(default_factory=list)
    notes: str = ""
