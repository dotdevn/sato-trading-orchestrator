#!/usr/bin/env python3
"""One-shot Robinhood MCP OAuth via dynamic client registration + browser PKCE."""

from __future__ import annotations

from sato.brokers.robinhood_mcp import perform_browser_oauth


def main() -> int:
    token = perform_browser_oauth()
    print("\nToken length:", len(token))
    print("Cached at ~/.sato/robinhood_token.json")
    print("You can also set ROBINHOOD_MCP_ACCESS_TOKEN in .env if you prefer.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
