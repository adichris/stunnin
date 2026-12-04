from django.core.management.base import BaseCommand

from apps.catalog.processing import process_queue


class Command(BaseCommand):
    help = "Transcode queued audio (64/128 kbps AAC) and probe queued videos. Safe to run concurrently."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=10, help="Max items of each kind per run")

    def handle(self, *args, limit, **options):
        n = process_queue(limit=limit, log=lambda msg: self.stdout.write(msg))
        if n:
            self.stdout.write(self.style.SUCCESS(f"Processed {n} item(s)."))
