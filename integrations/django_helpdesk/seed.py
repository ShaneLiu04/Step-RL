"""Seed a fresh django-helpdesk database through its own ORM (AR037).

    DESK_DB=path/to/db.sqlite3 python seed.py
"""

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "deskhost.settings")

import django  # noqa: E402

django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.core.management import call_command  # noqa: E402
from helpdesk.models import Queue, Ticket  # noqa: E402

LOCAL_LOGIN = "local-eval-only"  # throwaway credential for a loopback-only test instance
AGENTS = ("alice", "bob", "carol", "dave")
BASE = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

TICKETS = [
    # queue, title, submitter, owner, status, priority, due in days
    ("it", "VPN not connecting", "li.na@example.org", "alice", 1, 2, 2),
    ("it", "Printer jam on floor 3", "wang.lei@example.org", None, 1, 4, None),
    ("it", "Mailbox quota warning", "sun.yue@example.org", "bob", 2, 3, 5),
    ("it", "Expense system login fails", "zhou.hang@example.org", "carol", 1, 1, 1),
    ("it", "New hire account setup", "wu.tong@example.org", None, 1, 3, 3),
    ("it", "Laptop battery replacement", "feng.xue@example.org", None, 3, 4, None),
    ("it", "Repository access request", "chen.chen@example.org", "dave", 1, 3, 4),
    ("fac", "Projector shows no signal", "zheng.kai@example.org", "bob", 1, 2, 2),
    ("fac", "Air conditioning too cold", "han.mei@example.org", None, 1, 4, None),
    ("fac", "VPN not connecting", "guo.jing@example.org", None, 1, 3, 6),
    ("fac", "Broken chair in room 204", "ma.li@example.org", "carol", 2, 5, None),
    ("it", "Wi-Fi drops in meeting room", "xu.fan@example.org", "alice", 1, 3, 3),
]


def main() -> None:
    call_command("migrate", verbosity=0)
    User = get_user_model()
    admin = User.objects.create_superuser("admin", "admin@example.org", LOCAL_LOGIN)
    users = {"admin": admin}
    for name in AGENTS:
        users[name] = User.objects.create_user(name, f"{name}@example.org", LOCAL_LOGIN, is_staff=True)
    # The transaction shell's read channel: django-helpdesk's REST API needs a staff account.
    User.objects.create_user("reader", "reader@example.org", LOCAL_LOGIN, is_staff=True)
    queues = {
        "it": Queue.objects.create(title="IT Support", slug="it", email_address="it@example.org"),
        "fac": Queue.objects.create(title="Facilities", slug="fac", email_address="fac@example.org"),
    }
    for i, (queue, title, submitter, owner, status, priority, due) in enumerate(TICKETS):
        ticket = Ticket.objects.create(
            title=title, queue=queues[queue], submitter_email=submitter,
            assigned_to=users[owner] if owner else None, status=status, priority=priority,
            description=f"{title} - reported by {submitter}.",
            due_date=BASE + timedelta(days=due) if due is not None else None,
        )
        Ticket.objects.filter(pk=ticket.pk).update(created=BASE - timedelta(hours=len(TICKETS) - i))
    print(f"seeded {Ticket.objects.count()} tickets, {len(users)} users")


if __name__ == "__main__":
    main()
