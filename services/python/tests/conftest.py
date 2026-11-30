"""Test-wide settings."""
import os

# The bridge keeps MCP credentials in the macOS login Keychain. Tests must never write to the real Keychain:
# they use a private 0600 file in each test's own state folder instead (tests that check the Keychain path inject a fake store).
os.environ.setdefault("JARVIS_MCP_SECRETS", "file")

# Never open the real Tailscale app from a test (the bridge does that at startup on a real Mac).
os.environ.setdefault("JARVIS_NO_TAILSCALE_AUTOSTART", "1")
