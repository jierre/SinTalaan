from django.urls import path
from . import views

urlpatterns = [
    # Auth & Home
    path('', views.home_view, name='home'),
    path('help-center/', views.help_center_view, name='help_center'),
    path('privacy/', views.privacy_policy, name='privacy_policy'),
    path('login/', views.login_view, name='login'),
    path('forgot-password/', views.forgot_password_view, name='forgot_password'),
    path('forgot-password/verify/', views.reset_password_verify_view, name='reset_password_verify'),
    path('forgot-password/new/', views.reset_password_confirm_view, name='reset_password_confirm'),
    path('register/', views.register_view, name='register'),
    path('verify-email/', views.verify_email_view, name='verify_email'),
    path('logout/', views.logout_view, name='logout'),

    # Student Portal
    path('student/', views.student_dashboard, name='student_dashboard'),
    path('student/appointments/', views.my_appointments, name='my_appointments'),
    path('student/chat/', views.consultation_chat, name='consultation_chat'),
    path('student/chat/<int:appointment_id>/', views.consultation_chat, name='consultation_chat_thread'),
    path('student/chat/<int:appointment_id>/messages/', views.consultation_chat_messages, name='consultation_chat_messages'),
    path('student/chat/attachment/<int:message_id>/', views.consultation_chat_attachment, name='consultation_chat_attachment'),
    path('chat/<str:ref_id>/messages/', views.chat_poll_messages, name='chat_poll_messages'),
    path('chat/<str:ref_id>/send/', views.chat_send_message, name='chat_send_message'),
    path('student/documents/', views.document_requests, name='document_requests'),
    path('student/documents/<int:doc_id>/download/', views.document_request_download, name='document_request_download'),
    path('student/documents/<int:doc_id>/cancel/', views.cancel_document_request, name='cancel_document_request'),
    path('student/book/', views.student_book, name='student_book'),
    path('student/suggestion/<int:appointment_id>/<str:action>/', views.respond_to_suggestion, name='respond_to_suggestion'),
    path('student/cancel/<int:appointment_id>/', views.cancel_appointment, name='cancel_appointment'),

    # Shared Appointment Detail & Notifications
    path('appointments/<int:appointment_id>/', views.appointment_detail, name='appointment_detail'),
    path('notifications/feed/', views.notifications_feed, name='notifications_feed'),

    # Professor Portal
    path('professor/', views.professor_dashboard, name='professor_dashboard'),
    path('professor/requests/', views.professor_requests, name='professor_requests'),
    path('professor/availability/', views.professor_availability, name='professor_availability'),
    path('professor/availability/google-sync/', views.google_calendar_sync, name='google_calendar_sync'),
    path('google-calendar/connect/', views.google_calendar_connect, name='google_calendar_connect'),
    path('google-calendar/callback/', views.google_calendar_callback, name='google_calendar_callback'),
    path('google-calendar/disconnect/', views.google_calendar_disconnect, name='google_calendar_disconnect'),
    path('professor/availability/<int:slot_id>/edit/', views.edit_slot, name='edit_slot'),
    path('professor/availability/<int:slot_id>/block/', views.toggle_block_slot, name='toggle_block_slot'),
    path('professor/availability/<int:slot_id>/delete/', views.delete_slot, name='delete_slot'),
    path('professor/calendar/', views.professor_calendar, name='professor_calendar'),
    path('professor/messages/', views.professor_messages, name='professor_messages'),
    path('professor/messages/<int:appointment_id>/', views.professor_messages, name='professor_messages_thread'),
    path('professor/documents/', views.professor_documents, name='professor_documents'),
    path('professor/documents/<int:doc_id>/<str:action>/', views.update_document_request_status, name='update_document_request_status'),
    path('professor/appointment/<int:appointment_id>/<str:action>/', views.update_appointment_status, name='update_appointment_status'),
    path('professor/admin-access/', views.professor_admin_access, name='professor_admin_access'),
    path('professor/admin-access/create-faculty/', views.professor_create_faculty, name='professor_create_faculty'),
    path('professor/admin-access/toggle-admin/<int:prof_id>/', views.professor_toggle_admin, name='professor_toggle_admin'),
]
