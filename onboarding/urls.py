from django.urls import path

from . import views

urlpatterns = [
    path('', views.StateView.as_view(), name='api_onboarding_state'),
    path('questionnaire/', views.QuestionnaireView.as_view(), name='api_onboarding_questionnaire'),
    path('review/', views.ReviewView.as_view(), name='api_onboarding_review'),
    path('answers/<str:field_id>/', views.AnswerView.as_view(), name='api_onboarding_answer'),
    path(
        'sections/<str:section_id>/skip/',
        views.SectionResolveView.as_view(action='skip'),
        name='api_onboarding_section_skip',
    ),
    path(
        'sections/<str:section_id>/decline/',
        views.SectionResolveView.as_view(action='decline'),
        name='api_onboarding_section_decline',
    ),
    path(
        'drafts/<str:field_id>/confirm/', views.DraftConfirmView.as_view(),
        name='api_onboarding_draft_confirm',
    ),
    path('drafts/<str:field_id>/', views.DraftView.as_view(), name='api_onboarding_draft'),
    path('complete/', views.CompleteView.as_view(), name='api_onboarding_complete'),
    path(
        'conversation/', views.ConversationView.as_view(), name='api_onboarding_conversation',
    ),
    path('chat/', views.ChatView.as_view(), name='api_onboarding_chat'),
]
