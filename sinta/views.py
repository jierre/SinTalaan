import calendar
import json
import math
import os
import secrets
import urllib.error
from urllib.parse import urlparse
import uuid
from collections import Counter
from datetime import date, datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, authenticate, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction, IntegrityError
from django.db.models import Q, Count
from django.http import HttpResponseForbidden, JsonResponse, FileResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from .emails import send_brevo_otp_email, send_brevo_password_reset_email, send_faculty_onboarding_email
from .google_calendar import (
    build_google_oauth_flow,
    encrypt_refresh_token,
    is_google_oauth_configured,
    revoke_professor_token,
    sync_appointment_created_or_updated,
    sync_appointment_deleted,
)
from .models import User, AvailabilitySlot, Appointment, Department, PendingRegistration, PasswordResetOTP, ConsultationMessage, DocumentRequest, normalize_person_name


def get_safe_redirect(request, default_name):
    next_url = request.POST.get('next') or request.GET.get('next')
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        return redirect(next_url)
    return redirect(default_name)


def parse_time_str(time_str):
    time_str = (time_str or '').strip()
    if not time_str:
        return None
    for fmt in ('%H:%M', '%H:%M:%S', '%I:%M %p', '%I:%M%p'):
        try:
            return datetime.strptime(time_str, fmt).time()
        except ValueError:
            continue
    return None


# --- AUTHENTICATION & ROLE ROUTING ---

def home_view(request):
    portal_url = None
    if request.user.is_authenticated:
        if request.user.role == User.Role.PROFESSOR:
            portal_url = 'professor_dashboard'
        elif request.user.role == User.Role.ADMIN or request.user.is_superuser:
            portal_url = '/admin/'
        else:
            portal_url = 'student_dashboard'
    return render(request, 'sinta/home.html', {
        'portal_url': portal_url,
    })


def help_center_view(request):
    return render(request, 'sinta/help_center.html')


def privacy_policy(request):
    portal_url = None
    if request.user.is_authenticated:
        if request.user.role == User.Role.PROFESSOR:
            portal_url = 'professor_dashboard'
        elif request.user.role == User.Role.ADMIN or request.user.is_superuser:
            portal_url = '/admin/'
        else:
            portal_url = 'student_dashboard'
    return render(request, 'sinta/privacy_policy.html', {
        'portal_url': portal_url,
        'support_email': None,
    })


def login_view(request):
    if request.user.is_authenticated:
        if request.user.role == User.Role.PROFESSOR:
            return redirect('professor_dashboard')
        elif request.user.role == User.Role.ADMIN or request.user.is_superuser:
            return redirect('/admin/')
        return redirect('student_dashboard')

    login_role = request.POST.get('login_role', User.Role.STUDENT).strip().upper() if request.method == 'POST' else User.Role.STUDENT
    identifier = ''

    if request.method == 'POST':
        identifier = (request.POST.get('username') or request.POST.get('identifier') or '').strip()
        password = request.POST.get('password', '')

        if not identifier or not password:
            messages.error(request, 'Please provide both your university identifier and password.')
            return render(request, 'sinta/login.html', {
                'login_role': login_role,
                'identifier': identifier,
            })

        # Look up user by university_id__iexact, email__iexact, or username__iexact
        user_match = User.objects.filter(
            Q(university_id__iexact=identifier) |
            Q(email__iexact=identifier) |
            Q(username__iexact=identifier)
        ).first()

        if user_match is None or not user_match.check_password(password):
            messages.error(request, 'Invalid credentials. Please verify your ID/email and password.')
            return render(request, 'sinta/login.html', {
                'login_role': login_role,
                'identifier': identifier,
            })

        if not user_match.is_active:
            messages.error(request, 'This account is currently inactive. Please contact the administrator.')
            return render(request, 'sinta/login.html', {
                'login_role': login_role,
                'identifier': identifier,
            })

        # Reject with clear error if user.role != login_role
        if user_match.role != login_role:
            role_labels = {
                User.Role.STUDENT: 'Student',
                User.Role.PROFESSOR: 'Faculty',
                User.Role.ADMIN: 'Administrator',
            }
            actual_label = role_labels.get(user_match.role, user_match.get_role_display())
            messages.error(
                request,
                f"Role mismatch: This account is registered as {actual_label}. "
                f"Please switch to the {actual_label} tab to sign in."
            )
            return render(request, 'sinta/login.html', {
                'login_role': login_role,
                'identifier': identifier,
            })

        # Log in the verified user
        login(request, user_match)
        if user_match.role == User.Role.PROFESSOR:
            return redirect('professor_dashboard')
        elif user_match.role == User.Role.ADMIN or user_match.is_superuser:
            return redirect('/admin/')
        return redirect('student_dashboard')

    return render(request, 'sinta/login.html', {
        'login_role': login_role,
        'identifier': identifier,
    })


def register_view(request):
    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        now = timezone.now()
        PendingRegistration.objects.filter(expires_at__lt=now).delete()

        university_id = request.POST.get('university_id', '').strip()
        username = request.POST.get('username', '').strip()
        first_name = normalize_person_name(request.POST.get('first_name', ''))
        last_name = normalize_person_name(request.POST.get('last_name', ''))
        section = request.POST.get('section', '').strip()
        email = request.POST.get('email', '').strip().lower()
        password = request.POST.get('password', '')

        if not username or not password:
            messages.error(request, 'Username and password are required.')
            return render(request, 'sinta/register.html')

        if not first_name or not last_name:
            messages.error(request, 'First name and last name are required.')
            return render(request, 'sinta/register.html')

        if not section:
            messages.error(request, 'Section is required.')
            return render(request, 'sinta/register.html')

        # PUP Student Number validation
        if 'university_id' in request.POST and not university_id:
            messages.error(request, 'PUP Student Number is required.')
            return render(request, 'sinta/register.html')

        if not email:
            messages.error(request, 'University Email is required.')
            return render(request, 'sinta/register.html')

        try:
            validate_email(email)
        except ValidationError:
            messages.error(request, 'Please enter a valid email address.')
            return render(request, 'sinta/register.html')

        if User.objects.filter(username__iexact=username).exists():
            messages.error(request, 'Username already taken.')
            return render(request, 'sinta/register.html')

        if university_id and User.objects.filter(university_id__iexact=university_id).exists():
            messages.error(request, 'PUP Student Number already registered.')
            return render(request, 'sinta/register.html')

        if User.objects.filter(email__iexact=email).exists():
            messages.error(request, 'University Email already registered.')
            return render(request, 'sinta/register.html')

        code = f"{secrets.randbelow(1_000_000):06d}"
        password_hash = make_password(password)
        otp_hash = PendingRegistration.hash_otp(email, code)
        expires_at = now + timedelta(minutes=10)

        PendingRegistration.objects.update_or_create(
            email=email,
            defaults={
                'student_number': university_id,
                'username': username,
                'first_name': first_name,
                'last_name': last_name,
                'section': section,
                'password_hash': password_hash,
                'otp_hash': otp_hash,
                'attempts': 0,
                'expires_at': expires_at,
                'last_sent_at': now,
            },
        )

        try:
            send_brevo_otp_email(email, first_name, code)
        except (urllib.error.HTTPError, urllib.error.URLError):
            messages.error(request, 'Unable to send verification email right now. Please try again.')
            return render(request, 'sinta/register.html')

        request.session['pending_reg_email'] = email
        messages.info(request, f'A 6-digit verification code has been sent to {email}.')
        return redirect('verify_email')

    return render(request, 'sinta/register.html')


def verify_email_view(request):
    if request.user.is_authenticated:
        return redirect('home')

    pending_email = request.session.get('pending_reg_email')
    if not pending_email:
        return redirect('register')

    pending = PendingRegistration.objects.filter(email__iexact=pending_email).first()
    if not pending:
        request.session.pop('pending_reg_email', None)
        return redirect('register')

    def build_context():
        elapsed = (timezone.now() - pending.last_sent_at).total_seconds()
        cooldown = max(0, math.ceil(60 - elapsed))
        return {
            'pending_email': pending.email,
            'cooldown_seconds': cooldown,
        }

    if request.method == 'POST':
        action = request.POST.get('action', '').strip()

        if action == 'resend':
            now = timezone.now()
            elapsed = (now - pending.last_sent_at).total_seconds()
            if elapsed < 60:
                remaining = max(1, math.ceil(60 - elapsed))
                messages.error(request, f'Please wait {remaining} seconds before requesting another code.')
                return render(request, 'sinta/verify_email.html', build_context())

            code = f"{secrets.randbelow(1_000_000):06d}"
            pending.otp_hash = PendingRegistration.hash_otp(pending.email, code)
            pending.attempts = 0
            pending.expires_at = now + timedelta(minutes=10)
            pending.last_sent_at = now
            pending.save(update_fields=['otp_hash', 'attempts', 'expires_at', 'last_sent_at'])

            try:
                send_brevo_otp_email(pending.email, pending.first_name, code)
            except (urllib.error.HTTPError, urllib.error.URLError):
                messages.error(request, 'Unable to send verification email right now. Please try again.')
                return render(request, 'sinta/verify_email.html', build_context())

            messages.success(request, f'A new verification code has been sent to {pending.email}.')
            return redirect('verify_email')

        if action == 'verify':
            if pending.is_expired():
                pending.delete()
                request.session.pop('pending_reg_email', None)
                messages.error(request, 'Your verification code has expired. Please register again.')
                return redirect('register')

            if pending.attempts >= 5:
                pending.delete()
                request.session.pop('pending_reg_email', None)
                messages.error(request, 'Too many invalid verification attempts. Please register again.')
                return redirect('register')

            code = request.POST.get('code', '').strip()
            if not code or not pending.verify_otp(code):
                pending.attempts += 1
                if pending.attempts >= 5:
                    pending.delete()
                    request.session.pop('pending_reg_email', None)
                    messages.error(request, 'Too many invalid verification attempts. Please register again.')
                    return redirect('register')
                pending.save(update_fields=['attempts'])
                remaining_attempts = 5 - pending.attempts
                messages.error(request, f'Invalid verification code. {remaining_attempts} attempt(s) remaining.')
                return render(request, 'sinta/verify_email.html', build_context())

            try:
                with transaction.atomic():
                    user = User.objects.create(
                        username=pending.username,
                        email=pending.email,
                        first_name=pending.first_name,
                        last_name=pending.last_name,
                        university_id=pending.student_number or None,
                        section=pending.section,
                        password=pending.password_hash,
                        role=User.Role.STUDENT,
                    )
                    pending.delete()
            except IntegrityError:
                pending.delete()
                request.session.pop('pending_reg_email', None)
                messages.error(request, 'An account with these details already exists. Please register again.')
                return redirect('register')

            request.session.pop('pending_reg_email', None)
            login(request, user)
            messages.success(request, f'Welcome, {user.display_identity}! Your student account has been created.')
            return redirect('student_dashboard')

    return render(request, 'sinta/verify_email.html', build_context())


def logout_view(request):
    logout(request)
    return redirect('login')


def _mask_email(email):
    email = (email or '').strip()
    if '@' not in email:
        return (email[:2] + '***') if len(email) > 2 else '***'
    local, domain = email.split('@', 1)
    if len(local) <= 1:
        masked_local = '*'
    elif len(local) == 2:
        masked_local = f'{local[0]}*'
    else:
        masked_local = f'{local[0]}***'
    return f'{masked_local}@{domain}'


def _clear_pw_reset_session(request):
    for key in ('pw_reset_masked_email', 'pw_reset_user_id', 'pw_reset_verified_uid', 'pw_reset_last_sent_ts'):
        request.session.pop(key, None)


def forgot_password_view(request):
    now = timezone.now()
    PasswordResetOTP.objects.filter(expires_at__lt=now).delete()

    if request.method == 'POST':
        identifier = (request.POST.get('identifier') or '').strip()
        if not identifier:
            messages.error(request, 'Please enter your registered email address or PUP student number.')
            return render(request, 'sinta/forgot_password.html', {'identifier': identifier})

        _clear_pw_reset_session(request)

        user = User.objects.filter(
            Q(email__iexact=identifier) | Q(university_id__iexact=identifier),
            is_active=True,
        ).first()

        masked_target = _mask_email(user.email) if (user and user.email) else _mask_email(identifier)

        if user and user.email:
            existing = PasswordResetOTP.objects.filter(user=user).first()
            in_cooldown = existing is not None and (now - existing.last_sent_at).total_seconds() < 60
            if not in_cooldown:
                code = f"{secrets.randbelow(1_000_000):06d}"
                otp_hash = PasswordResetOTP.hash_otp(user.id, code)
                expires_at = now + timedelta(minutes=10)
                PasswordResetOTP.objects.update_or_create(
                    user=user,
                    defaults={
                        'otp_hash': otp_hash,
                        'attempts': 0,
                        'is_verified': False,
                        'expires_at': expires_at,
                        'last_sent_at': now,
                    },
                )
                try:
                    send_brevo_password_reset_email(user.email, user.first_name, code)
                except (urllib.error.HTTPError, urllib.error.URLError):
                    messages.error(request, 'Unable to send verification code right now. Please try again.')
                    return render(request, 'sinta/forgot_password.html', {'identifier': identifier})
            request.session['pw_reset_user_id'] = user.id

        request.session['pw_reset_masked_email'] = masked_target
        request.session['pw_reset_last_sent_ts'] = now.timestamp()
        return redirect('reset_password_verify')

    return render(request, 'sinta/forgot_password.html')


def reset_password_verify_view(request):
    masked_email = request.session.get('pw_reset_masked_email')
    if not masked_email:
        return redirect('forgot_password')

    user_id = request.session.get('pw_reset_user_id')
    otp_record = PasswordResetOTP.objects.select_related('user').filter(user_id=user_id).first() if user_id else None

    def build_context():
        now_ts = timezone.now().timestamp()
        if otp_record:
            elapsed = (timezone.now() - otp_record.last_sent_at).total_seconds()
        else:
            last_sent_ts = float(request.session.get('pw_reset_last_sent_ts') or 0)
            elapsed = max(0.0, now_ts - last_sent_ts) if last_sent_ts else 60.0
        cooldown = max(0, math.ceil(60 - elapsed))
        return {
            'pw_reset_masked_email': masked_email,
            'cooldown_seconds': cooldown,
        }

    if request.method == 'POST':
        action = (request.POST.get('action') or 'verify').strip()

        if action == 'resend':
            ctx = build_context()
            if ctx['cooldown_seconds'] > 0:
                messages.error(request, f"Please wait {ctx['cooldown_seconds']} seconds before requesting another code.")
                return render(request, 'sinta/reset_password_verify.html', ctx)

            now = timezone.now()
            user = User.objects.filter(id=user_id, is_active=True).first() if user_id else None
            if user and user.email:
                code = f"{secrets.randbelow(1_000_000):06d}"
                otp_hash = PasswordResetOTP.hash_otp(user.id, code)
                expires_at = now + timedelta(minutes=10)
                PasswordResetOTP.objects.update_or_create(
                    user=user,
                    defaults={
                        'otp_hash': otp_hash,
                        'attempts': 0,
                        'is_verified': False,
                        'expires_at': expires_at,
                        'last_sent_at': now,
                    },
                )
                try:
                    send_brevo_password_reset_email(user.email, user.first_name, code)
                except (urllib.error.HTTPError, urllib.error.URLError):
                    messages.error(request, 'Unable to send verification code right now. Please try again.')
                    return render(request, 'sinta/reset_password_verify.html', ctx)

            request.session['pw_reset_last_sent_ts'] = now.timestamp()
            messages.success(request, f'A new verification code has been sent to {masked_email}.')
            return redirect('reset_password_verify')

        if action == 'verify':
            if not otp_record:
                messages.error(request, 'Invalid or expired verification code. Please check your code or start over.')
                return render(request, 'sinta/reset_password_verify.html', build_context())

            if otp_record.is_expired():
                otp_record.delete()
                _clear_pw_reset_session(request)
                messages.error(request, 'Your verification code has expired. Please request a new one.')
                return redirect('forgot_password')

            if otp_record.attempts >= 5:
                otp_record.delete()
                _clear_pw_reset_session(request)
                messages.error(request, 'Too many invalid verification attempts. Please request a new code.')
                return redirect('forgot_password')

            code = (request.POST.get('code') or '').strip()
            if not code or not otp_record.verify_otp(code):
                otp_record.attempts += 1
                if otp_record.attempts >= 5:
                    otp_record.delete()
                    _clear_pw_reset_session(request)
                    messages.error(request, 'Too many invalid verification attempts. Please request a new code.')
                    return redirect('forgot_password')
                otp_record.save(update_fields=['attempts'])
                remaining_attempts = 5 - otp_record.attempts
                messages.error(request, f'Invalid verification code. {remaining_attempts} attempt(s) remaining.')
                return render(request, 'sinta/reset_password_verify.html', build_context())

            otp_record.is_verified = True
            otp_record.save(update_fields=['is_verified'])
            request.session['pw_reset_verified_uid'] = otp_record.user_id
            return redirect('reset_password_confirm')

    return render(request, 'sinta/reset_password_verify.html', build_context())


