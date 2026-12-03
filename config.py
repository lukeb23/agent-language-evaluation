"""Shared settings for all conditions. Environment overrides apply to the entire study."""
import os
from dataclasses import dataclass, fields

from dotenv import load_dotenv
from setup_tasks import ROOT

MODEL = "gpt-5.6-luna"
AZURE_API_VERSION = "2024-10-21"
IMAGE = "language-trial:local"


@dataclass(frozen=True)
class Settings:
    command_seconds: int = 15
    trial_seconds: int = 300
    api_seconds: int = 45
    retries: int = 1
    tool_calls: int = 30
    output_bytes: int = 8192  # per stream
    completion_tokens: int = 4096
    workspace_mib: int = 8
    temp_mib: int = 8
    memory_mib: int = 192
    cpus: int = 1
    processes: int = 48
    reasoning: str = "medium"

    @classmethod
    def load(cls):
        load_dotenv(ROOT / ".env")
        values = {}
        for field in fields(cls):
            variable = "TRIAL_SECONDS" if field.name == "trial_seconds" else "TRIAL_" + field.name.upper()
            raw = os.getenv(variable, field.default)
            if field.type is int:
                raw = int(raw)
                minimum = 0 if field.name == "retries" else 1
                if raw < minimum:
                    raise ValueError(f"Invalid setting: {field.name}")
            values[field.name] = raw
        if values["reasoning"] not in {"none", "low", "medium", "high", "xhigh", "max"}:
            raise ValueError("Invalid reasoning effort")
        return cls(**values)
