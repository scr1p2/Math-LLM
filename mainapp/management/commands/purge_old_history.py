from django.core.management.base import BaseCommand

from mainapp.history_service import purge_expired_history


class Command(BaseCommand):
    help = "Delete history entries older than the retention window."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=None,
            help="Retention override in days (defaults to HISTORY_RETENTION_DAYS).",
        )

    def handle(self, *args, **options):
        days = options["days"]
        if days is None:
            from django.conf import settings

            days = getattr(settings, "HISTORY_RETENTION_DAYS", 30)
        count = purge_expired_history(days)
        self.stdout.write(self.style.SUCCESS(f"Deleted {count} expired history entries."))