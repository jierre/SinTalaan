from django.urls import path
from . import views

urlpatterns = [
    path('', views.home_redirect, name='home'),
    path('login/', views.login_view, name='login'),
    path('register/', views.register_view, name='register'),
    path('logout/', views.logout_view, name='logout'),

    # Student URLs
    path('student/', views.student_dashboard, name='student_dashboard'),
    path('student/book/<int:slot_id>/', views.book_appointment, name='book_appointment'),
    path('student/request-schedule/', views.request_custom_appointment, name='request_custom_appointment'),
    path('student/suggestion/<int:appointment_id>/<str:action>/', views.respond_to_suggestion, name='respond_to_suggestion'),
    path('student/cancel/<int:appointment_id>/', views.cancel_appointment, name='cancel_appointment'),

    # Professor URLs
    path('professor/', views.professor_dashboard, name='professor_dashboard'),
    path('professor/add-slot/', views.add_slot, name='add_slot'),
    path('professor/appointment/<int:appointment_id>/<str:action>/', views.update_appointment_status, name='update_appointment_status'),
]
