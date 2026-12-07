from django.urls import path
from . import views

urlpatterns = [
    # Auth & Home
    path('', views.home_view, name='home'),
    path('login/', views.login_view, name='login'),
    path('register/', views.register_view, name='register'),
    path('verify-email/', views.verify_email_view, name='verify_email'),
    path('logout/', views.logout_view, name='logout'),

    # Student Portal (2 Tabs + Actions)
    path('student/', views.student_dashboard, name='student_dashboard'),
    path('student/book/', views.student_book, name='student_book'),
    path('student/suggestion/<int:appointment_id>/<str:action>/', views.respond_to_suggestion, name='respond_to_suggestion'),
    path('student/cancel/<int:appointment_id>/', views.cancel_appointment, name='cancel_appointment'),

    # Shared Appointment Detail
    path('appointments/<int:appointment_id>/', views.appointment_detail, name='appointment_detail'),

    # Professor Portal (3 Tabs + Actions)
    path('professor/', views.professor_dashboard, name='professor_dashboard'),
    path('professor/availability/', views.professor_availability, name='professor_availability'),
    path('professor/availability/<int:slot_id>/delete/', views.delete_slot, name='delete_slot'),
    path('professor/calendar/', views.professor_calendar, name='professor_calendar'),
    path('professor/appointment/<int:appointment_id>/<str:action>/', views.update_appointment_status, name='update_appointment_status'),
]
