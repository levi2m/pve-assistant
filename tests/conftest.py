"""Tests never read this machine's own configuration: on an installed host /etc/pve-assistant exists, and may not even be readable."""
import os

os.environ["ASSISTANT_CONFIG"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-such-config.toml")
os.environ.pop("ASSISTANT_DRYRUN", None)
