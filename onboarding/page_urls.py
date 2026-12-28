from django.urls import path

from . import pages

urlpatterns = [
    path('', pages.intro_view, name='onboarding'),
    path('start/', pages.start_view, name='onboarding_start'),
    path('eligibility/', pages.eligibility_view, name='onboarding_eligibility'),
    path('chat/', pages.chat_view, name='onboarding_chat'),
    path('review/', pages.review_view, name='onboarding_review'),
    path('confirm/', pages.confirm_view, name='onboarding_confirm'),
    path('done/', pages.done_view, name='onboarding_done'),
    path('answers/<str:field_id>/', pages.answer_view, name='onboarding_answer'),
]
