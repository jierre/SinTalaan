import json
import math
import secrets
import urllib.error
from datetime import datetime, timedelta
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, authenticate, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import make_password
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction, IntegrityError
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from .emails import send_brevo_otp_email
from .models import User, AvailabilitySlot, Appointment, Department, PendingRegistration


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
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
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


# --- STUDENT PORTAL ---

@login_required
def student_dashboard(request):
    if request.user.role != User.Role.STUDENT:
        return HttpResponseForbidden("Access denied: Students only.")

    all_appointments = (
        Appointment.objects.filter(student=request.user)
        .select_related('professor', 'slot')
        .order_by('date', 'start_time')
    )

    active_appointments = []
    history_appointments = []

    for appt in all_appointments:
        if appt.status in [Appointment.Status.DECLINED, Appointment.Status.CANCELLED]:
            history_appointments.append(appt)
        elif appt.live_session_state == 'Finished':
            history_appointments.append(appt)
        else:
            active_appointments.append(appt)

    # Sort history with most recent first
    history_appointments.reverse()

    active_count = len(active_appointments)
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

    active_dates_set = {a.date.strftime('%Y-%m-%d') for a in active_appointments}
    active_dates_json = json.dumps(sorted(list(active_dates_set)))

    return render(request, 'sinta/student_dashboard.html', {
        'active_appointments': active_appointments,
        'upcoming_appointments': active_appointments,
        'history_appointments': history_appointments,
        'active_count': active_count,
        'pending_count': pending_count,
        'completed_count': completed_count,
        'next_confirmed': next_confirmed,
        'active_dates_json': active_dates_json,
    })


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

        if not professor_id or not date_str or not start_time_str or not end_time_str or not purpose:
            messages.error(request, 'Please complete all required fields.')
            return redirect(f"{redirect('student_book').url}?professor={professor_id}" if professor_id else 'student_book')

        try:
            req_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            messages.error(request, 'Invalid date format.')
            return redirect(f"{redirect('student_book').url}?professor={professor_id}" if professor_id else 'student_book')

        req_start = parse_time_str(start_time_str)
        req_end = parse_time_str(end_time_str)

        if not req_start or not req_end:
            messages.error(request, 'Invalid time format entered.')
            return redirect(f"{redirect('student_book').url}?professor={professor_id}")

        if req_start >= req_end:
            messages.error(request, 'Requested start time must be before end time.')
            return redirect(f"{redirect('student_book').url}?professor={professor_id}")

        today = timezone.localdate()
        if req_date < today:
            messages.error(request, 'Cannot request an appointment for a past date.')
            return redirect(f"{redirect('student_book').url}?professor={professor_id}")

        now = timezone.localtime()
        if req_date == today and req_start <= now.time():
            messages.error(request, 'Cannot request an appointment for a time that has already passed today.')
            return redirect(f"{redirect('student_book').url}?professor={professor_id}")

        try:
            with transaction.atomic():
                # Lock target professor row to serialize concurrent booking checks
                professor = User.objects.select_for_update().get(id=professor_id, role=User.Role.PROFESSOR)

                # Overlap formula: req_start < existing.end_time and req_end > existing.start_time
                has_overlap = Appointment.objects.filter(
                    professor=professor,
                    date=req_date,
                    status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
                    start_time__lt=req_end,
                    end_time__gt=req_start,
                ).exists()

                if has_overlap:
                    messages.error(
                        request,
                        'Sorry, this requested time range conflicts with an existing pending, approved, or suggested booking for this professor.'
                    )
                    return redirect(f"{redirect('student_book').url}?professor={professor_id}")

                # Automatically check if a matching AvailabilitySlot fully encloses requested range
                matching_slot = AvailabilitySlot.objects.filter(
                    professor=professor,
                    date=req_date,
                    start_time__lte=req_start,
                    end_time__gte=req_end,
                ).first()

                initial_location = matching_slot.location if (matching_slot and matching_slot.location) else ''

                appointment = Appointment.objects.create(
                    student=request.user,
                    professor=professor,
                    date=req_date,
                    slot=matching_slot,
                    start_time=req_start,
                    end_time=req_end,
                    location=initial_location,
                    purpose=purpose,
                    status=Appointment.Status.PENDING,
                )

                date_str = req_date.strftime('%b %d, %Y')
                start_str = req_start.strftime('%I:%M %p')
                end_str = req_end.strftime('%I:%M %p')
                loc_part = f", {appointment.location}" if appointment.location else ""
                messages.success(
                    request,
                    f"Appointment request sent to Prof. {professor.display_identity} ({date_str}, {start_str} – {end_str}{loc_part})."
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
    departments = Department.objects.all().order_by('name')

    now = timezone.localtime()
    today = now.date()
    now_time = now.time()

    # Query earliest future availability slot for each active professor
    future_slots = (
        AvailabilitySlot.objects.filter(professor__in=professors)
        .filter(Q(date__gt=today) | Q(date=today, end_time__gt=now_time))
        .order_by('date', 'start_time')
    )

    next_slot_map = {}
    for slot in future_slots:
        if slot.professor_id not in next_slot_map:
            next_slot_map[slot.professor_id] = slot

    for prof in professors:
        prof.next_available = next_slot_map.get(prof.id)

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
            slots = AvailabilitySlot.objects.filter(professor=selected_professor).order_by('date', 'start_time')
            # Reserved times strictly for privacy: student names/sections/purposes omitted in payload
            busy_appointments = Appointment.objects.filter(
                professor=selected_professor,
                status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
            ).order_by('date', 'start_time')
        except User.DoesNotExist:
            messages.error(request, 'Selected professor not found.')

    student_upcoming = (
        Appointment.objects.filter(
            student=request.user,
            status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
        )
        .select_related('professor')
        .order_by('date', 'start_time')
    )

    return render(request, 'sinta/student_book.html', {
        'professors': professors,
        'departments': departments,
        'selected_professor': selected_professor,
        'slots': slots,
        'busy_appointments': busy_appointments,
        'today': today,
        'student_upcoming': student_upcoming,
    })


@login_required
def appointment_detail(request, appointment_id):
    appointment = get_object_or_404(
        Appointment.objects.select_related('student', 'professor', 'professor__department', 'slot'),
        Q(student=request.user) | Q(professor=request.user),
        id=appointment_id,
    )

    is_student = (appointment.student_id == request.user.id)
    is_professor = (appointment.professor_id == request.user.id)

    if is_student:
        other_party_title = f"Prof. {appointment.professor.display_identity}"
        other_party_role = "Professor"
    else:
        other_party_title = appointment.student.display_identity
        other_party_role = "Student"

    return render(request, 'sinta/appointment_detail.html', {
        'appointment': appointment,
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
            Appointment.objects.select_for_update(),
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
            messages.success(
                request,
                f"Counter-suggestion accepted for consultation with Prof. {appointment.professor.display_identity} ({date_str}, {start_str} – {end_str}{loc_part})."
            )

        elif action == 'decline':
            appointment.status = Appointment.Status.DECLINED
            appointment.save()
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
            Appointment.objects.select_for_update(),
            id=appointment_id,
            student=request.user,
        )
        if appointment.status in [Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED]:
            date_str = appointment.date.strftime('%b %d, %Y')
            start_str = appointment.start_time.strftime('%I:%M %p')
            end_str = appointment.end_time.strftime('%I:%M %p')
            appointment.status = Appointment.Status.CANCELLED
            appointment.save()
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
        .order_by('date', 'start_time')
    )

    action_requests = []
    confirmed_sessions = []
    history_appointments = []
    active_dates_set = set()

    for appt in all_prof_appts:
        if appt.status in [Appointment.Status.DECLINED, Appointment.Status.CANCELLED] or appt.live_session_state == 'Finished':
            history_appointments.append(appt)
        elif appt.status in [Appointment.Status.PENDING, Appointment.Status.SUGGESTED]:
            action_requests.append(appt)
            active_dates_set.add(appt.date.strftime('%Y-%m-%d'))
        elif appt.status == Appointment.Status.APPROVED:
            confirmed_sessions.append(appt)
            active_dates_set.add(appt.date.strftime('%Y-%m-%d'))

    history_appointments.reverse()

    pending_count = len(action_requests)
    approved_count = len(confirmed_sessions)

    now = timezone.localtime()
    today = now.date()
    now_time = now.time()
    ongoing_count = sum(
        1 for a in confirmed_sessions
        if a.date == today and a.start_time <= now_time and a.end_time >= now_time
    )

    active_dates_json = json.dumps(sorted(list(active_dates_set)))

    return render(request, 'sinta/professor_dashboard.html', {
        'action_requests': action_requests,
        'confirmed_sessions': confirmed_sessions,
        'history_appointments': history_appointments,
        'pending_count': pending_count,
        'approved_count': approved_count,
        'ongoing_count': ongoing_count,
        'active_dates_json': active_dates_json,
    })


@login_required
def professor_availability(request):
    if request.user.role != User.Role.PROFESSOR:
        return HttpResponseForbidden("Access denied: Professors only.")

    if request.method == 'POST':
        date_str = request.POST.get('date', '').strip()
        start_time_str = request.POST.get('start_time', '').strip()
        end_time_str = request.POST.get('end_time', '').strip()
        location = request.POST.get('location', '').strip()

        if not date_str or not start_time_str or not end_time_str:
            messages.error(request, 'Date, start time, and end time are required.')
            return redirect('professor_availability')

        try:
            slot_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            messages.error(request, 'Invalid date format.')
            return redirect('professor_availability')

        req_start = parse_time_str(start_time_str)
        req_end = parse_time_str(end_time_str)

        if not req_start or not req_end:
            messages.error(request, 'Please provide valid start and end times.')
            return redirect('professor_availability')

        if req_end <= req_start:
            messages.error(request, 'End time must be after start time.')
            return redirect('professor_availability')

        if slot_date < timezone.localdate():
            messages.error(request, 'Cannot post availability for past dates.')
            return redirect('professor_availability')

        try:
            AvailabilitySlot.objects.create(
                professor=request.user,
                date=slot_date,
                start_time=req_start,
                end_time=req_end,
                location=location,
            )
            loc_str = f", {location}" if location else ""
            messages.success(
                request,
                f"Availability slot posted ({slot_date.strftime('%b %d, %Y')}, {req_start.strftime('%I:%M %p')} – {req_end.strftime('%I:%M %p')}{loc_str})."
            )
        except IntegrityError:
            messages.error(request, 'You have already posted this exact schedule window.')

        return redirect('professor_availability')

    # GET
    my_slots = (
        AvailabilitySlot.objects.filter(professor=request.user)
        .prefetch_related('appointments')
        .order_by('date', 'start_time')
    )

    now = timezone.localtime()
    today = now.date()
    now_time = now.time()

    active_slots_count = AvailabilitySlot.objects.filter(
        professor=request.user
    ).filter(
        Q(date__gt=today) | Q(date=today, end_time__gt=now_time)
    ).count()

    next_slot = (
        AvailabilitySlot.objects.filter(professor=request.user)
        .filter(Q(date__gt=today) | Q(date=today, end_time__gt=now_time))
        .order_by('date', 'start_time')
        .first()
    )

    total_hours = 0.0
    for slot in my_slots:
        t1 = datetime.combine(slot.date, slot.start_time)
        t2 = datetime.combine(slot.date, slot.end_time)
        total_hours += (t2 - t1).total_seconds() / 3600.0
    total_open_hours = round(total_hours, 1)

    return render(request, 'sinta/professor_availability.html', {
        'my_slots': my_slots,
        'today': today,
        'active_slots_count': active_slots_count,
        'next_slot': next_slot,
        'total_open_hours': total_open_hours,
    })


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

    return redirect('professor_availability')


@login_required
def professor_calendar(request):
    if request.user.role != User.Role.PROFESSOR:
        return HttpResponseForbidden("Access denied: Professors only.")

    appointments = (
        Appointment.objects.filter(
            professor=request.user,
            status__in=[Appointment.Status.APPROVED, Appointment.Status.PENDING, Appointment.Status.SUGGESTED],
        )
        .select_related('student', 'slot')
        .order_by('date', 'start_time')
    )

    slots = AvailabilitySlot.objects.filter(professor=request.user).order_by('date', 'start_time')

    return render(request, 'sinta/professor_calendar.html', {
        'appointments': appointments,
        'slots': slots,
    })


@login_required
def update_appointment_status(request, appointment_id, action):
    if request.user.role != User.Role.PROFESSOR or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    with transaction.atomic():
        # Lock professor row to serialize concurrent checks
        User.objects.select_for_update().get(id=request.user.id, role=User.Role.PROFESSOR)
        appointment = get_object_or_404(
            Appointment.objects.select_for_update().select_related('slot', 'student'),
            id=appointment_id,
            professor=request.user,
        )

        location = request.POST.get('location', '').strip()

        if action == 'approve':
            if location:
                appointment.location = location
            elif not appointment.location and appointment.slot and appointment.slot.location:
                appointment.location = appointment.slot.location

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
            date_str = appointment.date.strftime('%b %d, %Y')
            start_str = appointment.start_time.strftime('%I:%M %p')
            end_str = appointment.end_time.strftime('%I:%M %p')
            messages.success(
                request,
                f"Consultation with {appointment.student.display_identity} ({date_str}, {start_str} – {end_str}) has been cancelled."
            )

        elif action == 'suggest':
            start_time_str = request.POST.get('start_time', '').strip()
            end_time_str = request.POST.get('end_time', '').strip()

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
                date=appointment.date,
            ).exclude(id=appointment.id).filter(
                status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
                start_time__lt=new_end,
                end_time__gt=new_start,
            ).exists()

            if has_overlap:
                messages.error(request, 'Suggested time conflicts with another pending, approved, or suggested booking on this date.')
                return get_safe_redirect(request, 'professor_dashboard')

            appointment.start_time = new_start
            appointment.end_time = new_end
            if location:
                appointment.location = location
            elif not appointment.location and appointment.slot and appointment.slot.location:
                appointment.location = appointment.slot.location

            appointment.status = Appointment.Status.SUGGESTED
            appointment.save()
            date_str = appointment.date.strftime('%b %d, %Y')
            loc_part = f", {appointment.location}" if appointment.location else ""
            messages.success(
                request,
                f"Counter-suggestion sent to {appointment.student.display_identity} ({date_str}, {new_start.strftime('%I:%M %p')} – {new_end.strftime('%I:%M %p')}{loc_part})."
            )

    return get_safe_redirect(request, 'professor_dashboard')
