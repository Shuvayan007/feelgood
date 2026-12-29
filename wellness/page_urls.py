from django.urls import path

from . import pages


def _week(name):
    """The routes of one half of Wellness."""
    page = {'page': name}
    return [
        path(f'{name}/', pages.week_view, page, name=name),
        path(f'{name}/generate/', pages.generate_view, page, name=f'{name}_generate'),
        path(f'{name}/clear/', pages.clear_view, page, name=f'{name}_clear'),
        path(f'{name}/<int:pk>/', pages.entry_view, page, name=f'{name}_entry'),
    ]


urlpatterns = [
    path('', pages.overview_view, name='wellness'),
    *_week('nutrition'),
    *_week('activity'),
]