def reset_password_confirm_view(request):
    verified_uid = request.session.get('pw_reset_verified_uid')
    if not verified_uid:
        _clear_pw_reset_session(request)
        return redirect('forgot_password')

    otp_record = (
        PasswordResetOTP.objects.select_related('user')
        .filter(user_id=verified_uid, is_verified=True)
        .first()
    )
    if not otp_record or otp_record.is_expired() or not otp_record.user.is_active:
        if otp_record:
            otp_record.delete()
        _clear_pw_reset_session(request)
        messages.error(request, 'Your password reset session has expired. Please start again.')
        return redirect('forgot_password')

    if request.method == 'POST':
        new_password = request.POST.get('new_password', '')
        confirm_password = request.POST.get('confirm_password', '')

        if not new_password or not confirm_password:
            messages.error(request, 'Please enter and confirm your new password.')
            return render(request, 'sinta/reset_password_confirm.html')

        if new_password != confirm_password:
            messages.error(request, 'Passwords do not match.')
            return render(request, 'sinta/reset_password_confirm.html')

        try:
            validate_password(new_password, user=otp_record.user)
        except ValidationError as exc:
            for err in exc.messages:
                messages.error(request, err)
            return render(request, 'sinta/reset_password_confirm.html')

        with transaction.atomic():
            user = User.objects.select_for_update().get(id=otp_record.user_id)
            user.set_password(new_password)
            user.save(update_fields=['password'])
            otp_record.delete()

        _clear_pw_reset_session(request)
        messages.success(request, 'Password updated. Please sign in with your new password.')
        return redirect('login')

    return render(request, 'sinta/reset_password_confirm.html')


# --- STUDENT PORTAL ---

@login_required
def student_dashboard(request):
    if request.user.role != User.Role.STUDENT:
        return HttpResponseForbidden("Access denied: Students only.")

    all_appointments = (
        Appointment.objects.filter(student=request.user)
        .select_related('professor', 'professor__department', 'slot')
        .order_by('date', 'start_time')
    )

    active_appointments = []
    history_appointments = []

    for appt in all_appointments:
        appt.meeting_location = appt.display_location or 'Venue to be announced'
        appt.is_online = _is_online_modality(appt)
        appt.modality = 'Online' if appt.is_online else 'In-Person'
        appt.meeting_link_url = _resolve_meeting_link(appt) if appt.status == Appointment.Status.APPROVED else ''
        if appt.status in [Appointment.Status.DECLINED, Appointment.Status.CANCELLED]:
            history_appointments.append(appt)
        elif appt.live_session_state == 'Finished':
            history_appointments.append(appt)
        else:
            active_appointments.append(appt)

    # Sort history with most recent first
    history_appointments.reverse()

    active_count = len(active_appointments)
    upcoming_count = sum(
        1 for a in active_appointments
        if a.status == Appointment.Status.APPROVED or a.live_session_state == 'Ongoing'
    )
    pending_count = sum(
        1 for a in active_appointments
        if a.status in [Appointment.Status.PENDING, Appointment.Status.SUGGESTED]
    )
    completed_count = sum(
        1 for a in history_appointments
        if a.live_session_state == 'Finished' or a.status == Appointment.Status.APPROVED
    )

    next_confirmed = next(
        (a for a in active_appointments if a.status == Appointment.Status.APPROVED or a.live_session_state == 'Ongoing'),
        None
    )
    next_appointment = next_confirmed or (active_appointments[0] if active_appointments else None)

    active_dates_set = {a.date.strftime('%Y-%m-%d') for a in active_appointments}
    active_dates_json = json.dumps(sorted(list(active_dates_set)))

    ready_docs_count = DocumentRequest.objects.filter(
        student=request.user,
        status=DocumentRequest.Status.SIGNED,
    ).count()

    return render(request, 'sinta/student_dashboard.html', {
        'active_appointments': active_appointments,
        'upcoming_appointments': active_appointments,
        'history_appointments': history_appointments,
        'active_count': active_count,
        'upcoming_count': upcoming_count,
        'pending_count': pending_count,
        'completed_count': completed_count,
        'ready_docs_count': ready_docs_count,
        'next_confirmed': next_confirmed,
        'next_appointment': next_appointment,
        'active_dates_json': active_dates_json,
    })


DOCUMENT_TYPE_CHOICES = [
    'Thesis / Capstone Endorsement',
    'OJT / Internship Endorsement Letter',
    'Departmental Clearance',
    'Completion / Grade Verification Form',
    'Good Moral / Recommendation Letter',
    'Other',
]


@login_required
def document_requests(request):
    if request.user.role != User.Role.STUDENT:
        return HttpResponseForbidden("Access denied: Students only.")

    if request.method == 'POST':
        doc_type = (request.POST.get('document_type') or '').strip()
        custom_title = (request.POST.get('custom_title') or '').strip()
        signatory_id = (request.POST.get('signatory_id') or '').strip()
        submitted_token = (request.POST.get('submission_token') or '').strip()

        if doc_type not in DOCUMENT_TYPE_CHOICES or not signatory_id:
            messages.error(request, 'Select both a document type and a faculty signatory.')
            return redirect('document_requests')

        if doc_type == 'Other' and not custom_title:
            messages.error(request, 'Enter a custom document title when selecting Other.')
            return redirect('document_requests')

        signatory = User.objects.filter(id=signatory_id, role=User.Role.PROFESSOR).first()
        if not signatory:
            messages.error(request, 'Selected faculty signatory was not found.')
            return redirect('document_requests')

        normalized_custom_title = custom_title if doc_type == 'Other' else ''
        with transaction.atomic():
            User.objects.select_for_update().get(pk=request.user.pk)

            session_tokens = list(request.session.get('doc_req_tokens') or [])
            if not submitted_token or submitted_token not in session_tokens:
                return redirect('document_requests')

            session_tokens = [tok for tok in session_tokens if tok != submitted_token]
            request.session['doc_req_tokens'] = session_tokens
            request.session.modified = True

            recent_cutoff = timezone.now() - timedelta(seconds=15)
            duplicate_exists = DocumentRequest.objects.filter(
                student=request.user,
                signatory=signatory,
                document_type=doc_type,
                custom_title=normalized_custom_title,
                status=DocumentRequest.Status.UNDER_REVIEW,
                created_at__gte=recent_cutoff,
            ).exists()
            if duplicate_exists:
                return redirect('document_requests')

            doc_req = DocumentRequest.objects.create(
                student=request.user,
                signatory=signatory,
                document_type=doc_type,
                custom_title=normalized_custom_title,
            )

        messages.success(
            request,
            f"Document request {doc_req.tracking_code} submitted to Prof. {signatory.display_identity}."
        )
        return redirect('document_requests')

    submission_token = uuid.uuid4().hex
    doc_req_tokens = list(request.session.get('doc_req_tokens') or [])
    doc_req_tokens.append(submission_token)
    request.session['doc_req_tokens'] = doc_req_tokens[-10:]
    request.session.modified = True

    doc_requests = list(
        DocumentRequest.objects.filter(student=request.user)
        .select_related('signatory', 'signatory__department')
    )
    active_requests = [
        d for d in doc_requests
        if d.status == DocumentRequest.Status.UNDER_REVIEW
    ]
    archived_requests = [
        d for d in doc_requests
        if d.status in (DocumentRequest.Status.SIGNED, DocumentRequest.Status.CANCELLED)
    ]
    professors = (
        User.objects.filter(role=User.Role.PROFESSOR)
        .select_related('department')
        .order_by('last_name', 'first_name', 'username')
    )

    student_appts = list(
        Appointment.objects.filter(student=request.user)
        .select_related('professor', 'professor__department', 'slot')
        .order_by('date', 'start_time')
    )
    active_appts = [
        a for a in student_appts
        if a.status not in [Appointment.Status.DECLINED, Appointment.Status.CANCELLED]
        and a.live_session_state != 'Finished'
    ]
    pending_count = sum(
        1 for a in active_appts
        if a.status in [Appointment.Status.PENDING, Appointment.Status.SUGGESTED]
    )
    next_confirmed = next(
        (a for a in active_appts if a.status == Appointment.Status.APPROVED or a.live_session_state == 'Ongoing'),
        None
    )

    return render(request, 'sinta/document_requests.html', {
        'doc_requests': doc_requests,
        'requests_count': len(doc_requests),
        'active_requests': active_requests,
        'archived_requests': archived_requests,
        'active_count': len(active_requests),
        'archive_count': len(archived_requests),
        'professors': professors,
        'document_types': DOCUMENT_TYPE_CHOICES,
        'pending_count': pending_count,
        'next_confirmed': next_confirmed,
        'submission_token': submission_token,
    })


@login_required
def document_request_download(request, doc_id):
    doc_req = get_object_or_404(
        DocumentRequest.objects.select_related('student', 'signatory', 'signatory__department'),
        id=doc_id,
    )
    is_admin = request.user.role == User.Role.ADMIN or request.user.is_superuser
    if request.user.id not in (doc_req.student_id, doc_req.signatory_id) and not is_admin:
        return HttpResponseForbidden("Access denied.")

    if request.user.role == User.Role.PROFESSOR:
        back_url = reverse('professor_documents')
    elif is_admin:
        back_url = reverse('admin:index')
    else:
        back_url = reverse('document_requests')

    if doc_req.status != DocumentRequest.Status.SIGNED:
        messages.error(request, 'This document request is not yet signed.')
        return redirect(back_url)
    if doc_req.signed_file:
        filename = doc_req.signed_file.name.rsplit('/', 1)[-1]
        return FileResponse(doc_req.signed_file.open('rb'), as_attachment=True, filename=filename)
    return render(request, 'sinta/document_request_slip.html', {
        'doc_req': doc_req,
        'back_url': back_url,
    })


@login_required
def cancel_document_request(request, doc_id):
    if request.user.role != User.Role.STUDENT or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")
    doc_req = get_object_or_404(DocumentRequest, id=doc_id, student=request.user)
    if doc_req.status != DocumentRequest.Status.UNDER_REVIEW:
        messages.error(request, 'Only requests under review can be cancelled.')
        return redirect('document_requests')
    doc_req.status = DocumentRequest.Status.CANCELLED
    doc_req.save(update_fields=['status', 'updated_at'])
    messages.success(request, f"Document request {doc_req.tracking_code} cancelled.")
    return redirect('document_requests')


def _extract_topic_and_roster(appt, default_student):
    """Extract clean consultation topic and attendance roster chips from Appointment.purpose."""
    raw = (appt.purpose or '').strip()
    topic = raw
    roster_items = []

    if '\n\nGroup Roster:' in raw:
        parts = raw.split('\n\n')
        topic = parts[0].strip()
        for part in parts[1:]:
            if part.startswith('Group Roster:'):
                roster_raw = part[len('Group Roster:'):].strip()
                roster_items = [item.strip() for item in roster_raw.split(',') if item.strip()]
    elif '\n\nPreparation Notes:' in raw or '\n\nAttachment:' in raw:
        topic = raw.split('\n\n')[0].strip()

    if not roster_items:
        last_name = default_student.last_name or default_student.get_full_name() or default_student.username
        uid = default_student.university_id or default_student.section or ''
        roster_items = [f"{last_name} ({uid})" if uid else last_name]

    return topic or 'Academic Consultation', roster_items


@login_required
def my_appointments(request):
    if request.user.role != User.Role.STUDENT:
        return HttpResponseForbidden("Access denied: Students only.")

    if request.method == 'POST':
        action = (request.POST.get('action') or '').strip()
        if action == 'reschedule':
            appt_id = request.POST.get('appointment_id')
            date_str = (request.POST.get('date') or '').strip()
            start_str = (request.POST.get('start_time') or '').strip()
            end_str = (request.POST.get('end_time') or '').strip()

            req_start = parse_time_str(start_str)
            req_end = parse_time_str(end_str)
            try:
                req_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                req_date = None

            if not appt_id or not req_date or not req_start or not req_end:
                messages.error(request, 'Please provide a valid date, start time, and end time.')
                return redirect('my_appointments')

            if req_start >= req_end:
                messages.error(request, 'Requested start time must be before end time.')
                return redirect('my_appointments')

            today = to_pht(timezone.now()).date()
            now = timezone.localtime()
            if req_date < today or (req_date == today and req_start <= now.time()):
                messages.error(request, 'Please choose a future date and time window.')
                return redirect('my_appointments')

            with transaction.atomic():
                appointment = get_object_or_404(
                    Appointment.objects.select_for_update(of=('self',)),
                    id=appt_id,
                    student=request.user,
                )
                if appointment.status not in [Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED]:
                    messages.error(request, 'Only active appointments can be rescheduled.')
                    return redirect('my_appointments')

                User.objects.select_for_update().get(id=appointment.professor_id, role=User.Role.PROFESSOR)
                has_overlap = Appointment.objects.filter(
                    professor=appointment.professor,
                    date=req_date,
                    status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
                    start_time__lt=req_end,
                    end_time__gt=req_start,
                ).exclude(id=appointment.id).exists()

                if has_overlap:
                    messages.error(request, 'Selected reschedule window conflicts with another booking.')
                    return redirect('my_appointments')

                matching_slot = AvailabilitySlot.objects.filter(
                    professor=appointment.professor,
                    date=req_date,
                    start_time__lte=req_start,
                    end_time__gte=req_end,
                ).first()

                raw_modality = (request.POST.get('modality') or '').strip().upper()
                next_modality = (
                    raw_modality
                    if raw_modality in (Appointment.Modality.IN_PERSON, Appointment.Modality.ONLINE)
                    else appointment.modality
                )

                appointment.date = req_date
                appointment.start_time = req_start
                appointment.end_time = req_end
                appointment.slot = matching_slot
                appointment.modality = next_modality
                appointment.status = Appointment.Status.PENDING
                if next_modality == Appointment.Modality.ONLINE:
                    if matching_slot and matching_slot.meeting_link:
                        appointment.meeting_link = matching_slot.meeting_link
                    if not appointment.location or not _is_online_location(appointment.location):
                        appointment.location = (
                            matching_slot.location
                            if matching_slot and matching_slot.location and _is_online_location(matching_slot.location)
                            else 'Online Meeting'
                        )
                else:
                    appointment.meeting_link = ''
                    if matching_slot and matching_slot.location and not _is_online_location(matching_slot.location):
                        appointment.location = matching_slot.location
                    elif _is_online_location(appointment.location):
                        appointment.location = ''
                appointment.save()

                messages.success(
                    request,
                    f"Reschedule request submitted for Prof. {appointment.professor.display_identity} ({req_date.strftime('%b %d, %Y')})."
                )
            return redirect('my_appointments')

    all_appointments = list(
        Appointment.objects.filter(student=request.user)
        .select_related('professor', 'professor__department', 'slot')
        .order_by('date', 'start_time')
    )

    active_appointments = []
    pending_appointments = []
    confirmed_appointments = []
    archived_appointments = []
    cancelled_appointments = []

    for appt in all_appointments:
        topic, roster_items = _extract_topic_and_roster(appt, request.user)
        loc = appt.display_location or 'Venue to be announced'
        is_online = _is_online_modality(appt)

        appt.ref_code = f"APT-{appt.id:05d}"
        appt.topic = topic
        appt.professor_name = f"Prof. {appt.professor.display_identity}"
        appt.professor_department = appt.professor.department.name if appt.professor.department else ''
        appt.meeting_location = loc
        appt.is_online = is_online
        appt.modality = 'Online' if is_online else 'In-Person'
        appt.meeting_link_url = _resolve_meeting_link(appt) if appt.status == Appointment.Status.APPROVED else ''
        appt.roster_items = roster_items
        appt.roster_count = len(roster_items)

        if appt.status in [Appointment.Status.CANCELLED, Appointment.Status.DECLINED]:
            appt.filter_status = 'cancelled'
            cancelled_appointments.append(appt)
        elif appt.live_session_state == 'Finished':
            appt.filter_status = 'completed'
            archived_appointments.append(appt)
        elif appt.status == Appointment.Status.APPROVED:
            appt.filter_status = 'confirmed'
            active_appointments.append(appt)
            confirmed_appointments.append(appt)
        else:
            appt.filter_status = 'pending'
            active_appointments.append(appt)
            pending_appointments.append(appt)

    archived_appointments.reverse()
    cancelled_appointments.reverse()

    active_count = len(active_appointments)
    pending_appointments_count = len(pending_appointments)
    confirmed_appointments_count = len(confirmed_appointments)
    archived_count = len(archived_appointments)
    cancelled_count = len(cancelled_appointments)
    total_count = active_count + archived_count + cancelled_count
    pending_count = pending_appointments_count

    return render(request, 'sinta/my_appointments.html', {
        'active_appointments': active_appointments,
        'pending_appointments': pending_appointments,
        'confirmed_appointments': confirmed_appointments,
        'pending_appointments_count': pending_appointments_count,
        'confirmed_appointments_count': confirmed_appointments_count,
        'archived_appointments': archived_appointments,
        'cancelled_appointments': cancelled_appointments,
        'active_count': active_count,
        'archived_count': archived_count,
        'cancelled_count': cancelled_count,
        'total_count': total_count,
        'pending_count': pending_count,
        'today': timezone.localdate(),
    })


