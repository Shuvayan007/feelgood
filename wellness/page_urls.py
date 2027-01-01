from django.urls import path

from . import log_pages, pages


def _week(name):
    """The routes of one half of Wellness."""
    page = {'page': name}
    return [
        path(f'{name}/', pages.week_view, page, name=name),
        path(f'{name}/generate/', pages.generate_view, page, name=f'{name}_generate'),
        path(f'{name}/clear/', pages.clear_view, page, name=f'{name}_clear'),
        path(f'{name}/pdf/', pages.pdf_view, page, name=f'{name}_pdf'),
        path(f'{name}/<int:pk>/', pages.entry_view, page, name=f'{name}_entry'),
    ]


urlpatterns = [
    path('', pages.overview_view, name='wellness'),
    *_week('nutrition'),
    *_week('activity'),
    path('activity/<int:pk>/log/', log_pages.lift_log_view, name='activity_log'),
    path('exercise-weights/', log_pages.lifts_view, name='lifts'),
    path('exercise-weights/log/', log_pages.lift_log_view, name='lift_log'),
    path('exercise-weights/history/', log_pages.lift_view, name='lift'),
    path('exercise-weights/<int:pk>/remove/', log_pages.lift_remove_view, name='lift_remove'),
    path('body/', log_pages.body_view, name='body'),
    path('body/<int:pk>/remove/', log_pages.body_remove_view, name='body_remove'),
]
