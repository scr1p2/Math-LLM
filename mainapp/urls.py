"""Named URL routes for pages and actions owned by the main application."""

from django.urls import path

from . import auth_views, resume_views, views

urlpatterns = [
    path('accounts/signup/', auth_views.signup, name='signup'),
    path(
        'accounts/login/',
        auth_views.login_view,
        name='login',
    ),
    path('accounts/logout/', auth_views.logout_view, name='logout'),
    path('health/', views.health, name='health'),
    path('health', views.health, name='health_bare'),
    path('', views.homepage, name='homepage'),
    path('about/', views.about, name='about'),
    path('llms/', views.llms, name='llms'),
    path('generator/', views.generator, name='generator'),
    path('generator/generate/', views.generator_generate, name='generator_generate'),
    path('generator/save/', resume_views.save_generator_progress, name='generator_save'),
    path('generator/resume/', resume_views.resume_generator, name='generator_resume'),
    path('runs/cancel/', resume_views.cancel_run, name='cancel_run'),
    path('generator/pdf/', views.generator_pdf, name='generator_pdf'),
    path('graph/', resume_views.graph_page, name='graph'),
    path('graph/save/', resume_views.save_graph, name='graph_save'),
    path('graph/load/<int:pk>/', resume_views.load_graph, name='graph_load'),
    path('history/', views.history_list, name='history'),
    path('history/clear/', views.history_clear, name='history_clear'),
    path('history/<int:pk>/resume-data/', resume_views.history_resume_data, name='history_resume_data'),
    path('history/<int:pk>/', views.history_detail, name='history_detail'),
    path('history/<int:pk>/delete/', views.history_delete, name='history_delete'),
    path('history/<int:pk>/pdf/', views.history_pdf, name='history_pdf'),
    path('history/<int:pk>/resume/', views.history_resume, name='history_resume'),
    path('history/<int:pk>/restore/', views.history_restore, name='history_restore'),
    path(
        'pdf/preview/<str:token>/<str:filename>',
        views.pdf_preview,
        name='pdf_preview',
    ),
    path('solver/', views.solver, name='solver'),
    path('solver/save/', resume_views.save_solver_progress, name='solver_save'),
    path('solver/resume/', resume_views.resume_solver, name='solver_resume'),
    path('solver/guidance/', views.solver_guidance, name='solver_guidance'),
]