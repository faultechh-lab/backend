from django.core.management.base import BaseCommand

from accounts.expiry import sync_memberships


class Command(BaseCommand):
    help = 'Süresi dolan Premium üyelikleri ücretsiz yapar ve yenilenenleri etkinleştirir.'

    def add_arguments(self, parser):
        modes = parser.add_mutually_exclusive_group()
        modes.add_argument('--schedule', action='store_true', help='Run immediately and at each minute.')
        modes.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        if options['schedule']:
            from accounts.expiry_schedule import schedule
            schedule()
            return
        expired, renewed = sync_memberships(dry_run=options['dry_run'])
        self.stdout.write(f'Süresi dolan hesap sayısı {expired}, yenilenen hesap sayısı {renewed}')
