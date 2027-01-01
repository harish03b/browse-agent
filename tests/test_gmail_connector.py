import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from connectors.gmail_connector import Credentials, InstalledAppFlow, get_gmail_service


class ExpiredCredentials:
    expired = True
    refresh_token = "refresh-token"
    valid = False

    def refresh(self, request):
        raise RuntimeError("invalid_grant")


class GmailConnectorTests(unittest.TestCase):
    def test_expired_token_in_noninteractive_process_explains_secret_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            token_path = Path(directory) / "token.json"
            credentials_path = Path(directory) / "credentials.json"
            token_path.write_text("{}", encoding="utf-8")
            credentials_path.write_text("{}", encoding="utf-8")

            with (
                patch.object(
                    Credentials,
                    "from_authorized_user_file",
                    return_value=ExpiredCredentials(),
                ),
                patch("connectors.gmail_connector.sys.stdin.isatty", return_value=False),
                patch.object(InstalledAppFlow, "from_client_secrets_file") as start_oauth,
            ):
                with self.assertRaisesRegex(RuntimeError, "GMAIL_TOKEN_JSON") as raised:
                    get_gmail_service(str(credentials_path), str(token_path))

            self.assertIsInstance(raised.exception.__cause__, RuntimeError)
            start_oauth.assert_not_called()


if __name__ == "__main__":
    unittest.main()
