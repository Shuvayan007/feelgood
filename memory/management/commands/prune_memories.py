from django.core.management.base import BaseCommand

from memory.services import prune_expired


class Command(BaseCommand):
    help = (
        'Delete expired chat memories, together with the older items they had replaced. '
        'Expired items are never used or shown either way; this only frees the rows. '
        'Safe to run as often as you like (for example daily).'
    )

    def handle(self, *args, **options):
        removed = prune_expired()
        self.stdout.write(f'Removed {removed} expired memory entr{"y" if removed == 1 else "ies"}.')
