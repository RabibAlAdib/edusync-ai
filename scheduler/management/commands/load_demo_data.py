from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from demo_data.seed_default_accounts import load_default_account_trial_data
from demo_data.seed_exam_history import DemoDataError, load_demo_exam_history


class Command(BaseCommand):
    help = "Load clearly labeled demo history and default-account trial data."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist demo records in the configured database. Without this flag, no rows are written.",
        )

    def handle(self, *args, **options):
        if not options["apply"]:
            self.stdout.write(
                "No database changes made. Review demo_data/README.md, then rerun with --apply."
            )
            return
        try:
            with transaction.atomic():
                history_summary = load_demo_exam_history()
                account_summary = load_default_account_trial_data()
        except DemoDataError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(self.style.SUCCESS("Demo history loaded or already present:"))
        for key, value in history_summary.items():
            self.stdout.write(f"  {key}: {value}")
        self.stdout.write(self.style.SUCCESS("Default-account trial data loaded or already present:"))
        for key, value in account_summary.items():
            self.stdout.write(f"  {key}: {value}")