ALLOWED_CHAT_EXTENSIONS = {'.pdf', '.doc', '.docx', '.png', '.jpg', '.jpeg'}
MAX_CHAT_ATTACHMENT_BYTES = 15 * 1024 * 1024

try:
    PHT_TZ = ZoneInfo('Asia/Manila')
except ZoneInfoNotFoundError:
    PHT_TZ = dt_timezone(timedelta(hours=8), name='PHT')


def to_pht(dt):
    """Convert an aware (or defensively naive UTC) datetime to Philippine Time (Asia/Manila)."""
    if dt is None:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, dt_timezone.utc)
    return timezone.localtime(dt, PHT_TZ)


def format_chat_timestamp(dt):
    """Format a chat message timestamp consistently in PHT (e.g., 'Dec 19, 2026, 2:05 PM')."""
    local_ts = to_pht(dt)
    return local_ts.strftime('%b %d, %Y, %I:%M %p').replace(' 0', ' ')


def format_chat_thread_time(dt, today_pht=None):
    """Format a thread sidebar preview timestamp in PHT ('2:05 PM' if today PHT, else 'Dec 19')."""
    local_dt = to_pht(dt)
    if today_pht is None:
        today_pht = to_pht(timezone.now()).date()
    if local_dt.date() == today_pht:
        return local_dt.strftime('%I:%M %p').lstrip('0')
    return local_dt.strftime('%b %d')


def _serialize_chat_message(msg, current_user):
    """Serialize a ConsultationMessage into a JSON-safe dictionary for chat rendering and polling."""
    local_ts = to_pht(msg.created_at)
    is_mine = (msg.sender_id == current_user.id)
    return {
        'id': msg.id,
        'body': msg.body,
        'is_mine': is_mine,
        'is_outgoing': is_mine,
        'sender_name': msg.sender.display_identity,
        'timestamp': format_chat_timestamp(local_ts),
        'timestamp_iso': local_ts.isoformat(),
        'thread_time': format_chat_thread_time(local_ts),
        'attachment_name': msg.attachment_name or '',
        'attachment_url': reverse('consultation_chat_attachment', args=[msg.id]) if msg.attachment else '',
    }


def _parse_ref_id(raw_ref):
    val = str(raw_ref or '').strip().upper()
    if val.startswith('APT-'):
        val = val[4:]
    if val.isdigit():
        return int(val)
    return None


def get_authorized_appointment(user, ref_id):
    """Fetch appointment by ref_id and authorize professor, student, or roster participant."""
    appt_id = _parse_ref_id(ref_id)
    if not appt_id:
        return None, HttpResponseForbidden("Invalid appointment reference.")
    appt = get_object_or_404(Appointment.objects.select_related('student', 'professor'), id=appt_id)
    if user.id in (appt.professor_id, appt.student_id):
        return appt, None
    # Check attendance roster in purpose if present
    purpose_text = appt.purpose or ''
    uid = (getattr(user, 'university_id', '') or '').strip()
    full_name = (user.get_full_name() or '').strip()
    if 'Group Roster:' in purpose_text:
        if (uid and uid in purpose_text) or (full_name and full_name in purpose_text):
            return appt, None
    return None, HttpResponseForbidden("You do not have permission to access this conversation.")


def _validate_chat_payload(body, uploaded):
    if not body and not uploaded:
        return 'Message text or file attachment is required.'
    if uploaded:
        ext = os.path.splitext(uploaded.name or '')[1].lower()
        if ext not in ALLOWED_CHAT_EXTENSIONS:
            return 'Unsupported file type. Allowed: PDF, DOC, DOCX, PNG, JPG.'
        if uploaded.size > MAX_CHAT_ATTACHMENT_BYTES:
            return 'Attachment exceeds the 15 MB limit.'
    return None


def _create_dedup_chat_message(appointment, sender, body, uploaded=None, client_message_id=None):
    """Create a ConsultationMessage with atomic parent-row locking and idempotency/burst deduplication."""
    clean_body = (body or '').strip()
    clean_cid = (client_message_id or '').strip()[:64] or None
    att_name = uploaded.name if uploaded else ''
    cutoff = timezone.now() - timedelta(seconds=2)

    with transaction.atomic():
        Appointment.objects.select_for_update().get(pk=appointment.pk)

        if clean_cid:
            existing = (
                ConsultationMessage.objects.select_related('sender')
                .filter(
                    appointment_id=appointment.id,
                    sender_id=sender.id,
                    client_message_id=clean_cid,
                )
                .first()
            )
            if existing is not None:
                return existing, True

        burst_qs = ConsultationMessage.objects.select_related('sender').filter(
            appointment_id=appointment.id,
            sender_id=sender.id,
            body=clean_body,
            created_at__gte=cutoff,
        )
        if not clean_body:
            burst_qs = burst_qs.filter(attachment_name=att_name)
        recent = burst_qs.order_by('-id').first()
        if recent is not None:
            return recent, True

        try:
            with transaction.atomic():
                msg = ConsultationMessage.objects.create(
                    appointment=appointment,
                    sender=sender,
                    body=clean_body,
                    attachment=uploaded,
                    attachment_name=att_name,
                    client_message_id=clean_cid,
                )
            return msg, False
        except IntegrityError:
            if clean_cid:
                existing = (
                    ConsultationMessage.objects.select_related('sender')
                    .filter(
                        appointment_id=appointment.id,
                        sender_id=sender.id,
                        client_message_id=clean_cid,
                    )
                    .first()
                )
                if existing is not None:
                    return existing, True
            raise


def _user_initials(user_obj):
    first = (getattr(user_obj, 'first_name', '') or '').strip()
    last = (getattr(user_obj, 'last_name', '') or '').strip()
    if first and last:
        return f"{first[0]}{last[0]}".upper()
    name = (user_obj.get_full_name() or getattr(user_obj, 'username', '') or 'U').strip()
    parts = [p for p in name.split() if p]
    if len(parts) >= 2:
        return f"{parts[0][0]}{parts[-1][0]}".upper()
    return name[:2].upper()


def _enrich_chat_threads(threads, viewer, is_student):
    """Attach Messenger-style participant identity, initials, status dot, and latest preview."""
    appt_ids = [t.id for t in threads]
    latest_map = {}
    if appt_ids:
        for m in (
            ConsultationMessage.objects.filter(appointment_id__in=appt_ids)
            .only('id', 'appointment_id', 'sender_id', 'body', 'attachment_name', 'created_at')
            .order_by('appointment_id', '-created_at', '-id')
        ):
            if m.appointment_id not in latest_map:
                latest_map[m.appointment_id] = m

    today = to_pht(timezone.now()).date()
    for t in threads:
        other = t.professor if is_student else t.student
        full_name = (other.get_full_name() or other.username or '').strip()
        t.participant_name = f"Prof. {full_name}" if is_student else full_name
        t.initials = _user_initials(other)

        if t.status in [Appointment.Status.CANCELLED, Appointment.Status.DECLINED] or t.live_session_state == 'Finished' or t.status == Appointment.Status.COMPLETED:
            t.status_dot = 'muted'
        elif t.status == Appointment.Status.APPROVED:
            t.status_dot = 'confirmed'
        else:
            t.status_dot = 'pending'

        latest = latest_map.get(t.id)
        if latest:
            prefix = "You: " if latest.sender_id == viewer.id else ""
            raw_text = (latest.body or '').strip() or (latest.attachment_name or 'Attachment')
            t.last_msg_preview = f"{prefix}{raw_text}"
            t.last_msg_time = format_chat_thread_time(latest.created_at, today_pht=today)
        else:
            if is_student:
                t.last_msg_preview = f"{t.topic} / {t.chat_status}"
            else:
                time_str = t.start_time.strftime('%I:%M %p').lstrip('0')
                date_str = t.date.strftime('%b %d')
                sec = getattr(t, 'student_section', '')
                t.last_msg_preview = f"{sec} / {date_str}, {time_str}" if sec else f"{date_str}, {time_str}"
            t.last_msg_time = t.date.strftime('%b %d')


def _build_threads_payload(threads, viewer, max_per_thread=50):
    """Preload messages for all visible threads in one bulk query, keyed by APT ref code."""
    payload = {
        t.ref_code: {'last_message_id': 0, 'messages': []}
        for t in threads
    }
    if not threads:
        return payload

    grouped = {}
    for msg in (
        ConsultationMessage.objects.filter(appointment__in=threads)
        .select_related('sender')
        .order_by('id')
    ):
        ref_code = f"APT-{msg.appointment_id:05d}"
        grouped.setdefault(ref_code, []).append(_serialize_chat_message(msg, viewer))

    for ref_code, msgs in grouped.items():
        if max_per_thread and len(msgs) > max_per_thread:
            msgs = msgs[-max_per_thread:]
        payload[ref_code] = {
            'last_message_id': msgs[-1]['id'] if msgs else 0,
            'messages': msgs,
        }
    return payload


def _build_thread_json_payload(appt, viewer, is_student):
    """Build compact JSON payload for instant in-place chat thread switching."""
    topic, roster_items = _extract_topic_and_roster(appt, viewer if is_student else appt.student)
    loc = appt.display_location or 'Venue to be announced'
    is_online = _is_online_modality(appt)
    modality = 'Online' if is_online else 'In-Person'
    meeting_link = _resolve_meeting_link(appt) if (not is_student or appt.status == Appointment.Status.APPROVED) else ''

    if appt.status in [Appointment.Status.CANCELLED, Appointment.Status.DECLINED]:
        chat_status = appt.get_status_display()
        status_dot = 'muted'
    elif appt.status == Appointment.Status.COMPLETED or appt.live_session_state == 'Finished':
        chat_status = 'Completed'
        status_dot = 'muted'
    elif appt.status == Appointment.Status.APPROVED:
        chat_status = 'Ongoing' if appt.live_session_state == 'Ongoing' else 'Confirmed'
        status_dot = 'confirmed'
    elif appt.status == Appointment.Status.SUGGESTED:
        chat_status = 'Suggested'
        status_dot = 'pending'
    else:
        chat_status = 'Pending'
        status_dot = 'pending'

    other = appt.professor if is_student else appt.student
    full_name = (other.get_full_name() or other.username or '').strip()
    participant_name = f"Prof. {full_name}" if is_student else full_name
    counterpart_meta = ''
    if not is_student:
        sec = getattr(appt.student, 'section', '') or ''
        counterpart_meta = f"{participant_name} ({sec})" if sec else participant_name
    else:
        counterpart_meta = f"Prof. {appt.professor.display_identity}"

    appt.chat_messages.exclude(sender=viewer).filter(is_read=False).update(is_read=True)
    raw_msgs = appt.chat_messages.select_related('sender').order_by('id')
    serialized = [_serialize_chat_message(m, viewer) for m in raw_msgs]
    last_message_id = serialized[-1]['id'] if serialized else 0

    ref_code = f"APT-{appt.id:05d}"
    date_short = appt.date.strftime('%a, %b %d')
    date_long = appt.date.strftime('%a, %b %d, %Y')
    time_range = f"{appt.start_time.strftime('%I:%M %p')} \u2013 {appt.end_time.strftime('%I:%M %p')}"
    form_action = (
        reverse('consultation_chat_thread', args=[appt.id])
        if is_student
        else reverse('professor_messages_thread', args=[appt.id])
    )

    return JsonResponse({
        'thread': {
            'id': appt.id,
            'ref_code': ref_code,
            'topic': topic,
            'status': appt.status,
            'chat_status': chat_status,
            'status_dot': status_dot,
            'modality': modality,
            'is_online': is_online,
            'meeting_link': meeting_link,
            'meeting_location': loc,
            'participant_name': participant_name,
            'initials': _user_initials(other),
            'counterpart_meta': counterpart_meta,
            'date_short': date_short,
            'date_long': date_long,
            'time_range': time_range,
            'roster_display': ', '.join(roster_items),
            'detail_url': reverse('appointment_detail', args=[appt.id]),
            'poll_url': reverse('chat_poll_messages', args=[ref_code]),
            'send_url': reverse('chat_send_message', args=[ref_code]),
            'form_action': form_action,
            'last_message_id': last_message_id,
        },
        'messages': serialized,
    })


@login_required
def consultation_chat(request, appointment_id=None):
    if request.user.role != User.Role.STUDENT:
        return HttpResponseForbidden("Access denied: Students only.")

    if request.method == 'GET' and (
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or request.GET.get('format') == 'json'
    ):
        target_id = _parse_ref_id(appointment_id or request.GET.get('thread'))
        if not target_id:
            return JsonResponse({'error': 'Thread not specified.'}, status=400)
        appt = (
            Appointment.objects.select_related('professor', 'professor__department', 'student', 'slot')
            .filter(id=target_id, student=request.user)
            .first()
        )
        if not appt:
            return JsonResponse({'error': 'Thread not found.'}, status=404)
        return _build_thread_json_payload(appt, request.user, is_student=True)

    threads = list(
        Appointment.objects.filter(student=request.user)
        .select_related('professor', 'professor__department', 'slot')
        .order_by('-date', '-start_time', '-id')
    )

    pending_count = 0
    for t in threads:
        topic, roster_items = _extract_topic_and_roster(t, request.user)
        loc = t.display_location or 'Venue to be announced'
        is_online = _is_online_modality(t)

        t.ref_code = f"APT-{t.id:05d}"
        t.topic = topic
        t.professor_name = f"Prof. {t.professor.display_identity}"
        t.meeting_location = loc
        t.is_online = is_online
        t.modality = 'Online' if is_online else 'In-Person'
        t.meeting_link_url = _resolve_meeting_link(t) if t.status == Appointment.Status.APPROVED else ''
        t.roster_items = roster_items

        if t.status in [Appointment.Status.PENDING, Appointment.Status.SUGGESTED] and t.live_session_state != 'Finished':
            pending_count += 1

        if t.status in [Appointment.Status.CANCELLED, Appointment.Status.DECLINED]:
            t.chat_status = t.get_status_display()
            t.chat_status_kind = 'muted'
        elif t.live_session_state == 'Finished':
            t.chat_status = 'Completed'
            t.chat_status_kind = 'confirmed'
        elif t.status == Appointment.Status.APPROVED:
            t.chat_status = 'Ongoing' if t.live_session_state == 'Ongoing' else 'Confirmed'
            t.chat_status_kind = 'confirmed'
        elif t.status == Appointment.Status.SUGGESTED:
            t.chat_status = 'Suggested'
            t.chat_status_kind = 'pending'
        else:
            t.chat_status = 'Pending'
            t.chat_status_kind = 'pending'

    unread_map = dict(
        ConsultationMessage.objects.filter(
            appointment_id__in=[t.id for t in threads],
            is_read=False,
        )
        .exclude(sender=request.user)
        .values_list('appointment_id')
        .annotate(c=Count('id'))
    )
    for t in threads:
        t.unread_count = unread_map.get(t.id, 0)

    _enrich_chat_threads(threads, request.user, is_student=True)

    requested_id = appointment_id or request.GET.get('thread')
    active_thread = None
    target_id = _parse_ref_id(requested_id)
    if target_id:
        active_thread = next((t for t in threads if t.id == target_id), None)
    if active_thread is None and threads:
        active_thread = threads[0]

    if request.method == 'POST' and active_thread is not None:
        body = (request.POST.get('body') or '').strip()
        uploaded = request.FILES.get('attachment')
        client_message_id = request.POST.get('client_message_id')
        err = _validate_chat_payload(body, uploaded)
        if err:
            messages.error(request, err)
            return redirect('consultation_chat_thread', appointment_id=active_thread.id)

        _create_dedup_chat_message(
            active_thread,
            request.user,
            body,
            uploaded=uploaded,
            client_message_id=client_message_id,
        )
        return redirect('consultation_chat_thread', appointment_id=active_thread.id)

    threads_payload = _build_threads_payload(threads, request.user)
    chat_messages = []
    last_message_id = 0
    if active_thread is not None:
        active_thread.chat_messages.exclude(sender=request.user).filter(is_read=False).update(is_read=True)
        active_thread.unread_count = 0
        active_entry = threads_payload.get(active_thread.ref_code, {})
        chat_messages = active_entry.get('messages', [])
        last_message_id = active_entry.get('last_message_id', 0)

    total_count = len(threads)
    return render(request, 'sinta/consultation_chat.html', {
        'threads': threads,
        'active_thread': active_thread,
        'chat_messages': chat_messages,
        'last_message_id': last_message_id,
        'threads_payload': threads_payload,
        'filtered_count': total_count,
        'total_count': total_count,
        'pending_count': pending_count,
        'has_explicit_thread': bool(requested_id),
        'form_client_message_id': str(uuid.uuid4()),
    })


