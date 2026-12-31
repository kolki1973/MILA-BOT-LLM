"""Validate the initial offline-only hybrid configuration."""
from pathlib import Path
import tomllib
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]

def load_config(path=ROOT / "config/hybrid.toml"):
    with Path(path).open("rb") as source:
        config = tomllib.load(source)
    for key in ("binary","models"):
        value=Path(config["ollama"][key])
        if not value.is_absolute():config["ollama"][key]=str(ROOT/value)
    executable=Path(config["game"]["executable"])
    if not executable.is_absolute():config["game"]["executable"]=str(ROOT/executable)
    advisor = config["advisor"]
    endpoint = urlsplit(advisor["endpoint"])
    if (endpoint.scheme != "http" or endpoint.hostname not in
            {"127.0.0.1", "::1", "localhost"} or endpoint.username
            or endpoint.password or endpoint.query or endpoint.fragment
            or endpoint.path not in ("", "/")):
        raise ValueError("Ollama endpoint must be loopback HTTP")
    if advisor["mode"] != "advice_only" or advisor["allow_raw_commands"]:
        raise ValueError("Advisor cannot control the game directly")
    if config["ollama"]["cloud_enabled"]:
        raise ValueError("Cloud access is disabled")
    return config
