from django.core.management.base import BaseCommand

from georepo.models.dataset_view import DatasetView
from georepo.utils.view_query import InvalidViewQuery, count_view_query


class Command(BaseCommand):
    """List the views with a query that is rejected. Nothing is changed."""

    help = 'List the dataset views with a query that is not allowed'

    def handle(self, *args, **options):
        views = DatasetView.objects.exclude(
            query_string__isnull=True
        ).exclude(query_string='').order_by('id')
        total = 0
        rejected = 0
        for view in views.iterator():
            total += 1
            try:
                count_view_query(view.query_string, view.dataset_id)
            except InvalidViewQuery as ex:
                reason = f'not allowed: {ex}'
            except Exception as ex:  # noqa
                reason = f'fails to run: {ex}'
            else:
                continue
            rejected += 1
            self.stdout.write(
                f'View {view.id} ({view.name}) {reason.strip()}\n'
                f'  {view.query_string}'
            )
        self.stdout.write(f'{rejected} of {total} view queries rejected')