@login_required
def chat_poll_messages(request, ref_id):
    appt, denied = get_authorized_appointment(request.user, ref_id)
    if denied:
        return denied
    after_raw = request.GET.get('after_id') or request.GET.get('after') or '0'
    try:
        after_id = int(after_raw)
    except (TypeError, ValueError):
        after_id = 0

    msgs = list(
        ConsultationMessage.objects.filter(appointment=appt, id__gt=after_id)
        .select_related('sender')
        .order_by('id')
    )
    appt.chat_messages.exclude(sender=request.user).filter(is_read=False).update(is_read=True)
    return JsonResponse({
        'messages': [_serialize_chat_message(m, request.user) for m in msgs]
    })


@login_required
def chat_send_message(request, ref_id):
    if request.method != 'POST':
        return HttpResponseForbidden("POST required.")
    appt, denied = get_authorized_appointment(request.user, ref_id)
    if denied:
        return denied

    body = (request.POST.get('body') or '').strip()
    uploaded = request.FILES.get('attachment')
    client_message_id = request.POST.get('client_message_id')
    err = _validate_chat_payload(body, uploaded)
    if err:
        return JsonResponse({'error': err}, status=400)

    msg, is_dup = _create_dedup_chat_message(
        appt,
        request.user,
        body,
        uploaded=uploaded,
        client_message_id=client_message_id,
    )
    return JsonResponse(
        {'message': _serialize_chat_message(msg, request.user), 'duplicate': is_dup},
        status=200 if is_dup else 201,
    )


@login_required
def consultation_chat_messages(request, appointment_id):
    appointment = get_object_or_404(
        Appointment.objects.filter(Q(student=request.user) | Q(professor=request.user)),
        id=appointment_id,
    )

    if request.method == 'POST':
        body = (request.POST.get('body') or '').strip()
        uploaded = request.FILES.get('attachment')
        client_message_id = request.POST.get('client_message_id')
        err = _validate_chat_payload(body, uploaded)
        if err:
            return JsonResponse({'error': err}, status=400)

        msg, is_dup = _create_dedup_chat_message(
            appointment,
            request.user,
            body,
            uploaded=uploaded,
            client_message_id=client_message_id,
        )
        return JsonResponse(
            {'message': _serialize_chat_message(msg, request.user), 'duplicate': is_dup},
            status=200 if is_dup else 201,
        )

    after_raw = request.GET.get('after_id') or request.GET.get('after') or '0'
    try:
        after_id = int(after_raw)
    except (TypeError, ValueError):
        after_id = 0

    msgs = (
        appointment.chat_messages.select_related('sender')
        .filter(id__gt=after_id)
        .order_by('id')
    )
    return JsonResponse({
        'messages': [_serialize_chat_message(m, request.user) for m in msgs]
    })


@login_required
def consultation_chat_attachment(request, message_id):
    msg = get_object_or_404(
        ConsultationMessage.objects.select_related('appointment').filter(
            Q(appointment__student=request.user) | Q(appointment__professor=request.user)
        ),
        id=message_id,
    )
    if not msg.attachment:
        return HttpResponseForbidden("No attachment available.")
    return FileResponse(
        msg.attachment.open('rb'),
        as_attachment=True,
        filename=msg.attachment_name or 'attachment',
    )


def _format_full_purpose(base_purpose, roster_names, roster_ids, prep_notes, uploaded_file):
    """Append optional roster, preparation notes, and attachment metadata to purpose when provided."""
    sections = [base_purpose]
    roster_entries = []
    for idx, raw_name in enumerate(roster_names):
        name = (raw_name or '').strip()
        student_id = (roster_ids[idx] if idx < len(roster_ids) else '').strip()
        if name or student_id:
            roster_entries.append(f"{name} ({student_id})" if name and student_id else (name or student_id))
    if roster_entries:
        sections.append("Group Roster: " + ", ".join(roster_entries))
    if prep_notes:
        sections.append(f"Preparation Notes: {prep_notes}")
    if uploaded_file:
        sections.append(f"Attachment: {uploaded_file.name}")
    return "\n\n".join(sections)


def _split_slot_windows(slot, busy_ranges, today, now_time):
    """Split an AvailabilitySlot into 30-minute selectable windows with privacy-safe occupancy flags."""
    windows = []
    start_dt = datetime.combine(slot.date, slot.start_time)
    end_dt = datetime.combine(slot.date, slot.end_time)
    step = timedelta(minutes=30)
    cursor = start_dt

    while cursor < end_dt:
        next_cursor = min(cursor + step, end_dt)
        win_start = cursor.time()
        win_end = next_cursor.time()
        cursor = next_cursor

        if slot.date == today and win_end <= now_time:
            continue

        is_occupied = any(b_start < win_end and b_end > win_start for b_start, b_end in busy_ranges)
        loc = (slot.location or '').strip()
        is_online = (slot.modality == AvailabilitySlot.Modality.ONLINE) or _is_online_location(loc)
        windows.append({
            'id': f"{slot.id}-{win_start.strftime('%H%M')}",
            'slot_id': slot.id,
            'date': slot.date.strftime('%Y-%m-%d'),
            'date_label': slot.date.strftime('%a, %b %d, %Y'),
            'start': win_start.strftime('%H:%M'),
            'end': win_end.strftime('%H:%M'),
            'start_label': win_start.strftime('%I:%M %p').lstrip('0'),
            'end_label': win_end.strftime('%I:%M %p').lstrip('0'),
            'location': 'Online Session' if is_online else (loc or 'Faculty Consultation Room'),
            'modality': 'Online' if is_online else 'In-Person',
            'is_online': is_online,
            'occupied': is_occupied,
        })
    return windows


@login_required
def student_book(request):
    if request.user.role != User.Role.STUDENT:
        return HttpResponseForbidden("Access denied: Students only.")

    if request.method == 'POST':
        professor_id = request.POST.get('professor_id')
        date_str = request.POST.get('date', '').strip()
        start_time_str = request.POST.get('start_time', '').strip()
        end_time_str = request.POST.get('end_time', '').strip()
        purpose = request.POST.get('purpose', '').strip()
        selected_slots_raw = request.POST.get('selected_slots_json', '').strip()
        raw_modality = (request.POST.get('modality') or '').strip().upper()
        requested_modality = (
            Appointment.Modality.ONLINE
            if raw_modality in ('ONLINE', Appointment.Modality.ONLINE)
            else Appointment.Modality.IN_PERSON
        )

        roster_names = request.POST.getlist('roster_name')
        roster_ids = request.POST.getlist('roster_id')
        prep_notes = request.POST.get('prep_notes', '').strip()
        uploaded_file = request.FILES.get('supporting_document')

        if uploaded_file:
            ext = os.path.splitext(uploaded_file.name or '')[1].lower()
            if ext not in {'.pdf', '.doc', '.docx', '.png', '.jpg', '.jpeg'}:
                messages.error(request, 'Unsupported file type. Upload PDF, DOC, DOCX, PNG, or JPG.')
                return redirect(f"{redirect('student_book').url}?professor={professor_id}" if professor_id else 'student_book')
            if uploaded_file.size > 15 * 1024 * 1024:
                messages.error(request, 'Supporting document exceeds the 15 MB limit.')
                return redirect(f"{redirect('student_book').url}?professor={professor_id}" if professor_id else 'student_book')

        requested_windows = []
        if selected_slots_raw:
            try:
                parsed = json.loads(selected_slots_raw)
                if isinstance(parsed, list):
                    for item in parsed:
                        if isinstance(item, dict):
                            requested_windows.append((
                                (item.get('date') or '').strip(),
                                (item.get('start_time') or '').strip(),
                                (item.get('end_time') or '').strip(),
                            ))
            except (ValueError, TypeError):
                messages.error(request, 'Invalid selected slot payload.')
                return redirect(f"{redirect('student_book').url}?professor={professor_id}" if professor_id else 'student_book')

        if not requested_windows:
            if not professor_id or not date_str or not start_time_str or not end_time_str or not purpose:
                messages.error(request, 'Please complete all required fields.')
                return redirect(f"{redirect('student_book').url}?professor={professor_id}" if professor_id else 'student_book')
            requested_windows = [(date_str, start_time_str, end_time_str)]
        elif not professor_id or not purpose:
            messages.error(request, 'Please complete all required fields.')
            return redirect(f"{redirect('student_book').url}?professor={professor_id}" if professor_id else 'student_book')

        today = to_pht(timezone.now()).date()
        now = timezone.localtime()
        validated_windows = []

        for w_date_str, w_start_str, w_end_str in requested_windows:
            try:
                req_date = datetime.strptime(w_date_str, '%Y-%m-%d').date()
            except ValueError:
                messages.error(request, 'Invalid date format.')
                return redirect(f"{redirect('student_book').url}?professor={professor_id}" if professor_id else 'student_book')

            req_start = parse_time_str(w_start_str)
            req_end = parse_time_str(w_end_str)

            if not req_start or not req_end:
                messages.error(request, 'Invalid time format entered.')
                return redirect(f"{redirect('student_book').url}?professor={professor_id}")

            if req_start >= req_end:
                messages.error(request, 'Requested start time must be before end time.')
                return redirect(f"{redirect('student_book').url}?professor={professor_id}")

            if req_date < today:
                messages.error(request, 'Cannot request an appointment for a past date.')
                return redirect(f"{redirect('student_book').url}?professor={professor_id}")

            if req_date == today and req_start <= now.time():
                messages.error(request, 'Cannot request an appointment for a time that has already passed today.')
                return redirect(f"{redirect('student_book').url}?professor={professor_id}")

            validated_windows.append((req_date, req_start, req_end))

        # Deduplicate and sort chronologically so backend is the source of truth
        validated_windows = sorted(set(validated_windows), key=lambda w: (w[0], w[1], w[2]))
        unique_dates = {w[0] for w in validated_windows}
        if len(unique_dates) > 1:
            messages.error(request, 'Selected time windows must be on the same date for a single consultation request.')
            return redirect(f"{redirect('student_book').url}?professor={professor_id}")

        for idx in range(1, len(validated_windows)):
            if validated_windows[idx - 1][2] != validated_windows[idx][1]:
                messages.error(request, 'Selected time windows must be consecutive without gaps for a single consultation request.')
                return redirect(f"{redirect('student_book').url}?professor={professor_id}")

        merged_date = validated_windows[0][0]
        merged_start = validated_windows[0][1]
        merged_end = validated_windows[-1][2]
        full_purpose = _format_full_purpose(purpose, roster_names, roster_ids, prep_notes, uploaded_file)

        try:
            with transaction.atomic():
                # Lock target professor row and overlapping availability slots in deterministic order
                professor = User.objects.select_for_update().get(id=professor_id, role=User.Role.PROFESSOR)
                overlapping_slots = list(
                    AvailabilitySlot.objects.select_for_update()
                    .filter(
                        professor=professor,
                        date=merged_date,
                        is_blocked=False,
                        start_time__lt=merged_end,
                        end_time__gt=merged_start,
                    )
                    .order_by('start_time', 'id')
                )

                # Resolve each requested window against locked AvailabilitySlot rows
                matched_slots = []
                for w_date, w_start, w_end in validated_windows:
                    enclosing = next(
                        (s for s in overlapping_slots if s.start_time <= w_start and s.end_time >= w_end),
                        None,
                    )
                    if enclosing is not None:
                        matched_slots.append(enclosing)

                if len(validated_windows) > 1 and len(matched_slots) != len(validated_windows):
                    messages.error(request, 'Selected consecutive time windows must belong to available posted slots.')
                    return redirect(f"{redirect('student_book').url}?professor={professor_id}")

                if matched_slots and len(matched_slots) == len(validated_windows):
                    slot_signatures = set()
                    for s in matched_slots:
                        s_is_online = (s.modality == AvailabilitySlot.Modality.ONLINE) or _is_online_location(s.location)
                        s_loc = 'Online Session' if s_is_online else ((s.location or '').strip() or 'Faculty Consultation Room')
                        slot_signatures.add((s_is_online, s_loc))
                    if len(slot_signatures) > 1:
                        messages.error(request, 'Selected time windows must share the same modality and location.')
                        return redirect(f"{redirect('student_book').url}?professor={professor_id}")

                    primary_slot = matched_slots[0]
                    matching_slot = primary_slot if len({s.id for s in matched_slots}) == 1 else None
                    if primary_slot.modality == AvailabilitySlot.Modality.ONLINE or _is_online_location(primary_slot.location):
                        appt_modality = Appointment.Modality.ONLINE
                        initial_location = primary_slot.location or 'Online Meeting'
                        initial_meeting_link = primary_slot.meeting_link or ''
                    else:
                        appt_modality = Appointment.Modality.IN_PERSON
                        initial_location = primary_slot.location or ''
                        initial_meeting_link = ''
                else:
                    matching_slot = None
                    appt_modality = requested_modality
                    initial_location = 'Online Meeting' if appt_modality == Appointment.Modality.ONLINE else ''
                    initial_meeting_link = ''

                # Overlap formula: merged_start < existing.end_time and merged_end > existing.start_time
                has_overlap = Appointment.objects.filter(
                    professor=professor,
                    date=merged_date,
                    status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
                    start_time__lt=merged_end,
                    end_time__gt=merged_start,
                ).exists()

                if has_overlap:
                    messages.error(
                        request,
                        'Sorry, this requested time range conflicts with an existing pending, approved, or suggested booking for this professor.'
                    )
                    return redirect(f"{redirect('student_book').url}?professor={professor_id}")

                appointment = Appointment.objects.create(
                    student=request.user,
                    professor=professor,
                    date=merged_date,
                    slot=matching_slot,
                    start_time=merged_start,
                    end_time=merged_end,
                    modality=appt_modality,
                    location=initial_location,
                    meeting_link=initial_meeting_link,
                    purpose=full_purpose,
                    status=Appointment.Status.PENDING,
                )
                if uploaded_file:
                    uploaded_file.seek(0)
                    ConsultationMessage.objects.create(
                        appointment=appointment,
                        sender=request.user,
                        body='',
                        attachment=uploaded_file,
                        attachment_name=uploaded_file.name,
                    )

                date_fmt = appointment.date.strftime('%b %d, %Y')
                start_fmt = appointment.start_time.strftime('%I:%M %p')
                end_fmt = appointment.end_time.strftime('%I:%M %p')
                loc_part = f", {appointment.location}" if appointment.location else ""
                messages.success(
                    request,
                    f"Appointment request sent to Prof. {professor.display_identity} ({date_fmt}, {start_fmt} - {end_fmt}{loc_part})."
                )

                return redirect('student_dashboard')

        except User.DoesNotExist:
            messages.error(request, 'The selected professor does not exist.')
            return redirect('student_book')
        except IntegrityError:
            messages.error(request, 'Unable to book consultation due to a conflicting schedule.')
            return redirect(f"{redirect('student_book').url}?professor={professor_id}")

    # GET: Render booking page with searchable professor directory & calendar
    professors = list(
        User.objects.filter(role=User.Role.PROFESSOR, is_active=True)
        .select_related('department')
        .order_by('last_name', 'first_name', 'username')
    )
    active_dept_ids = {p.department_id for p in professors if p.department_id}
    student_dept_id = getattr(request.user, 'department_id', None)
    all_depts = list(Department.objects.all().order_by('name'))
    all_depts.sort(key=lambda d: (
        0 if d.id == student_dept_id else 1,
        0 if d.id in active_dept_ids else 1,
        d.name,
    ))
    departments = all_depts[:6]

    now = timezone.localtime()
    today = now.date()
    now_time = now.time()

    # Query earliest future availability slot for each active professor
    future_slots = list(
        AvailabilitySlot.objects.filter(professor__in=professors, is_blocked=False)
        .filter(Q(date__gt=today) | Q(date=today, end_time__gt=now_time))
        .order_by('date', 'start_time')
    )

    active_busy = Appointment.objects.filter(
        professor__in=professors,
        date__gte=today,
        status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
    ).values('professor_id', 'date', 'start_time', 'end_time')

    busy_by_prof_date = {}
    for row in active_busy:
        busy_by_prof_date.setdefault((row['professor_id'], row['date']), []).append(
            (row['start_time'], row['end_time'])
        )

    slots_by_prof = {}
    next_slot_map = {}
    for slot in future_slots:
        slots_by_prof.setdefault(slot.professor_id, []).append(slot)
        if slot.professor_id not in next_slot_map:
            next_slot_map[slot.professor_id] = slot

    professors_schedule = {}
    for prof in professors:
        prof.next_available = next_slot_map.get(prof.id)
        full_name = prof.get_full_name() or prof.username
        if prof.first_name and prof.last_name:
            initials = f"{prof.first_name[:1]}{prof.last_name[:1]}".upper()
        else:
            initials = full_name[:2].upper()
        dept_name = prof.department.name if prof.department else 'Faculty'
        prof.initials = initials
        prof.college_label = dept_name
        prof.specialization_label = f"{dept_name} Academic & Thesis Advising"
        prof.location_label = (
            prof.next_available.location
            if (prof.next_available and prof.next_available.location)
            else 'Faculty Consultation Room'
        )

        prof_windows = []
        open_dates_map = {}
        for slot in slots_by_prof.get(prof.id, []):
            busy_ranges = busy_by_prof_date.get((prof.id, slot.date), [])
            slot_wins = _split_slot_windows(slot, busy_ranges, today, now_time)
            for w in slot_wins:
                prof_windows.append(w)
                if not w['occupied'] and w['date'] not in open_dates_map:
                    open_dates_map[w['date']] = slot.date.strftime('%a, %b %d')

        prof.open_slots_count = sum(1 for w in prof_windows if not w['occupied'])
        prof.open_dates = [
            {'iso': iso, 'label': label}
            for iso, label in list(open_dates_map.items())[:4]
        ]
        professors_schedule[str(prof.id)] = {
            'id': prof.id,
            'name': f"Prof. {full_name}",
            'initials': initials,
            'department': dept_name,
            'location': prof.location_label,
            'windows': prof_windows,
            'openDates': [{'iso': iso, 'label': label} for iso, label in open_dates_map.items()],
        }

    selected_prof_id = request.GET.get('professor')
    selected_professor = None
    slots = []
    busy_appointments = []

    if selected_prof_id:
        try:
            selected_professor = (
                User.objects.select_related('department')
                .get(id=selected_prof_id, role=User.Role.PROFESSOR, is_active=True)
            )
            slots = AvailabilitySlot.objects.filter(professor=selected_professor, is_blocked=False).order_by('date', 'start_time')
            # Reserved times strictly for privacy: student names/sections/purposes omitted in payload
            busy_appointments = Appointment.objects.filter(
                professor=selected_professor,
                status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
            ).order_by('date', 'start_time')
        except (User.DoesNotExist, ValueError):
            messages.error(request, 'Selected professor not found.')

    student_upcoming = list(
        Appointment.objects.filter(
            student=request.user,
            status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
        )
        .select_related('professor')
        .order_by('date', 'start_time')
    )
    pending_count = sum(
        1 for a in student_upcoming
        if a.status in [Appointment.Status.PENDING, Appointment.Status.SUGGESTED]
    )

    return render(request, 'sinta/student_book.html', {
        'professors': professors,
        'departments': departments,
        'selected_professor': selected_professor,
        'slots': slots,
        'busy_appointments': busy_appointments,
        'today': today,
        'student_upcoming': student_upcoming,
        'pending_count': pending_count,
        'professors_schedule_json': json.dumps(professors_schedule),
    })


