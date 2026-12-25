"""Named URL routes for pages and actions owned by the main application."""

from django.urls import path

from . import views

urlpatterns = [
    path('health/', views.health, name='health'),
    path('health', views.health, name='health_bare'),
    path('', views.homepage, name='homepage'),
    path('about/', views.about, name='about'),
    path('llms/', views.llms, name='llms'),
    path('generator/', views.generator, name='generator'),
    path('generator/generate/', views.generator_generate, name='generator_generate'),
    path('generator/pdf/', views.generator_pdf, name='generator_pdf'),
    path(
        'pdf/preview/<str:token>/<str:filename>',
        views.pdf_preview,
        name='pdf_preview',
    ),
    path('solver/', views.solver, name='solver'),
    path('solver/guidance/', views.solver_guidance, name='solver_guidance'),
]