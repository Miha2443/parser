"""Manage accounts locally; passwords are never command-line arguments."""
import argparse
from dataclasses import replace
from getpass import getpass
import sys
import sqlite3

from backend.auth import AuthSettings, AuthStore, ROLES


def password(username, *, temporary=False):
    policy = "temporary, any non-empty password" if temporary else "at least 14 characters"
    first = getpass(f"New password for {username} ({policy}): ")
    if first != getpass("Repeat password: "):
        raise ValueError("Passwords do not match")
    return first


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", help="Override PARSER_AUTH_DB")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("bootstrap", help="Create the initial analyst and viewer accounts interactively")
    edit = actions.add_parser("set-user", help="Set a temporary password and role; require password change and revoke sessions")
    edit.add_argument("username")
    edit.add_argument("--role", choices=sorted(ROLES), required=True)
    for action in ("disable", "revoke"):
        sub = actions.add_parser(action)
        sub.add_argument("username")
    actions.add_parser("list")
    create = actions.add_parser("create-user", help="Create a personal viewer with a temporary password (refuses existing users)")
    create.add_argument("username")
    create.add_argument("--email", help="Login email bound to this personal account")
    mail = actions.add_parser("set-email", help="Set/change the login email locally; revoke sessions and codes")
    mail.add_argument("username")
    mail.add_argument("email")
    role = actions.add_parser("set-role", help="Change role locally; revoke existing sessions")
    role.add_argument("username")
    role.add_argument("--role", choices=sorted(ROLES), required=True)
    reset = actions.add_parser("reset-mfa", help="Reset a lost authenticator locally; revoke all sessions")
    reset.add_argument("username")
    audit = actions.add_parser("audit-access", help="Grant/revoke audit reader permission locally")
    audit.add_argument("username")
    audit.add_argument("--revoke", action="store_true")
    events = actions.add_parser("audit", help="Print recent audit events as JSON Lines; no passwords or tokens")
    events.add_argument("--limit", type=int, default=100)
    events.add_argument("--before", type=int)
    events.add_argument("--username")
    args = parser.parse_args(argv)
    settings = AuthSettings.from_environment()
    if args.db:
        from pathlib import Path
        settings = replace(settings, database=Path(args.db))
    store = AuthStore(settings)
    try:
        if args.action == "bootstrap":
            if store.list_users():
                raise ValueError("Accounts already exist. Use set-user to change or add an account.")
            store.bootstrap({username: password(username) for username in ("analyst", "viewer")})
            print("Created analyst and viewer. Passwords are not stored in plaintext.")
        elif args.action == "set-user":
            store.set_user(args.username, password(args.username, temporary=True), args.role, temporary=True)
            print("Temporary password saved; sessions revoked. User must change it at next login.")
        elif args.action == "disable":
            store.disable_user(args.username)
            print("Account disabled; its sessions are revoked.")
        elif args.action == "revoke":
            store.revoke_all(args.username)
            print("Account sessions revoked.")
        elif args.action == "create-user":
            if settings.mfa_required and settings.mfa_method == "email" and not args.email:
                raise ValueError("Email login requires --email employee@example.org")
            store.create_user(args.username, password(args.username, temporary=True), email=args.email)
            print("Personal viewer account created. User must change the temporary password at first login.")
        elif args.action == "set-email":
            store.set_email(args.username, args.email)
            print("Login email saved; sessions and pending codes revoked.")
        elif args.action == "set-role":
            store.set_role(args.username, args.role)
            print("Role changed; existing sessions revoked.")
        elif args.action == "reset-mfa":
            store.reset_mfa(args.username)
            print("Authenticator reset; sessions revoked. Verify the person's identity before their next enrollment.")
        elif args.action == "audit-access":
            store.grant_audit(args.username, not args.revoke)
            print("Audit permission updated.")
        elif args.action == "audit":
            import json
            for row in store.read_audit(before=args.before, username=args.username, limit=args.limit):
                print(json.dumps(row, ensure_ascii=False))
        else:
            for row in store.list_security_users():
                mfa = ("email-ready" if row["email"] else "email-missing") if settings.mfa_method == "email" else ("totp-on" if row["mfa"] else "totp-pending")
                print(f"{row['username']}\t{row['role']}\t{'enabled' if row['enabled'] else 'disabled'}\temail={row['email'] or '-'}\tpassword={'temporary' if row['must_change_password'] else 'personal'}\tmfa={mfa}\taudit={'yes' if row['audit'] else 'no'}")
    except (ValueError, EOFError, KeyboardInterrupt) as exc:
        print(str(exc) or "Cancelled", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error):
        print("Cannot access the account database; check its path and permissions.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