def _format_file_size(num_bytes):
    if num_bytes is None:
        return ''
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


@login_required
def appointment_detail(request, appointment_id):
    appointment = get_object_or_404(
        Appointment.objects.select_related('student', 'professor', 'professor__department', 'slot').prefetch_related('chat_messages'),
        Q(student=request.user) | Q(professor=request.user),
        id=appointment_id,
    )

    is_student = (appointment.student_id == request.user.id)
    is_professor = (appointment.professor_id == request.user.id)

    topic, raw_roster = _extract_topic_and_roster(appointment, appointment.student)
    prep_notes = ''
    for part in (appointment.purpose or '').split('\n\n'):
        if part.startswith('Preparation Notes:'):
            prep_notes = part[len('Preparation Notes:'):].strip()
            break

    roster = []
    for idx, item in enumerate(raw_roster):
        name = item
        sid = ''
        if '(' in item and item.endswith(')'):
            name_part, sid_part = item.rsplit('(', 1)
            name = name_part.strip()
            sid = sid_part[:-1].strip()
        roster.append({
            'name': name,
            'student_id': sid or (appointment.student.university_id if idx == 0 else '') or 'N/A',
            'role_label': 'Lead' if idx == 0 else 'Member',
        })

    attachments = []
    for m in appointment.chat_messages.exclude(attachment='').exclude(attachment__isnull=True).order_by('created_at', 'id'):
        size_label = ''
        try:
            size_label = _format_file_size(m.attachment.size)
        except Exception:
            size_label = ''
        attachments.append({
            'name': m.attachment_name or 'Attachment',
            'url': reverse('consultation_chat_attachment', args=[m.id]),
            'size': size_label,
        })

    ref_id = f"APT-{appointment.id:05d}"
    loc_display = (appointment.display_location or '').strip()
    is_online = _is_online_modality(appointment)
    meeting_link_url = _resolve_meeting_link(appointment) if (is_professor or appointment.status == Appointment.Status.APPROVED) else ''

    if appointment.status in [Appointment.Status.CANCELLED, Appointment.Status.DECLINED]:
        status_label = appointment.get_status_display()
        status_kind = 'cancelled'
    elif appointment.status == Appointment.Status.COMPLETED or appointment.live_session_state == 'Finished':
        status_label = 'Completed'
        status_kind = 'completed'
    elif appointment.status == Appointment.Status.APPROVED:
        status_label = 'Ongoing' if appointment.live_session_state == 'Ongoing' else 'Confirmed'
        status_kind = 'confirmed'
    elif appointment.status == Appointment.Status.SUGGESTED:
        status_label = 'Suggested'
        status_kind = 'pending'
    else:
        status_label = 'Pending'
        status_kind = 'pending'

    time_window = (
        f"{appointment.start_time.strftime('%I:%M %p').lstrip('0')} - "
        f"{appointment.end_time.strftime('%I:%M %p').lstrip('0')}"
    )

    if is_student:
        other_party_title = f"Prof. {appointment.professor.display_identity}"
        other_party_role = "Professor"
        chat_url = f"{reverse('consultation_chat')}?thread={ref_id}"
        back_url = reverse('my_appointments')
        back_label = "Back to My Appointments"
    else:
        other_party_title = appointment.student.display_identity
        other_party_role = "Student"
        chat_url = f"{reverse('professor_messages')}?thread={ref_id}"
        back_url = reverse('professor_requests')
        back_label = "Back to Consultation Requests"

    return render(request, 'sinta/appointment_detail.html', {
        'appointment': appointment,
        'ref_id': ref_id,
        'topic': topic,
        'notes': prep_notes,
        'roster': roster,
        'attachments': attachments,
        'loc_display': loc_display or 'To be specified / assigned',
        'is_online': is_online,
        'meeting_link_url': meeting_link_url,
        'status_label': status_label,
        'status_kind': status_kind,
        'time_window': time_window,
        'chat_url': chat_url,
        'back_url': back_url,
        'back_label': back_label,
        'is_student': is_student,
        'is_professor': is_professor,
        'other_party_title': other_party_title,
        'other_party_role': other_party_role,
    })


@login_required
def respond_to_suggestion(request, appointment_id, action):
    if request.user.role != User.Role.STUDENT or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    with transaction.atomic():
        appointment = get_object_or_404(
            Appointment.objects.select_for_update(of=('self',)),
            id=appointment_id,
            student=request.user,
        )

        # Lock professor row to serialize concurrent checks
        User.objects.select_for_update().get(id=appointment.professor_id, role=User.Role.PROFESSOR)

        if appointment.status != Appointment.Status.SUGGESTED:
            messages.error(request, 'This consultation is not awaiting counter-suggestion response.')
            return get_safe_redirect(request, 'student_dashboard')

        date_str = appointment.date.strftime('%b %d, %Y')
        start_str = appointment.start_time.strftime('%I:%M %p')
        end_str = appointment.end_time.strftime('%I:%M %p')
        loc_part = f", {appointment.location}" if appointment.location else ""

        if action == 'accept':
            overlap = Appointment.objects.filter(
                professor=appointment.professor,
                date=appointment.date,
            ).exclude(id=appointment.id).filter(
                status__in=[Appointment.Status.APPROVED, Appointment.Status.PENDING, Appointment.Status.SUGGESTED],
                start_time__lt=appointment.end_time,
                end_time__gt=appointment.start_time,
            ).exists()

            if overlap:
                messages.error(request, 'Unable to accept: time conflicts with another confirmed or pending booking.')
                return get_safe_redirect(request, 'student_dashboard')

            appointment.status = Appointment.Status.APPROVED
            appointment.save()
            transaction.on_commit(
                lambda appt_id=appointment.id: sync_appointment_created_or_updated(appt_id, request=None)
            )
            messages.success(
                request,
                f"Counter-suggestion accepted for consultation with Prof. {appointment.professor.display_identity} ({date_str}, {start_str} – {end_str}{loc_part})."
            )

        elif action == 'decline':
            appointment.status = Appointment.Status.DECLINED
            appointment.save()
            if appointment.google_event_id:
                transaction.on_commit(
                    lambda appt_id=appointment.id: sync_appointment_deleted(appt_id, request=None)
                )
            messages.success(
                request,
                f"Counter-suggestion from Prof. {appointment.professor.display_identity} ({date_str}, {start_str} – {end_str}) has been declined."
            )

    return get_safe_redirect(request, 'student_dashboard')


@login_required
def cancel_appointment(request, appointment_id):
    if request.user.role != User.Role.STUDENT or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    with transaction.atomic():
        appointment = get_object_or_404(
            Appointment.objects.select_for_update(of=('self',)),
            id=appointment_id,
            student=request.user,
        )
        if appointment.status in [Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED]:
            date_str = appointment.date.strftime('%b %d, %Y')
            start_str = appointment.start_time.strftime('%I:%M %p')
            end_str = appointment.end_time.strftime('%I:%M %p')
            appointment.status = Appointment.Status.CANCELLED
            appointment.save()
            if appointment.google_event_id:
                transaction.on_commit(
                    lambda appt_id=appointment.id: sync_appointment_deleted(appt_id, request=None)
                )
            messages.success(
                request,
                f"Consultation with Prof. {appointment.professor.display_identity} ({date_str}, {start_str} – {end_str}) has been cancelled."
            )

    return get_safe_redirect(request, 'student_dashboard')


# --- PROFESSOR PORTAL ---

@login_required
def professor_dashboard(request):
    if request.user.role != User.Role.PROFESSOR:
        return HttpResponseForbidden("Access denied: Professors only.")

    all_prof_appts = (
        Appointment.objects.filter(professor=request.user)
        .select_related('student', 'slot')
        .order_by('date', 'start_time', 'id')
    )

    action_requests = []
    confirmed_sessions = []
    history_appointments = []
    active_dates_set = set()

    for appt in all_prof_appts:
        if appt.status in [Appointment.Status.DECLINED, Appointment.Status.CANCELLED, Appointment.Status.COMPLETED] or appt.live_session_state == 'Finished':
            history_appointments.append(appt)
        elif appt.status in [Appointment.Status.PENDING, Appointment.Status.SUGGESTED]:
            action_requests.append(appt)
            active_dates_set.add(appt.date.strftime('%Y-%m-%d'))
        elif appt.status == Appointment.Status.APPROVED:
            confirmed_sessions.append(appt)
            active_dates_set.add(appt.date.strftime('%Y-%m-%d'))

    history_appointments.reverse()

    queue_requests = sorted(
        action_requests + confirmed_sessions,
        key=lambda a: (a.date, a.start_time, a.id),
    )
    for appt in queue_requests:
        topic, roster_items = _extract_topic_and_roster(appt, appt.student)
        loc = appt.display_location or 'Venue to be announced'
        is_online = _is_online_modality(appt)

        appt.ref_code = f"APT-{appt.id:05d}"
        appt.topic = topic
        appt.student_name = appt.student.get_full_name() or appt.student.username
        appt.student_section = appt.student.section or ''
        appt.location_display = loc
        appt.raw_location = appt.location or (appt.slot.location if appt.slot else '') or ''
        appt.is_online = is_online
        appt.modality = 'Online' if is_online else 'In-Person'
        appt.meeting_link_url = _resolve_meeting_link(appt)
        appt.roster_items = roster_items
        appt.roster_count = len(roster_items)
        appt.prep_notes = _extract_prep_notes(appt)

    pending_count = len(action_requests)
    approved_count = len(confirmed_sessions)

    now = timezone.localtime()
    today = now.date()
    now_time = now.time()
    ongoing_count = sum(
        1 for a in confirmed_sessions
        if a.date == today and a.start_time <= now_time and a.end_time >= now_time
    )

    all_slots = list(
        AvailabilitySlot.objects.filter(professor=request.user)
        .prefetch_related('appointments')
    )
    room_counts = Counter(
        s.location.strip()
        for s in all_slots
        if s.location and s.location.strip() and not _is_online_location(s.location)
    )
    default_room = (room_counts.most_common(1)[0][0] if room_counts else 'MAIN BLDG. RM. S-304').upper()

    open_slots_count = sum(
        1 for s in all_slots
        if not s.is_blocked
        and (s.date > today or (s.date == today and s.end_time > now_time))
        and not any(
            a.status in [Appointment.Status.PENDING, Appointment.Status.SUGGESTED, Appointment.Status.APPROVED]
            for a in s.appointments.all()
        )
    )

    professor_display_name = (
        f"Prof. {request.user.last_name}"
        if request.user.last_name
        else (request.user.get_full_name() or request.user.username)
    )

    active_dates_json = json.dumps(sorted(list(active_dates_set)))

    pending_queue = [
        a for a in action_requests
        if a.status == Appointment.Status.PENDING
    ]
    confirmed_queue = confirmed_sessions

    return render(request, 'sinta/professor_dashboard.html', {
        'action_requests': action_requests,
        'confirmed_sessions': confirmed_sessions,
        'pending_queue': pending_queue,
        'confirmed_queue': confirmed_queue,
        'history_appointments': history_appointments,
        'queue_requests': queue_requests,
        'pending_count': pending_count,
        'approved_count': approved_count,
        'confirmed_count': approved_count,
        'open_slots_count': open_slots_count,
        'ongoing_count': ongoing_count,
        'default_room': default_room,
        'professor_display_name': professor_display_name,
        'today': today,
        'active_dates_json': active_dates_json,
    })


def _extract_prep_notes(appt):
    raw = (appt.purpose or '').strip()
    for part in raw.split('\n\n'):
        if part.startswith('Preparation Notes:'):
            note = part[len('Preparation Notes:'):].strip()
            if note and note.lower() != 'none':
                return note
    return ''


