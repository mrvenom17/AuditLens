"""Create or reset an account from the command line (TASK-009).

Accounts come from an Admin, from this script, or — for the pilot — from
invite-gated signup (ADR-017), whose invite codes this script can also issue.
The first Admin still has to come from somewhere outside the API. This script is
that somewhere, and TASK-009 requires it to stay a manual operation — it is
deliberately not exposed as an endpoint.

It also carries the password reset path. 05_SECURITY.md §10.2 rules out
self-service recovery for the POC and says an Admin resets manually via a
documented internal procedure; this is that procedure, which is better than the
"direct database action" 01_REQUIREMENTS.md contemplated because it goes through
the same hashing code the login path verifies against.

Usage:
    python -m app.scripts.seed_admin create --email a@firm.com --name "Ada" --role admin
    python -m app.scripts.seed_admin create --email t@x.com --name "Tess" --role reviewer \\
        --clone-starter-corpus
    python -m app.scripts.seed_admin reset-password --email a@firm.com
    python -m app.scripts.seed_admin list
    python -m app.scripts.seed_admin invite-code create --max-uses 5 --expires-days 30 \\
        --note "LinkedIn Sept post"
"""

from __future__ import annotations

import argparse
import getpass
import secrets
import string
import sys
from datetime import UTC, datetime, timedelta

from app.auth.password import hash_password
from app.db.session import session_scope
from app.models.enums import Role
from app.repositories.user import SessionRepository, UserRepository
from app.schemas.invite import InviteCodeCreate
from app.services.admin import AdminService
from app.services.control_corpus import ControlCorpusService

MIN_PASSWORD_LENGTH = 12


def _generate_password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(24))


def _prompt_password() -> str:
    """Read a password without echoing it, and never from argv.

    A password passed as a command-line argument lands in the shell history and
    in the process list, which is exactly the persistent-log exposure TASK-009's
    security requirement rules out.
    """
    first = getpass.getpass("Password (leave blank to generate one): ")
    if not first:
        generated = _generate_password()
        # Printed to the terminal only. The caller is expected to hand it over
        # out of band and have the recipient change it.
        print(f"\nGenerated password: {generated}\n", file=sys.stderr)
        return generated
    if len(first) < MIN_PASSWORD_LENGTH:
        raise SystemExit(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if first != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords did not match.")
    return first


def create_user(email: str, name: str, role: Role, *, clone_starter_corpus: bool = False) -> None:
    with session_scope() as db:
        users = UserRepository(db)
        if users.get_by_email(email) is not None:
            raise SystemExit(f"An account already exists for {email}.")
        password = _prompt_password()
        user = users.create(
            email=email, password_hash=hash_password(password), name=name, role=role
        )
        print(f"Created {role.value} account {user.email} (id {user.id}).")
        if clone_starter_corpus:
            # ADR-016: without this a new pilot user scopes against the shared
            # templates until they clone or import — which works, but leaves
            # them nothing of their own to edit.
            cloned = ControlCorpusService(db).clone_templates(user.id)
            print(f"Cloned {len(cloned)} starter controls into their corpus.")


def reset_password(email: str) -> None:
    with session_scope() as db:
        users = UserRepository(db)
        user = users.get_by_email(email)
        if user is None:
            raise SystemExit(f"No account found for {email}.")
        user.password_hash = hash_password(_prompt_password())
        # A password reset that leaves existing sessions alive is not a reset:
        # if the reason for resetting was a suspected compromise, the attacker's
        # cookie would keep working.
        revoked = SessionRepository(db).revoke_all_for_user(user.id)
        print(f"Password reset for {user.email}. Revoked {revoked} active session(s).")


def create_invite_code(max_uses: int, expires_days: int | None, note: str | None) -> None:
    expires_at = datetime.now(UTC) + timedelta(days=expires_days) if expires_days else None
    with session_scope() as db:
        invite, code = AdminService(db).create_invite_code(
            InviteCodeCreate(max_uses=max_uses, expires_at=expires_at, note=note),
            created_by=None,
        )
        # Shown once. Only its hash is stored, so it cannot be looked up later.
        print(f"Invite code: {code}")
        print(f"  uses {invite.max_uses}, expires {expires_at or 'never'}, note {note or '-'}")


def list_users() -> None:
    with session_scope() as db:
        for user in UserRepository(db).list_users():
            state = "active" if user.is_active else "inactive"
            print(f"{user.email:<40} {user.role.value:<10} {state}")


def main() -> None:
    parser = argparse.ArgumentParser(description="AuditLens account management.")
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create", help="create an account")
    create.add_argument("--email", required=True)
    create.add_argument("--name", required=True)
    create.add_argument(
        "--role", required=True, choices=[r.value for r in Role], help="auditor, reviewer or admin"
    )
    create.add_argument(
        "--clone-starter-corpus",
        action="store_true",
        help="copy the shared template corpus into the new account (ADR-016)",
    )

    reset = sub.add_parser("reset-password", help="reset an account's password")
    reset.add_argument("--email", required=True)

    sub.add_parser("list", help="list accounts")

    invite = sub.add_parser("invite-code", help="signup invite codes (ADR-017)")
    invite_sub = invite.add_subparsers(dest="invite_command", required=True)
    invite_create = invite_sub.add_parser("create", help="issue an invite code")
    invite_create.add_argument("--max-uses", type=int, default=1)
    invite_create.add_argument("--expires-days", type=int)
    invite_create.add_argument("--note", help="which channel it went out through")

    args = parser.parse_args()
    if args.command == "create":
        create_user(
            args.email, args.name, Role(args.role), clone_starter_corpus=args.clone_starter_corpus
        )
    elif args.command == "reset-password":
        reset_password(args.email)
    elif args.command == "invite-code":
        create_invite_code(args.max_uses, args.expires_days, args.note)
    else:
        list_users()


if __name__ == "__main__":
    main()
