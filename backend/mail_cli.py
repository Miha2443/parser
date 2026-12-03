"""Configure and test SMTP locally without changing login policy or printing secrets."""
import argparse
from getpass import GetPassWarning, getpass
import os
from pathlib import Path
import sys
import tempfile
import warnings

from backend.mail_otp import MailDeliveryError, normalize_email, send_test_email


def _save_password(path, password):
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("SMTP password file must be an absolute path, not a symlink")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = None
    try:
        # A private temporary file is atomically installed only after the SMTP
        # server accepted the test message. Never place credentials in argv.
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=".smtp-password-", delete=False) as handle:
            temporary = Path(handle.name)
            if os.name != "nt":
                os.fchmod(handle.fileno(), 0o600)
            handle.write(password)
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink():
            raise ValueError("SMTP password file must not be a symlink")
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("configure-test", "test"))
    parser.add_argument("--to", help="Test recipient; otherwise prompted locally")
    args = parser.parse_args(argv)
    try:
        recipient = normalize_email(args.to or input("Адрес для тестового письма: "))
        password = None
        path = None
        if args.action == "configure-test":
            if not sys.stdin.isatty():
                raise ValueError("Нужен интерактивный терминал: запустите docker compose run без -T и без перенаправления ввода")
            configured = os.environ.get("PARSER_SMTP_PASSWORD_FILE", "")
            if not configured:
                raise ValueError("Configure PARSER_SMTP_PASSWORD_FILE before saving the SMTP password")
            path = Path(configured)
            if not path.is_absolute() or path.is_symlink():
                raise ValueError("SMTP password file must be an absolute path, not a symlink")
            with warnings.catch_warnings():
                warnings.simplefilter("error", GetPassWarning)
                password = getpass("Пароль почты отправителя (ввод скрыт): ")
                if not password or len(password.encode("utf-8")) > 4096 or any(char in password for char in "\r\n\x00"):
                    raise ValueError("SMTP password must be nonempty and contain no line breaks")
                if password != getpass("Повторите пароль почты отправителя: "):
                    raise ValueError("Пароли не совпадают; настройки не изменены")
        send_test_email(recipient, password=password)
        print("SMTP-сервер принял тестовое письмо. Проверьте «Входящие» и «Спам».")
        if path is not None:
            _save_password(path, password)
            print("Пароль сохранён в закрытом файле внутри auth_state.")
        print("Аккаунты, роли и способ входа на сайт не изменялись.")
    except MailDeliveryError:
        print("Не удалось отправить тестовое письмо. Проверьте SMTP-параметры, пароль и доступ сервера к порту. Сохранённый пароль не заменён.", file=sys.stderr)
        return 1
    except GetPassWarning:
        print("Не удалось включить скрытый ввод. Запустите команду в интерактивном SSH-терминале без -T.", file=sys.stderr)
        return 1
    except (ValueError, EOFError, KeyboardInterrupt) as exc:
        print(str(exc) or "Отменено; вход на сайт не изменён", file=sys.stderr)
        return 1
    except OSError:
        print("Не удалось сохранить SMTP-пароль. Проверьте доступ к файлу внутри auth_state.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