@login_required
def professor_requests(request):
    if request.user.role != User.Role.PROFESSOR:
        return HttpResponseForbidden("Access denied: Professors only.")

    all_appts = list(
        Appointment.objects.filter(professor=request.user)
        .select_related('student', 'slot')
        .order_by('date', 'start_time', 'id')
    )

    active_requests = []
    needs_confirmation_requests = []
    confirmed_upcoming_requests = []
    archived_requests = []
    cancelled_requests = []

    for appt in all_appts:
        topic, roster_items = _extract_topic_and_roster(appt, appt.student)
        loc = appt.display_location or 'Venue to be announced'
        is_online = _is_online_modality(appt)

        appt.ref_code = f"APT-{appt.id:05d}"
        appt.topic = topic
        appt.student_name = appt.student.get_full_name() or appt.student.username
        appt.student_section = appt.student.section or ''
        appt.location_display = loc
        appt.raw_location = appt.location or (appt.slot.location if appt.slot else '') or ''
        appt.is_online = is_online
        appt.modality = 'Online' if is_online else 'In-Person'
        appt.meeting_link_url = _resolve_meeting_link(appt)
        appt.roster_items = roster_items
        appt.roster_count = len(roster_items)
        appt.prep_notes = _extract_prep_notes(appt)

        if appt.status in [Appointment.Status.CANCELLED, Appointment.Status.DECLINED]:
            appt.filter_status = 'cancelled'
            cancelled_requests.append(appt)
        elif appt.status == Appointment.Status.COMPLETED or appt.live_session_state == 'Finished':
            appt.filter_status = 'completed'
            archived_requests.append(appt)
        elif appt.status == Appointment.Status.APPROVED:
            appt.filter_status = 'confirmed'
            active_requests.append(appt)
            confirmed_upcoming_requests.append(appt)
        else:
            appt.filter_status = 'pending'
            active_requests.append(appt)
            needs_confirmation_requests.append(appt)

    archived_requests.reverse()
    cancelled_requests.reverse()

    active_count = len(active_requests)
    needs_confirmation_count = len(needs_confirmation_requests)
    confirmed_upcoming_count = len(confirmed_upcoming_requests)
    archived_count = len(archived_requests)
    cancelled_count = len(cancelled_requests)
    total_count = active_count + archived_count + cancelled_count
    pending_count = needs_confirmation_count

    return render(request, 'sinta/consultation_requests.html', {
        'active_requests': active_requests,
        'needs_confirmation_requests': needs_confirmation_requests,
        'confirmed_upcoming_requests': confirmed_upcoming_requests,
        'needs_confirmation_count': needs_confirmation_count,
        'confirmed_upcoming_count': confirmed_upcoming_count,
        'archived_requests': archived_requests,
        'cancelled_requests': cancelled_requests,
        'active_count': active_count,
        'archived_count': archived_count,
        'cancelled_count': cancelled_count,
        'total_count': total_count,
        'pending_count': pending_count,
        'today': timezone.localdate(),
    })


@login_required
def professor_availability(request):
    if request.user.role != User.Role.PROFESSOR:
        return HttpResponseForbidden("Access denied: Professors only.")

    today = to_pht(timezone.now()).date()

    if request.method == 'POST':
        date_str = request.POST.get('date', '').strip()
        location = request.POST.get('location', '').strip()
        modality_raw = request.POST.get('modality', '').strip()
        raw_meeting_link = request.POST.get('meeting_link', '').strip()
        repeat_weekly = request.POST.get('repeat_weekly') in ('on', 'true', '1', 'yes')
        repeat_days_raw = request.POST.getlist('repeat_days')

        def _publish_error_redirect():
            if request.POST.get('next'):
                return get_safe_redirect(request, 'professor_availability')
            return redirect(f"{reverse('professor_availability')}?tab=publish")

        if not date_str:
            messages.error(request, 'Start date is required.')
            return _publish_error_redirect()

        try:
            slot_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            messages.error(request, 'Invalid date format.')
            return _publish_error_redirect()

        if slot_date < today:
            messages.error(request, 'Cannot post availability for past dates.')
            return _publish_error_redirect()

        is_online_slot = modality_raw.lower() == 'online' or modality_raw.upper() == AvailabilitySlot.Modality.ONLINE
        slot_modality = AvailabilitySlot.Modality.ONLINE if is_online_slot else AvailabilitySlot.Modality.IN_PERSON
        if is_online_slot:
            meeting_link = _validate_meeting_link(raw_meeting_link)
            if meeting_link is None:
                messages.error(request, 'Meeting link must be a valid http:// or https:// URL.')
                return _publish_error_redirect()
            if not location:
                location = 'Online Meeting'
            elif not _is_online_location(location):
                location = f"Online - {location}"
        else:
            meeting_link = ''

        raw_pairs = []
        custom_windows_raw = (request.POST.get('custom_windows') or '').strip()
        if custom_windows_raw:
            try:
                parsed_json = json.loads(custom_windows_raw)
                if isinstance(parsed_json, list):
                    for entry in parsed_json:
                        if isinstance(entry, dict):
                            raw_pairs.append((
                                str(entry.get('start', '')).strip(),
                                str(entry.get('end', '')).strip(),
                            ))
            except (ValueError, TypeError):
                messages.error(request, 'Invalid custom time windows format.')
                return redirect(f"{reverse('professor_availability')}?tab=publish")
        else:
            starts = request.POST.getlist('window_starts')
            ends = request.POST.getlist('window_ends')
            if starts or ends:
                raw_pairs = list(zip(starts, ends))
            else:
                start_time_str = request.POST.get('start_time', '').strip()
                end_time_str = request.POST.get('end_time', '').strip()
                if start_time_str or end_time_str:
                    raw_pairs = [(start_time_str, end_time_str)]

        if not raw_pairs:
            messages.error(request, 'Add at least one valid time window.')
            return _publish_error_redirect()

        parsed_windows = []
        seen_windows = set()
        for s_str, e_str in raw_pairs:
            req_start = parse_time_str(s_str)
            req_end = parse_time_str(e_str)
            if not req_start or not req_end:
                messages.error(request, 'Please provide valid start and end times.')
                return _publish_error_redirect()
            if req_end <= req_start:
                messages.error(request, 'End time must be after start time.')
                return _publish_error_redirect()
            pair = (req_start, req_end)
            if pair not in seen_windows:
                seen_windows.add(pair)
                parsed_windows.append(pair)

        target_dates = [slot_date]
        if repeat_weekly:
            selected_weekdays = []
            for d_val in repeat_days_raw:
                try:
                    wd = int(d_val)
                    if 0 <= wd <= 6:
                        selected_weekdays.append(wd)
                except (TypeError, ValueError):
                    continue
            if not selected_weekdays:
                selected_weekdays = [slot_date.weekday()]
            end_date = slot_date + timedelta(weeks=14)
            target_dates = []
            cur = slot_date
            while cur <= end_date:
                if cur.weekday() in selected_weekdays and cur >= today:
                    target_dates.append(cur)
                cur += timedelta(days=1)

        created_slots = []
        skipped_count = 0

        for target_date in target_dates:
            existing_ranges = list(
                AvailabilitySlot.objects.filter(professor=request.user, date=target_date)
                .values_list('start_time', 'end_time')
            )
            for req_start, req_end in parsed_windows:
                overlaps = any(
                    ex_start < req_end and req_start < ex_end
                    for ex_start, ex_end in existing_ranges
                )
                if overlaps:
                    skipped_count += 1
                    continue
                try:
                    created = AvailabilitySlot.objects.create(
                        professor=request.user,
                        date=target_date,
                        start_time=req_start,
                        end_time=req_end,
                        modality=slot_modality,
                        location=location,
                        meeting_link=meeting_link,
                    )
                    existing_ranges.append((req_start, req_end))
                    created_slots.append(created)
                except IntegrityError:
                    skipped_count += 1

        if len(created_slots) == 1 and skipped_count == 0:
            s = created_slots[0]
            loc_str = f", {s.location}" if s.location else ""
            messages.success(
                request,
                f"Availability slot posted ({s.date.strftime('%b %d, %Y')}, {s.start_time.strftime('%I:%M %p')} – {s.end_time.strftime('%I:%M %p')}{loc_str})."
            )
        elif created_slots:
            messages.success(request, f"Published {len(created_slots)} availability window(s).")

        if skipped_count > 0:
            if created_slots:
                messages.warning(request, f"Skipped {skipped_count} overlapping or duplicate window(s).")
            else:
                messages.error(request, 'Selected window(s) overlap or duplicate an existing schedule window.')

        if request.POST.get('next'):
            return get_safe_redirect(request, 'professor_availability')
        return redirect(f"{reverse('professor_availability')}?tab=active")

    # GET
    my_slots = list(
        AvailabilitySlot.objects.filter(professor=request.user)
        .prefetch_related('appointments__student')
        .order_by('date', 'start_time')
    )

    now = timezone.localtime()
    now_time = now.time()

    room_counts = Counter(s.location.strip() for s in my_slots if s.location and s.location.strip() and not _is_online_location(s.location))
    default_room = room_counts.most_common(1)[0][0] if room_counts else 'Main Bldg. Rm. S-304'

    upcoming_my_slots = [
        s for s in my_slots
        if s.date > today or (s.date == today and s.end_time > now_time)
    ]
    active_slots_count = len(upcoming_my_slots)
    next_slot = upcoming_my_slots[0] if upcoming_my_slots else None

    total_hours = 0.0
    grouped = {}
    prof_active_appts = list(
        Appointment.objects.filter(
            professor=request.user,
            status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
        ).select_related('student')
    )
    for slot in my_slots:
        t1 = datetime.combine(slot.date, slot.start_time)
        t2 = datetime.combine(slot.date, slot.end_time)
        total_hours += (t2 - t1).total_seconds() / 3600.0

        active_appts = [
            a for a in prof_active_appts
            if a.date == slot.date and a.start_time < slot.end_time and a.end_time > slot.start_time
        ]
        is_booked = len(active_appts) > 0
        has_approved = any(a.status == Appointment.Status.APPROVED for a in active_appts)
        booked_state = 'Booked' if has_approved else ('Pending' if is_booked else '')
        surnames = []
        for a in active_appts:
            s_name = a.student.last_name or a.student.get_full_name() or a.student.username
            if s_name not in surnames:
                surnames.append(s_name)
        student_label = surnames[0] if len(surnames) == 1 else (f"{surnames[0]} +{len(surnames) - 1}" if surnames else '')

        loc_display = slot.location or default_room
        is_online = (slot.modality == AvailabilitySlot.Modality.ONLINE) or _is_online_location(loc_display)
        modality = 'Online' if is_online else 'In-Person'

        d_iso = slot.date.strftime('%Y-%m-%d')
        if d_iso not in grouped:
            grouped[d_iso] = {
                'date': slot.date,
                'date_iso': d_iso,
                'day_abbr': slot.date.strftime('%a').upper(),
                'date_label': slot.date.strftime('%a, %b %d, %Y'),
                'slots': [],
                'open_count': 0,
                'booked_count': 0,
                'blocked_count': 0,
            }

        if is_booked:
            grouped[d_iso]['booked_count'] += 1
        elif slot.is_blocked:
            grouped[d_iso]['blocked_count'] += 1
        else:
            grouped[d_iso]['open_count'] += 1

        grouped[d_iso]['slots'].append({
            'id': slot.id,
            'date_iso': d_iso,
            'time_range': f"{slot.start_time.strftime('%I:%M %p')} – {slot.end_time.strftime('%I:%M %p')}",
            'start_hm': slot.start_time.strftime('%H:%M'),
            'end_hm': slot.end_time.strftime('%H:%M'),
            'location': loc_display,
            'raw_location': slot.location or '',
            'meeting_link': slot.meeting_link or '',
            'modality': modality,
            'is_online': is_online,
            'is_blocked': slot.is_blocked,
            'is_booked': is_booked,
            'booked_state': booked_state,
            'student_label': student_label,
            'active_appointments_count': len(active_appts),
            'edit_url': reverse('edit_slot', args=[slot.id]),
            'block_url': reverse('toggle_block_slot', args=[slot.id]),
            'delete_url': reverse('delete_slot', args=[slot.id]),
        })

    day_groups = []
    for d_iso in sorted(grouped.keys()):
        g = grouped[d_iso]
        g['total_count'] = len(g['slots'])
        day_groups.append(g)

    total_open_hours = round(total_hours, 1)
    active_tab = 'publish' if request.GET.get('tab') == 'publish' else 'active'

    pending_count = Appointment.objects.filter(
        professor=request.user,
        status__in=[Appointment.Status.PENDING, Appointment.Status.SUGGESTED],
    ).count()

    return render(request, 'sinta/professor_availability.html', {
        'my_slots': my_slots,
        'day_groups': day_groups,
        'total_days': len(day_groups),
        'total_slots': len(my_slots),
        'default_room': default_room,
        'active_tab': active_tab,
        'today': today,
        'active_slots_count': active_slots_count,
        'next_slot': next_slot,
        'total_open_hours': total_open_hours,
        'pending_count': pending_count,
        'google_connected': bool(request.user.google_refresh_token),
        'google_connected_email': request.user.google_connected_email or '',
        'google_oauth_configured': is_google_oauth_configured(),
    })


def _require_faculty_account(user):
    return user.is_authenticated and user.role in (User.Role.PROFESSOR, User.Role.ADMIN)


@login_required
def google_calendar_sync(request):
    return google_calendar_connect(request)


@login_required
def google_calendar_connect(request):
    if not _require_faculty_account(request.user):
        return HttpResponseForbidden("Invalid request.")

    if not is_google_oauth_configured():
        messages.warning(
            request,
            'Google Calendar OAuth credentials are not configured yet. Consultation slots remain managed locally.',
        )
        return redirect(f"{reverse('professor_availability')}?tab=publish")

    state = secrets.token_urlsafe(32)
    flow = build_google_oauth_flow()
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        include_granted_scopes="true",
        state=state,
    )
    request.session['google_oauth_state'] = state
    request.session['google_oauth_user_id'] = request.user.id
    if getattr(flow, 'code_verifier', None):
        request.session['google_oauth_code_verifier'] = flow.code_verifier
    return redirect(auth_url)


@login_required
def google_calendar_callback(request):
    if not _require_faculty_account(request.user):
        return HttpResponseForbidden("Invalid request.")

    expected_state = request.session.pop('google_oauth_state', None)
    bound_user_id = request.session.pop('google_oauth_user_id', None)
    code_verifier = request.session.pop('google_oauth_code_verifier', None)

    if not is_google_oauth_configured():
        messages.warning(request, 'Google Calendar OAuth is not configured in this environment.')
        return redirect(f"{reverse('professor_availability')}?tab=publish")

    if request.GET.get('error'):
        messages.warning(request, 'Google Calendar connection was cancelled or denied.')
        return redirect(f"{reverse('professor_availability')}?tab=publish")

    code = (request.GET.get('code') or '').strip()
    state = (request.GET.get('state') or '').strip()
    if (
        not code
        or not expected_state
        or not state
        or not secrets.compare_digest(state, expected_state)
        or bound_user_id != request.user.id
    ):
        messages.error(request, 'Invalid or expired Google Calendar authorization state. Please try again.')
        return redirect(f"{reverse('professor_availability')}?tab=publish")

    try:
        flow = build_google_oauth_flow(code_verifier=code_verifier)
        flow.fetch_token(code=code)
        creds = flow.credentials

        if getattr(creds, 'refresh_token', None):
            request.user.google_refresh_token = encrypt_refresh_token(creds.refresh_token)
        elif not request.user.google_refresh_token:
            messages.warning(
                request,
                'Google did not return a refresh token. Please remove SINTALAAN access in your Google Account and reconnect.',
            )
            return redirect(f"{reverse('professor_availability')}?tab=publish")

        connected_email = ''
        try:
            from googleapiclient.discovery import build as google_build
            oauth2_service = google_build('oauth2', 'v2', credentials=creds, cache_discovery=False)
            user_info = oauth2_service.userinfo().get().execute()
            connected_email = (user_info.get('email') or '').strip()
        except Exception:
            connected_email = request.user.google_connected_email or ''

        if connected_email:
            request.user.google_connected_email = connected_email
        request.user.google_connected_at = timezone.now()
        request.user.save(
            update_fields=['google_refresh_token', 'google_connected_email', 'google_connected_at']
        )
        messages.success(
            request,
            f"Google Calendar connected ({request.user.google_connected_email or 'Connected'}).",
        )
    except Exception:
        messages.error(request, 'Unable to complete Google Calendar authorization. Please try again.')

    return redirect(f"{reverse('professor_availability')}?tab=publish")


@login_required
def google_calendar_disconnect(request):
    if not _require_faculty_account(request.user) or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    revoke_professor_token(request.user)
    request.user.google_refresh_token = None
    request.user.google_connected_email = None
    request.user.google_connected_at = None
    request.user.save(
        update_fields=['google_refresh_token', 'google_connected_email', 'google_connected_at']
    )
    messages.success(request, 'Google Calendar disconnected.')
    return redirect(f"{reverse('professor_availability')}?tab=publish")


@login_required
def delete_slot(request, slot_id):
    if request.user.role != User.Role.PROFESSOR or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    with transaction.atomic():
        slot = get_object_or_404(AvailabilitySlot, id=slot_id, professor=request.user)
        has_active = slot.appointments.filter(
            status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED]
        ).exists()

        if has_active:
            messages.error(request, 'Cannot delete availability window: active student consultations are linked to it.')
        else:
            slot.delete()
            messages.success(request, f"Availability slot ({slot.date.strftime('%b %d, %Y')}, {slot.start_time.strftime('%I:%M %p')} – {slot.end_time.strftime('%I:%M %p')}) has been removed.")

    return get_safe_redirect(request, 'professor_availability')


