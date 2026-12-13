"""One-time sign-in. Prints the refresh token to this terminal only; put it in .env."""

from google_auth_oauthlib.flow import InstalledAppFlow

from backend.settings import get_settings
from mcp_servers.google_workspace.server import SCOPES


def main() -> None:
    settings = get_settings()
    if not settings.google_client_id:
        raise SystemExit("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env first.")
    config = {
        "installed": {
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret.get_secret_value(),
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }
    flow = InstalledAppFlow.from_client_config(config, SCOPES)
    credentials = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    print(f"GOOGLE_REFRESH_TOKEN={credentials.refresh_token}")


if __name__ == "__main__":
    main()
