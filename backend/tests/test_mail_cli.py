"""SMTP setup never prints credentials, grants access or enables MFA."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.mail_cli import main
from backend.mail_otp import MailDeliveryError, send_test_email


class MailSetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "smtp-password"
        self.secret = "test-password-'$\\! Unicode пароль"
        self.output = StringIO()
        self.environment = {
            "PARSER_SMTP_HOST": "smtp.example.org", "PARSER_SMTP_PORT": "465",
            "PARSER_SMTP_SECURITY": "ssl", "PARSER_SMTP_FROM": "sender@example.org",
            "PARSER_SMTP_USERNAME": "sender@example.org", "PARSER_SMTP_PASSWORD_FILE": str(self.path),
            "PARSER_AUTH_ENABLED": "1", "PARSER_AUTH_MFA_REQUIRED": "0", "PARSER_AUTH_AUDIT_ENABLED": "0",
        }

    def invoke(self, *, secret=None, error=None, action="configure-test"):
        with patch.dict("os.environ", self.environment), patch("backend.mail_cli.sys.stdin.isatty", return_value=True), \
             patch("backend.mail_cli.getpass", side_effect=secret or [self.secret, self.secret]), \
             patch("backend.mail_cli.send_test_email", side_effect=error) as send, \
             redirect_stdout(self.output), redirect_stderr(self.output):
            result = main([action, "--to", "Person@Example.org"])
            self.assertEqual(os.environ["PARSER_AUTH_MFA_REQUIRED"], "0")
            self.assertEqual(os.environ["PARSER_AUTH_AUDIT_ENABLED"], "0")
        self.assertNotIn(self.secret, self.output.getvalue())
        return result, send

    def test_saves_unchanged_password_only_after_smtp_accepts_and_keeps_login_policy(self):
        result, send = self.invoke()
        self.assertEqual(result, 0)
        send.assert_called_once_with("person@example.org", password=self.secret)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.secret)
        self.assertEqual(list(self.path.parent.glob(".smtp-password-*")), [])
        if os.name != "nt":
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_failed_delivery_does_not_replace_an_existing_secret_or_expose_smtp_response(self):
        self.path.write_text("previous-secret", encoding="utf-8")
        result, _ = self.invoke(error=MailDeliveryError("private SMTP server reply"))
        self.assertEqual(result, 1)
        self.assertEqual(self.path.read_text(), "previous-secret")
        self.assertNotIn("private SMTP", self.output.getvalue())
        self.assertEqual(list(self.path.parent.glob(".smtp-password-*")), [])

    def test_mismatch_and_empty_password_do_not_send_or_save(self):
        for values in (["first", "second"], [""], ["bad\npassword"]):
            result, send = self.invoke(secret=values)
            self.assertEqual(result, 1)
            send.assert_not_called()
            self.assertFalse(self.path.exists())

    def test_noninteractive_terminal_does_not_fall_back_to_echoed_password(self):
        with patch.dict("os.environ", self.environment), patch("backend.mail_cli.sys.stdin.isatty", return_value=False), \
             patch("backend.mail_cli.getpass") as password, patch("backend.mail_cli.send_test_email") as send, \
             redirect_stderr(self.output):
            self.assertEqual(main(["configure-test", "--to", "person@example.org"]), 1)
        password.assert_not_called()
        send.assert_not_called()

    def test_write_failure_keeps_previous_secret_and_cleans_private_temporary_file(self):
        self.path.write_text("previous-secret", encoding="utf-8")
        with patch("backend.mail_cli.os.replace", side_effect=OSError("private file details")):
            result, _ = self.invoke()
        self.assertEqual(result, 1)
        self.assertEqual(self.path.read_text(), "previous-secret")
        self.assertEqual(list(self.path.parent.glob(".smtp-password-*")), [])
        self.assertNotIn("private file details", self.output.getvalue())

    def test_retest_does_not_prompt_for_or_replace_password(self):
        self.path.write_text("previous-secret", encoding="utf-8")
        result, send = self.invoke(action="test")
        self.assertEqual(result, 0)
        send.assert_called_once_with("person@example.org", password=None)
        self.assertEqual(self.path.read_text(), "previous-secret")

    def test_invalid_recipient_and_relative_secret_path_fail_before_password_prompt(self):
        with patch.dict("os.environ", self.environment), patch("backend.mail_cli.sys.stdin.isatty", return_value=True), \
             patch("backend.mail_cli.getpass") as password, patch("backend.mail_cli.send_test_email") as send, redirect_stderr(self.output):
            self.assertEqual(main(["configure-test", "--to", "bad\nrecipient@example.org"]), 1)
            with patch.dict("os.environ", {"PARSER_SMTP_PASSWORD_FILE": "relative-secret"}):
                self.assertEqual(main(["configure-test", "--to", "person@example.org"]), 1)
        password.assert_not_called()
        send.assert_not_called()

    def test_tls_test_message_uses_entered_password_before_file_exists_and_has_no_login_code(self):
        with patch.dict("os.environ", self.environment), patch("backend.mail_otp.smtplib.SMTP_SSL") as factory:
            smtp = factory.return_value.__enter__.return_value
            smtp.send_message.return_value = {}
            send_test_email("person@example.org", password=self.secret)
            smtp.login.assert_called_once_with("sender@example.org", self.secret)
            message = smtp.send_message.call_args.args[0]
            self.assertIn("Проверка почты", str(message["Subject"]))
            self.assertIn("не содержит кода входа", message.get_content())
            self.assertNotIn(self.secret, message.as_string())
            self.assertTrue(factory.call_args.kwargs["context"].check_hostname)
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