@login_required
def edit_slot(request, slot_id):
    if request.user.role != User.Role.PROFESSOR or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    slot = get_object_or_404(AvailabilitySlot, id=slot_id, professor=request.user)
    date_str = request.POST.get('date', '').strip()
    start_str = request.POST.get('start_time', '').strip()
    end_str = request.POST.get('end_time', '').strip()
    location = request.POST.get('location', '').strip()
    modality_raw = request.POST.get('modality', '').strip()
    raw_meeting_link = request.POST.get('meeting_link', '').strip()

    if modality_raw:
        is_online_slot = modality_raw.lower() == 'online' or modality_raw.upper() == AvailabilitySlot.Modality.ONLINE
    else:
        is_online_slot = (slot.modality == AvailabilitySlot.Modality.ONLINE) or _is_online_location(location)

    slot_modality = AvailabilitySlot.Modality.ONLINE if is_online_slot else AvailabilitySlot.Modality.IN_PERSON
    if is_online_slot:
        meeting_link = _validate_meeting_link(raw_meeting_link)
        if meeting_link is None:
            messages.error(request, 'Meeting link must be a valid http:// or https:// URL.')
            return get_safe_redirect(request, 'professor_calendar')
        if not location:
            location = 'Online Meeting'
    else:
        meeting_link = ''

    try:
        new_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        messages.error(request, 'Invalid date format.')
        return get_safe_redirect(request, 'professor_calendar')

    new_start = parse_time_str(start_str)
    new_end = parse_time_str(end_str)
    if not new_start or not new_end or new_end <= new_start:
        messages.error(request, 'End time must be after start time.')
        return get_safe_redirect(request, 'professor_calendar')

    overlaps = AvailabilitySlot.objects.filter(
        professor=request.user,
        date=new_date,
    ).exclude(id=slot.id).filter(
        start_time__lt=new_end,
        end_time__gt=new_start,
    ).exists()

    if overlaps:
        messages.error(request, 'Updated window overlaps with an existing availability slot on that date.')
        return get_safe_redirect(request, 'professor_calendar')

    try:
        slot.date = new_date
        slot.start_time = new_start
        slot.end_time = new_end
        slot.modality = slot_modality
        slot.location = location
        slot.meeting_link = meeting_link
        slot.save()
        messages.success(
            request,
            f"Availability slot updated ({new_date.strftime('%b %d, %Y')}, {new_start.strftime('%I:%M %p')} – {new_end.strftime('%I:%M %p')})."
        )
    except IntegrityError:
        messages.error(request, 'An availability slot with that exact date and time already exists.')

    return get_safe_redirect(request, 'professor_calendar')


@login_required
def toggle_block_slot(request, slot_id):
    if request.user.role != User.Role.PROFESSOR or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    slot = get_object_or_404(AvailabilitySlot, id=slot_id, professor=request.user)
    slot.is_blocked = not slot.is_blocked
    slot.save(update_fields=['is_blocked'])
    state_label = 'blocked' if slot.is_blocked else 'reopened'
    messages.success(
        request,
        f"Slot ({slot.date.strftime('%b %d, %Y')}, {slot.start_time.strftime('%I:%M %p')} – {slot.end_time.strftime('%I:%M %p')}) {state_label}."
    )
    return get_safe_redirect(request, 'professor_calendar')


def _is_online_location(loc):
    loc_lower = (loc or '').lower()
    return any(k in loc_lower for k in ('online', 'zoom', 'teams', 'meet', 'virtual', 'http://', 'https://'))


def _is_online_modality(obj):
    if getattr(obj, 'modality', '') == AvailabilitySlot.Modality.ONLINE:
        return True
    loc = getattr(obj, 'display_location', None)
    if loc is None:
        loc = getattr(obj, 'location', '')
    return _is_online_location(loc)


def _validate_meeting_link(raw_url):
    url = (raw_url or '').strip()
    if not url:
        return ''
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ('http', 'https') or not parsed.netloc:
        return None
    return url


def _resolve_meeting_link(appt):
    link = (getattr(appt, 'meeting_link', '') or '').strip()
    if link:
        return link
    slot = getattr(appt, 'slot', None)
    if slot and getattr(slot, 'meeting_link', ''):
        return slot.meeting_link.strip()
    return ''


@login_required
def professor_calendar(request):
    if request.user.role != User.Role.PROFESSOR:
        return HttpResponseForbidden("Access denied: Professors only.")

    today = to_pht(timezone.now()).date()
    view_mode = 'week' if request.GET.get('view') == 'week' else 'month'

    date_param = (request.GET.get('date') or '').strip()
    parsed_date = None
    if date_param:
        try:
            parsed_date = datetime.strptime(date_param, '%Y-%m-%d').date()
        except ValueError:
            parsed_date = None

    try:
        year = int(request.GET.get('year', parsed_date.year if parsed_date else today.year))
    except (TypeError, ValueError):
        year = today.year
    try:
        month = int(request.GET.get('month', parsed_date.month if parsed_date else today.month))
    except (TypeError, ValueError):
        month = today.month

    if month < 1 or month > 12:
        month = today.month
    if year < 2020 or year > 2035:
        year = today.year

    if view_mode == 'week' and parsed_date:
        selected_date = parsed_date
        year = selected_date.year
        month = selected_date.month
    elif parsed_date and parsed_date.year == year and parsed_date.month == month:
        selected_date = parsed_date
    elif year == today.year and month == today.month:
        selected_date = today
    else:
        selected_date = date(year, month, 1)

    month_first = date(year, month, 1)
    prev_month_first = (month_first - timedelta(days=1)).replace(day=1)
    next_month_first = (month_first + timedelta(days=32)).replace(day=1)

    cal = calendar.Calendar(firstweekday=6)
    month_matrix = cal.monthdatescalendar(year, month)

    week_monday = selected_date - timedelta(days=selected_date.weekday())
    week_dates = [week_monday + timedelta(days=i) for i in range(6)]
    prev_week_date = week_monday - timedelta(days=7)
    next_week_date = week_monday + timedelta(days=7)

    appointments = list(
        Appointment.objects.filter(
            professor=request.user,
            status__in=[Appointment.Status.APPROVED, Appointment.Status.PENDING, Appointment.Status.SUGGESTED],
        )
        .select_related('student', 'slot')
        .order_by('date', 'start_time')
    )
    slots = list(AvailabilitySlot.objects.filter(professor=request.user).order_by('date', 'start_time'))

    room_counts = Counter(s.location.strip() for s in slots if s.location and s.location.strip())
    default_room = room_counts.most_common(1)[0][0] if room_counts else 'Main Bldg. Rm. S-304'

    events_by_date = {}
    all_events_payload = []

    for appt in appointments:
        d_iso = appt.date.strftime('%Y-%m-%d')
        topic, _ = _extract_topic_and_roster(appt, appt.student)
        loc = appt.display_location or default_room
        modality = 'Online' if _is_online_location(loc) else 'In-Person'
        student_short = appt.student.last_name or appt.student.get_full_name() or appt.student.username
        status_label = 'Confirmed' if appt.status == Appointment.Status.APPROVED else (
            'Suggested' if appt.status == Appointment.Status.SUGGESTED else 'Pending'
        )
        item = {
            'kind': 'appointment',
            'id': appt.id,
            'date_iso': d_iso,
            'time_range': f"{appt.start_time.strftime('%I:%M %p')} - {appt.end_time.strftime('%I:%M %p')}",
            'student_short': student_short,
            'student_identity': appt.student.display_identity,
            'student_section': appt.student.section or 'Student',
            'topic': topic,
            'raw_purpose': appt.purpose,
            'location': loc,
            'modality': modality,
            'status': appt.status,
            'status_label': status_label,
            'detail_url': reverse('appointment_detail', args=[appt.id]),
        }
        events_by_date.setdefault(d_iso, {'appointments': [], 'slots': []})['appointments'].append(item)
        all_events_payload.append(item)

    for slot in slots:
        d_iso = slot.date.strftime('%Y-%m-%d')
        loc = slot.location or default_room
        modality = 'Online' if _is_online_location(loc) else 'In-Person'
        item = {
            'kind': 'slot',
            'id': slot.id,
            'date_iso': d_iso,
            'time_range': f"{slot.start_time.strftime('%I:%M %p')} - {slot.end_time.strftime('%I:%M %p')}",
            'start_hm': slot.start_time.strftime('%H:%M'),
            'end_hm': slot.end_time.strftime('%H:%M'),
            'location': loc,
            'raw_location': slot.location or '',
            'modality': modality,
            'is_blocked': slot.is_blocked,
            'active_appointments_count': slot.active_appointments_count,
            'edit_url': reverse('edit_slot', args=[slot.id]),
            'block_url': reverse('toggle_block_slot', args=[slot.id]),
            'delete_url': reverse('delete_slot', args=[slot.id]),
        }
        events_by_date.setdefault(d_iso, {'appointments': [], 'slots': []})['slots'].append(item)
        all_events_payload.append(item)

    month_weeks = []
    for week in month_matrix:
        row = []
        for day_obj in week:
            d_iso = day_obj.strftime('%Y-%m-%d')
            day_data = events_by_date.get(d_iso, {'appointments': [], 'slots': []})
            row.append({
                'date': day_obj,
                'date_iso': d_iso,
                'day_num': day_obj.day,
                'in_month': (day_obj.month == month),
                'is_today': (day_obj == today),
                'is_selected': (day_obj == selected_date),
                'appointments': day_data['appointments'],
                'slots': day_data['slots'],
                'booked_count': len(day_data['appointments']),
                'open_count': sum(1 for s in day_data['slots'] if not s['is_blocked']),
            })
        month_weeks.append(row)

    week_board = []
    for day_obj in week_dates:
        d_iso = day_obj.strftime('%Y-%m-%d')
        day_data = events_by_date.get(d_iso, {'appointments': [], 'slots': []})
        week_board.append({
            'date': day_obj,
            'date_iso': d_iso,
            'day_abbr': day_obj.strftime('%a').upper(),
            'date_short': day_obj.strftime('%b %d'),
            'is_today': (day_obj == today),
            'appointments': day_data['appointments'],
            'slots': day_data['slots'],
        })

    selected_iso = selected_date.strftime('%Y-%m-%d')
    selected_day_data = events_by_date.get(selected_iso, {'appointments': [], 'slots': []})
    month_label = month_first.strftime('%B %Y')
    period_label = month_label if view_mode == 'month' else f"{week_dates[0].strftime('%b %d')} - {week_dates[-1].strftime('%b %d, %Y')}"

    month_choices = [(i, calendar.month_name[i]) for i in range(1, 13)]
    year_choices = sorted(set([today.year - 1, today.year, today.year + 1, today.year + 2, year]))

    pending_count = sum(
        1 for a in appointments
        if a.status in [Appointment.Status.PENDING, Appointment.Status.SUGGESTED]
    )

    current_calendar_url = (
        f"{reverse('professor_calendar')}?view={view_mode}&year={year}&month={month}&date={selected_iso}"
    )

    return render(request, 'sinta/professor_calendar.html', {
        'appointments': appointments,
        'slots': slots,
        'view_mode': view_mode,
        'year': year,
        'month': month,
        'today': today,
        'selected_date': selected_date,
        'selected_iso': selected_iso,
        'selected_appointments': selected_day_data['appointments'],
        'selected_slots': selected_day_data['slots'],
        'month_weeks': month_weeks,
        'week_board': week_board,
        'month_label': month_label,
        'period_label': period_label,
        'default_room': default_room,
        'month_choices': month_choices,
        'year_choices': year_choices,
        'prev_month': prev_month_first,
        'next_month': next_month_first,
        'prev_week': prev_week_date,
        'next_week': next_week_date,
        'pending_count': pending_count,
        'current_calendar_url': current_calendar_url,
        'events_by_date': events_by_date,
        'all_events_payload': all_events_payload,
    })


@login_required
def professor_messages(request, appointment_id=None):
    if request.user.role != User.Role.PROFESSOR:
        return HttpResponseForbidden("Access denied: Professors only.")

    if request.method == 'GET' and (
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or request.GET.get('format') == 'json'
    ):
        target_id = _parse_ref_id(appointment_id or request.GET.get('thread'))
        if not target_id:
            return JsonResponse({'error': 'Thread not specified.'}, status=400)
        appt = (
            Appointment.objects.select_related('professor', 'student', 'slot')
            .filter(id=target_id, professor=request.user)
            .first()
        )
        if not appt:
            return JsonResponse({'error': 'Thread not found.'}, status=404)
        return _build_thread_json_payload(appt, request.user, is_student=False)

    threads = list(
        Appointment.objects.filter(professor=request.user)
        .select_related('student', 'slot')
        .order_by('-date', '-start_time', '-id')
    )

    pending_count = 0
    for t in threads:
        topic, roster_items = _extract_topic_and_roster(t, t.student)
        loc = t.display_location or 'Venue to be announced'
        t.ref_code = f"APT-{t.id:05d}"
        t.topic = topic
        t.student_name = t.student.get_full_name() or t.student.username
        t.student_section = t.student.section or ''
        t.meeting_location = loc
        t.is_online = _is_online_modality(t)
        t.modality = 'Online' if t.is_online else 'In-Person'
        t.meeting_link_url = _resolve_meeting_link(t)
        t.roster_items = roster_items

        if t.status in [Appointment.Status.PENDING, Appointment.Status.SUGGESTED] and t.live_session_state != 'Finished':
            pending_count += 1

        if t.status in [Appointment.Status.CANCELLED, Appointment.Status.DECLINED]:
            t.chat_status = t.get_status_display()
            t.chat_status_label = t.chat_status
            t.chat_status_kind = 'muted'
        elif t.status == Appointment.Status.COMPLETED or t.live_session_state == 'Finished':
            t.chat_status = 'Completed'
            t.chat_status_label = 'Completed'
            t.chat_status_kind = 'confirmed'
        elif t.status == Appointment.Status.APPROVED:
            t.chat_status = 'Ongoing' if t.live_session_state == 'Ongoing' else 'Confirmed'
            t.chat_status_label = t.chat_status
            t.chat_status_kind = 'confirmed'
        elif t.status == Appointment.Status.SUGGESTED:
            t.chat_status = 'Suggested'
            t.chat_status_label = 'Suggested'
            t.chat_status_kind = 'pending'
        else:
            t.chat_status = 'Pending'
            t.chat_status_label = 'Pending'
            t.chat_status_kind = 'pending'

    unread_map = dict(
        ConsultationMessage.objects.filter(
            appointment_id__in=[t.id for t in threads],
            is_read=False,
        )
        .exclude(sender=request.user)
        .values_list('appointment_id')
        .annotate(c=Count('id'))
    )
    for t in threads:
        t.unread_count = unread_map.get(t.id, 0)

    _enrich_chat_threads(threads, request.user, is_student=False)

    requested_id = appointment_id or request.GET.get('thread')
    active_thread = None
    target_id = _parse_ref_id(requested_id)
    if target_id:
        active_thread = next((t for t in threads if t.id == target_id), None)
    if not active_thread and threads:
        active_thread = threads[0]

    if request.method == 'POST' and active_thread is not None:
        body = (request.POST.get('body') or '').strip()
        uploaded = request.FILES.get('attachment')
        client_message_id = request.POST.get('client_message_id')
        err = _validate_chat_payload(body, uploaded)
        if err:
            messages.error(request, err)
            return redirect('professor_messages_thread', appointment_id=active_thread.id)

        _create_dedup_chat_message(
            active_thread,
            request.user,
            body,
            uploaded=uploaded,
            client_message_id=client_message_id,
        )
        return redirect('professor_messages_thread', appointment_id=active_thread.id)

    threads_payload = _build_threads_payload(threads, request.user)
    chat_messages = []
    last_message_id = 0
    if active_thread:
        active_thread.chat_messages.exclude(sender=request.user).filter(is_read=False).update(is_read=True)
        active_thread.unread_count = 0
        active_entry = threads_payload.get(active_thread.ref_code, {})
        chat_messages = active_entry.get('messages', [])
        last_message_id = active_entry.get('last_message_id', 0)

    total_count = len(threads)
    return render(request, 'sinta/professor_messages.html', {
        'threads': threads,
        'active_thread': active_thread,
        'chat_messages': chat_messages,
        'last_message_id': last_message_id,
        'threads_payload': threads_payload,
        'filtered_count': total_count,
        'total_count': total_count,
        'pending_count': pending_count,
        'has_explicit_thread': bool(requested_id),
        'form_client_message_id': str(uuid.uuid4()),
    })


@login_required
def professor_documents(request):
    if request.user.role != User.Role.PROFESSOR:
        return HttpResponseForbidden("Access denied: Professors only.")

    doc_requests = list(
        DocumentRequest.objects.filter(signatory=request.user)
        .select_related('student', 'signatory', 'signatory__department')
    )
    for d in doc_requests:
        d.student_name = d.student.display_identity
        d.student_display_name = d.student.get_full_name() or d.student.username
        d.student_section = d.student.section or ''

    active_requests = [
        d for d in doc_requests
        if d.status == DocumentRequest.Status.UNDER_REVIEW
    ]
    archived_requests = [
        d for d in doc_requests
        if d.status in (DocumentRequest.Status.SIGNED, DocumentRequest.Status.CANCELLED)
    ]
    pending_docs_count = len(active_requests)
    pending_count = Appointment.objects.filter(
        professor=request.user,
        status__in=[Appointment.Status.PENDING, Appointment.Status.SUGGESTED],
    ).count()

    return render(request, 'sinta/professor_documents.html', {
        'doc_requests': doc_requests,
        'requests_count': len(doc_requests),
        'active_requests': active_requests,
        'archived_requests': archived_requests,
        'active_count': len(active_requests),
        'archive_count': len(archived_requests),
        'pending_docs_count': pending_docs_count,
        'pending_count': pending_count,
    })


@login_required
def update_document_request_status(request, doc_id, action):
    if request.user.role != User.Role.PROFESSOR or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    doc_req = get_object_or_404(DocumentRequest, id=doc_id, signatory=request.user)
    if action == 'sign' and doc_req.status == DocumentRequest.Status.UNDER_REVIEW:
        doc_req.status = DocumentRequest.Status.SIGNED
        doc_req.save(update_fields=['status', 'updated_at'])
        messages.success(request, f"{doc_req.tracking_code} marked as Signed / Ready.")
    elif action == 'cancel' and doc_req.status == DocumentRequest.Status.UNDER_REVIEW:
        doc_req.status = DocumentRequest.Status.CANCELLED
        doc_req.save(update_fields=['status', 'updated_at'])
        messages.success(request, f"{doc_req.tracking_code} cancelled.")
    return redirect('professor_documents')


@login_required
def update_appointment_status(request, appointment_id, action):
    if request.user.role != User.Role.PROFESSOR or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    with transaction.atomic():
        # Lock professor row to serialize concurrent checks
        User.objects.select_for_update().get(id=request.user.id, role=User.Role.PROFESSOR)
        appointment = get_object_or_404(
            Appointment.objects.select_for_update(of=('self',)).select_related('slot', 'student'),
            id=appointment_id,
            professor=request.user,
        )

        location = request.POST.get('location', '').strip()
        raw_meeting_link = request.POST.get('meeting_link', '').strip()
        validated_link = _validate_meeting_link(raw_meeting_link) if raw_meeting_link else ''

        if action == 'update_link':
            if not raw_meeting_link or not raw_meeting_link.startswith(('http://', 'https://')) or validated_link is None:
                messages.error(request, 'Please enter a valid meeting link starting with http:// or https://.')
                return redirect('appointment_detail', appointment_id=appointment.id)
            appointment.meeting_link = validated_link
            if appointment.modality != Appointment.Modality.ONLINE:
                appointment.modality = Appointment.Modality.ONLINE
            if not appointment.location:
                appointment.location = 'Online Meeting'
            appointment.save(update_fields=['meeting_link', 'modality', 'location'])
            if appointment.status == Appointment.Status.APPROVED and appointment.google_event_id:
                transaction.on_commit(
                    lambda appt_id=appointment.id: sync_appointment_created_or_updated(appt_id, request=request)
                )
            messages.success(request, 'Online meeting link updated.')
            next_url = request.POST.get('next') or request.GET.get('next')
            if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                return redirect(next_url)
            return redirect('appointment_detail', appointment_id=appointment.id)

        if action == 'clear_link':
            appointment.meeting_link = ''
            appointment.save(update_fields=['meeting_link'])
            if appointment.status == Appointment.Status.APPROVED and appointment.google_event_id:
                transaction.on_commit(
                    lambda appt_id=appointment.id: sync_appointment_created_or_updated(appt_id, request=request)
                )
            messages.success(request, 'Online meeting link cleared.')
            next_url = request.POST.get('next') or request.GET.get('next')
            if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                return redirect(next_url)
            return redirect('appointment_detail', appointment_id=appointment.id)

        if raw_meeting_link and validated_link is None:
            messages.error(request, 'Meeting link must be a valid http:// or https:// URL.')
            return get_safe_redirect(request, 'professor_dashboard')

        if action == 'approve':
            if location:
                appointment.location = location
            elif not appointment.location and appointment.slot and appointment.slot.location:
                appointment.location = appointment.slot.location

            if raw_meeting_link:
                appointment.meeting_link = validated_link
            elif not appointment.meeting_link and appointment.slot and appointment.slot.meeting_link:
                appointment.meeting_link = appointment.slot.meeting_link

            # Ensure no conflicting approved appointment exists
            has_overlap = Appointment.objects.filter(
                professor=request.user,
                date=appointment.date,
                status=Appointment.Status.APPROVED,
                start_time__lt=appointment.end_time,
                end_time__gt=appointment.start_time,
            ).exclude(id=appointment.id).exists()

            if has_overlap:
                messages.error(request, 'Cannot approve: time conflicts with another already approved consultation.')
                return get_safe_redirect(request, 'professor_dashboard')

            appointment.status = Appointment.Status.APPROVED
            appointment.save()
            transaction.on_commit(
                lambda appt_id=appointment.id: sync_appointment_created_or_updated(appt_id, request=request)
            )
            date_str = appointment.date.strftime('%b %d, %Y')
            start_str = appointment.start_time.strftime('%I:%M %p')
            end_str = appointment.end_time.strftime('%I:%M %p')
            loc_part = f", {appointment.location}" if appointment.location else ""
            messages.success(
                request,
                f"Consultation with {appointment.student.display_identity} approved ({date_str}, {start_str} – {end_str}{loc_part})."
            )

        elif action == 'decline':
            appointment.status = Appointment.Status.DECLINED
            appointment.save()
            if appointment.google_event_id:
                transaction.on_commit(
                    lambda appt_id=appointment.id: sync_appointment_deleted(appt_id, request=request)
                )
            date_str = appointment.date.strftime('%b %d, %Y')
            start_str = appointment.start_time.strftime('%I:%M %p')
            end_str = appointment.end_time.strftime('%I:%M %p')
            messages.success(
                request,
                f"Consultation request from {appointment.student.display_identity} ({date_str}, {start_str} – {end_str}) has been declined."
            )

        elif action == 'cancel':
            appointment.status = Appointment.Status.CANCELLED
            appointment.save()
            if appointment.google_event_id:
                transaction.on_commit(
                    lambda appt_id=appointment.id: sync_appointment_deleted(appt_id, request=request)
                )
            date_str = appointment.date.strftime('%b %d, %Y')
            start_str = appointment.start_time.strftime('%I:%M %p')
            end_str = appointment.end_time.strftime('%I:%M %p')
            messages.success(
                request,
                f"Consultation with {appointment.student.display_identity} ({date_str}, {start_str} – {end_str}) has been cancelled."
            )

        elif action == 'complete':
            if appointment.status not in [Appointment.Status.APPROVED, Appointment.Status.COMPLETED]:
                messages.error(request, 'Only confirmed consultations can be marked completed.')
                return get_safe_redirect(request, 'professor_dashboard')
            appointment.status = Appointment.Status.COMPLETED
            appointment.save(update_fields=['status'])
            date_str = appointment.date.strftime('%b %d, %Y')
            messages.success(
                request,
                f"Consultation with {appointment.student.display_identity} ({date_str}) marked completed."
            )

        elif action == 'suggest':
            date_str = request.POST.get('date', '').strip()
            start_time_str = request.POST.get('start_time', '').strip()
            end_time_str = request.POST.get('end_time', '').strip()

            target_date = appointment.date
            if date_str:
                try:
                    target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                except ValueError:
                    messages.error(request, 'Invalid date entered for counter-suggestion.')
                    return get_safe_redirect(request, 'professor_dashboard')

            new_start = parse_time_str(start_time_str)
            new_end = parse_time_str(end_time_str)

            if not new_start or not new_end:
                messages.error(request, 'Please enter valid times for your counter-suggestion.')
                return get_safe_redirect(request, 'professor_dashboard')

            if new_start >= new_end:
                messages.error(request, 'Suggested start time must be before end time.')
                return get_safe_redirect(request, 'professor_dashboard')

            # Check overlap against other active appointments for this professor on this date
            has_overlap = Appointment.objects.filter(
                professor=request.user,
                date=target_date,
            ).exclude(id=appointment.id).filter(
                status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
                start_time__lt=new_end,
                end_time__gt=new_start,
            ).exists()

            if has_overlap:
                messages.error(request, 'Suggested time conflicts with another pending, approved, or suggested booking on this date.')
                return get_safe_redirect(request, 'professor_dashboard')

            raw_modality = (request.POST.get('modality') or '').strip().upper()
            next_modality = (
                raw_modality
                if raw_modality in (Appointment.Modality.IN_PERSON, Appointment.Modality.ONLINE)
                else appointment.modality
            )

            appointment.date = target_date
            appointment.start_time = new_start
            appointment.end_time = new_end
            appointment.modality = next_modality

            if next_modality == Appointment.Modality.ONLINE:
                candidate_link = raw_meeting_link or (location if location.startswith(('http://', 'https://')) else '')
                if candidate_link:
                    checked_link = _validate_meeting_link(candidate_link)
                    if checked_link is None:
                        messages.error(request, 'Please enter a valid meeting link starting with http:// or https://.')
                        return get_safe_redirect(request, 'professor_dashboard')
                    appointment.meeting_link = checked_link
                appointment.location = 'Online Meeting'
            else:
                appointment.meeting_link = ''
                if location and not location.startswith(('http://', 'https://')) and not _is_online_location(location):
                    appointment.location = location
                elif _is_online_location(appointment.location):
                    appointment.location = (
                        appointment.slot.location
                        if appointment.slot and appointment.slot.location and not _is_online_location(appointment.slot.location)
                        else ''
                    )

            appointment.status = Appointment.Status.SUGGESTED
            appointment.save()
            if appointment.google_event_id:
                transaction.on_commit(
                    lambda appt_id=appointment.id: sync_appointment_deleted(appt_id, request=request)
                )
            date_str = appointment.date.strftime('%b %d, %Y')
            loc_part = f", {appointment.location}" if appointment.location else ""
            messages.success(
                request,
                f"Counter-suggestion sent to {appointment.student.display_identity} ({date_str}, {new_start.strftime('%I:%M %p')} – {new_end.strftime('%I:%M %p')}{loc_part})."
            )

    return get_safe_redirect(request, 'professor_dashboard')


def _require_faculty_admin(request):
    if request.user.role != User.Role.PROFESSOR or not getattr(request.user, 'is_faculty_admin', False):
        return HttpResponseForbidden("You do not have permission to access this page.")
    return None


@login_required
def professor_admin_access(request):
    denied = _require_faculty_admin(request)
    if denied:
        return denied

    departments = Department.objects.all().order_by('name')
    faculty_qs = (
        User.objects.filter(role=User.Role.PROFESSOR)
        .select_related('department')
        .order_by('-is_faculty_admin', 'first_name', 'last_name', 'username')
    )

    faculty_list = []
    for prof in faculty_qs:
        full_name = prof.get_full_name().strip() or prof.username
        if prof.first_name or prof.last_name:
            initials = f"{prof.first_name[:1]}{prof.last_name[:1]}".upper() or prof.username[:2].upper()
        else:
            initials = prof.username[:2].upper()
        room = (prof.default_room or '').strip()
        if not room:
            slot_loc = (
                AvailabilitySlot.objects.filter(professor=prof)
                .exclude(location='')
                .values_list('location', flat=True)
                .first()
            )
            room = slot_loc or 'Main Bldg. Rm. S-304'
        faculty_list.append({
            'id': prof.id,
            'full_name': full_name,
            'initials': initials,
            'email': prof.email or prof.username,
            'department_name': prof.department.name if prof.department else 'Unassigned',
            'default_room': room,
            'is_faculty_admin': bool(prof.is_faculty_admin),
            'is_current_user': prof.id == request.user.id,
        })

    created_credentials = request.session.pop('created_faculty_credentials', None)
    form_data = request.session.pop('admin_create_form_data', None) or {}

    return render(request, 'sinta/admin_access.html', {
        'departments': departments,
        'faculty_list': faculty_list,
        'created_credentials': created_credentials,
        'form_data': form_data,
    })


@login_required
def professor_create_faculty(request):
    denied = _require_faculty_admin(request)
    if denied:
        return denied
    if request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    first_name = normalize_person_name(request.POST.get('first_name') or '')
    last_name = normalize_person_name(request.POST.get('last_name') or '')
    email = (request.POST.get('email') or '').strip().lower()
    department_id = (request.POST.get('department_id') or '').strip()
    default_room = (request.POST.get('default_room') or '').strip() or 'Main Bldg. Rm. S-304'
    temp_password = request.POST.get('temp_password') or ''
    grant_admin = request.POST.get('grant_admin') == 'on'

    form_data = {
        'first_name': first_name,
        'last_name': last_name,
        'email': email,
        'department_id': department_id,
        'default_room': default_room,
        'grant_admin': grant_admin,
    }

    if not first_name or not last_name or not email or not department_id or not temp_password:
        messages.error(request, 'Please complete all required faculty account fields.')
        request.session['admin_create_form_data'] = form_data
        return redirect('professor_admin_access')

    try:
        validate_email(email)
    except ValidationError:
        messages.error(request, 'Please enter a valid PUP email address.')
        request.session['admin_create_form_data'] = form_data
        return redirect('professor_admin_access')

    if User.objects.filter(email__iexact=email).exists():
        messages.error(request, 'An account with this email address already exists.')
        request.session['admin_create_form_data'] = form_data
        return redirect('professor_admin_access')

    department = Department.objects.filter(id=department_id).first()
    if not department:
        messages.error(request, 'Selected college or department was not found.')
        request.session['admin_create_form_data'] = form_data
        return redirect('professor_admin_access')

    try:
        validate_password(temp_password)
    except ValidationError as exc:
        messages.error(request, exc.messages[0] if exc.messages else 'Temporary password does not meet requirements.')
        request.session['admin_create_form_data'] = form_data
        return redirect('professor_admin_access')

    base_username = (email.split('@')[0] or f"{first_name}.{last_name}").lower()
    base_username = ''.join(ch for ch in base_username if ch.isalnum() or ch in '._-')[:120] or 'faculty'
    username = base_username
    suffix = 1
    while User.objects.filter(username__iexact=username).exists():
        suffix += 1
        username = f"{base_username}_{suffix}"

    with transaction.atomic():
        prof = User.objects.create_user(
            username=username,
            email=email,
            password=temp_password,
            first_name=first_name,
            last_name=last_name,
            role=User.Role.PROFESSOR,
            department=department,
            default_room=default_room,
            is_faculty_admin=grant_admin,
        )

    login_url = request.build_absolute_uri(reverse('login'))
    email_sent = False
    try:
        send_faculty_onboarding_email(
            professor_user=prof,
            temp_password=temp_password,
            assigned_college=department.name,
            assigned_room=default_room,
            login_url=login_url,
        )
        email_sent = True
    except Exception:
        email_sent = False

    request.session['created_faculty_credentials'] = {
        'name': prof.get_full_name() or prof.username,
        'email': email,
        'password': temp_password,
        'is_admin': grant_admin,
        'email_sent': email_sent,
    }
    if email_sent:
        messages.success(request, f"Faculty account created and credentials sent to {email}.")
    else:
        messages.warning(
            request,
            f"Faculty account created for {prof.get_full_name()}, but the onboarding email failed to send. Share the temporary password manually.",
        )
    return redirect('professor_admin_access')


@login_required
def professor_toggle_admin(request, prof_id):
    denied = _require_faculty_admin(request)
    if denied:
        return denied
    if request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    target = get_object_or_404(User, id=prof_id, role=User.Role.PROFESSOR)
    if target.id == request.user.id:
        messages.error(request, 'You cannot modify your own admin access during the current session.')
        return redirect('professor_admin_access')

    target.is_faculty_admin = not target.is_faculty_admin
    target.save(update_fields=['is_faculty_admin'])
    target_name = target.get_full_name() or target.username
    if target.is_faculty_admin:
        messages.success(request, f"Granted Admin Access to {target_name}.")
    else:
        messages.success(request, f"Revoked Admin Access from {target_name}.")
    return redirect('professor_admin_access')


@login_required
def notifications_feed(request):
    if request.method != 'GET':
        return JsonResponse({'error': 'Method not allowed'}, status=405)
    from .notifications import get_portal_notifications
    data = get_portal_notifications(request.user)
    response = JsonResponse(data)
    response['Cache-Control'] = 'no-store'
    return response
