from datetime import datetime
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, authenticate, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction, IntegrityError
from django.http import HttpResponseForbidden
from django.utils import timezone
from .models import User, AvailabilitySlot, Appointment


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

def home_redirect(request):
    if not request.user.is_authenticated:
        return redirect('login')
    if request.user.role == User.Role.PROFESSOR:
        return redirect('professor_dashboard')
    if request.user.role == User.Role.ADMIN or request.user.is_superuser:
        return redirect('/admin/')
    return redirect('student_dashboard')


def login_view(request):
    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            return redirect('home')
        messages.error(request, 'Invalid username or password.')

    return render(request, 'sinta/login.html')


def register_view(request):
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        section = request.POST.get('section', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')

        if not section:
            messages.error(request, 'Section is required.')
            return render(request, 'sinta/register.html')

        if User.objects.filter(username=username).exists():
            messages.error(request, 'Username already taken.')
            return render(request, 'sinta/register.html')

        # Public registration defaults strictly to STUDENT for security
        user = User.objects.create_user(
            username=username,
            first_name=first_name,
            last_name=last_name,
            section=section,
            email=email,
            password=password,
            role=User.Role.STUDENT,
        )
        login(request, user)
        return redirect('student_dashboard')

    return render(request, 'sinta/register.html')


def logout_view(request):
    logout(request)
    return redirect('login')


# --- STUDENT PORTAL ---

@login_required
def student_dashboard(request):
    if request.user.role != User.Role.STUDENT:
        return HttpResponseForbidden("Access denied: Students only.")

    available_slots = AvailabilitySlot.objects.select_related('professor').order_by('date', 'start_time')
    my_appointments = Appointment.objects.filter(student=request.user).select_related('professor', 'slot').order_by('-created_at')
    professors = User.objects.filter(role=User.Role.PROFESSOR).order_by('last_name', 'first_name', 'username')

    return render(request, 'sinta/student_dashboard.html', {
        'available_slots': available_slots,
        'my_appointments': my_appointments,
        'professors': professors,
    })


@login_required
def book_appointment(request, slot_id):
    if request.user.role != User.Role.STUDENT or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    purpose = request.POST.get('purpose', '').strip()
    start_time_str = request.POST.get('start_time', '').strip()
    end_time_str = request.POST.get('end_time', '').strip()

    if not purpose:
        messages.error(request, 'Please provide a purpose for your consultation.')
        return redirect('student_dashboard')

    if not start_time_str or not end_time_str:
        messages.error(request, 'Please specify both start time and end time.')
        return redirect('student_dashboard')

    req_start = parse_time_str(start_time_str)
    req_end = parse_time_str(end_time_str)

    if not req_start or not req_end:
        messages.error(request, 'Invalid time format entered.')
        return redirect('student_dashboard')

    if req_start >= req_end:
        messages.error(request, 'Requested start time must be before end time.')
        return redirect('student_dashboard')

    try:
        # Atomic transaction + select_for_update prevents concurrent double booking
        with transaction.atomic():
            slot = AvailabilitySlot.objects.select_related('professor').get(id=slot_id)
            # Lock target professor to serialize concurrent booking checks for this professor
            User.objects.select_for_update().get(id=slot.professor_id, role=User.Role.PROFESSOR)

            # Validate requested timeframe falls within the slot window
            if req_start < slot.start_time or req_end > slot.end_time:
                messages.error(
                    request,
                    f"Requested time must fall within professor's window ({slot.start_time.strftime('%I:%M %p')} – {slot.end_time.strftime('%I:%M %p')})."
                )
                return redirect('student_dashboard')

            # Prevent double-booking: reject if overlapping with any existing PENDING, APPROVED, or SUGGESTED appointment for that professor on that date
            # Overlap formula: req_start < existing.end_time and req_end > existing.start_time
            has_overlap = Appointment.objects.filter(
                professor=slot.professor,
                date=slot.date,
                status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
                start_time__lt=req_end,
                end_time__gt=req_start,
            ).exists()

            if has_overlap:
                messages.error(
                    request,
                    'Sorry, this requested time range overlaps with an existing pending, approved, or suggested booking on this slot.'
                )
                return redirect('student_dashboard')

            Appointment.objects.create(
                student=request.user,
                professor=slot.professor,
                date=slot.date,
                slot=slot,
                start_time=req_start,
                end_time=req_end,
                location=slot.location,
                purpose=purpose,
                status=Appointment.Status.PENDING,
            )
            messages.success(request, f'Appointment requested for {req_start.strftime("%I:%M %p")} – {req_end.strftime("%I:%M %p")}! Status: Pending.')

    except AvailabilitySlot.DoesNotExist:
        messages.error(request, 'The requested availability slot does not exist.')
    except User.DoesNotExist:
        messages.error(request, 'The professor for this slot does not exist.')
    except IntegrityError:
        messages.error(request, 'Unable to book this slot due to a conflicting schedule.')

    return redirect('student_dashboard')


@login_required
def request_custom_appointment(request):
    if request.user.role != User.Role.STUDENT or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    professor_id = request.POST.get('professor_id')
    date_str = request.POST.get('date', '').strip()
    start_time_str = request.POST.get('start_time', '').strip()
    end_time_str = request.POST.get('end_time', '').strip()
    purpose = request.POST.get('purpose', '').strip()

    if not professor_id or not date_str or not start_time_str or not end_time_str or not purpose:
        messages.error(request, 'Please fill in all required fields.')
        return redirect('student_dashboard')

    try:
        req_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        messages.error(request, 'Invalid date format.')
        return redirect('student_dashboard')

    req_start = parse_time_str(start_time_str)
    req_end = parse_time_str(end_time_str)

    if not req_start or not req_end:
        messages.error(request, 'Invalid time format entered.')
        return redirect('student_dashboard')

    if req_start >= req_end:
        messages.error(request, 'Requested start time must be before end time.')
        return redirect('student_dashboard')

    today = timezone.localdate()
    if req_date < today:
        messages.error(request, 'Cannot request an appointment for a past date.')
        return redirect('student_dashboard')

    try:
        with transaction.atomic():
            professor = User.objects.select_for_update().get(id=professor_id, role=User.Role.PROFESSOR)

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
                return redirect('student_dashboard')

            Appointment.objects.create(
                student=request.user,
                professor=professor,
                date=req_date,
                start_time=req_start,
                end_time=req_end,
                purpose=purpose,
                status=Appointment.Status.PENDING,
            )
            messages.success(
                request,
                f'Custom appointment requested with Prof. {professor.last_name or professor.username} for {req_date.strftime("%b %d, %Y")} ({req_start.strftime("%I:%M %p")} – {req_end.strftime("%I:%M %p")})! Status: Pending.'
            )

    except User.DoesNotExist:
        messages.error(request, 'The selected professor does not exist.')
    except IntegrityError:
        messages.error(request, 'Unable to request appointment due to a conflicting schedule.')

    return redirect('student_dashboard')


@login_required
def respond_to_suggestion(request, appointment_id, action):
    """
    Allows a student to Accept or Decline a counter-suggestion offered by the professor.
    """
    if request.user.role != User.Role.STUDENT or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    with transaction.atomic():
        appointment = get_object_or_404(
            Appointment.objects.select_for_update(),
            id=appointment_id,
            student=request.user,
        )

        if appointment.status != Appointment.Status.SUGGESTED:
            messages.error(request, 'This appointment is not awaiting counter-suggestion response.')
            return redirect('student_dashboard')

        if action == 'accept':
            # Double check that no other approved appointment now conflicts with this time
            overlap = Appointment.objects.filter(
                professor=appointment.professor,
                date=appointment.date,
            ).exclude(id=appointment.id).filter(
                status__in=[Appointment.Status.APPROVED, Appointment.Status.PENDING],
                start_time__lt=appointment.end_time,
                end_time__gt=appointment.start_time,
            ).exists()
            if overlap:
                messages.error(request, 'Unable to accept: time conflicts with another confirmed booking.')
                return redirect('student_dashboard')

            appointment.status = Appointment.Status.APPROVED
            appointment.save()
            messages.success(request, 'Counter-suggestion accepted! Your appointment is now approved.')

        elif action == 'decline':
            appointment.status = Appointment.Status.DECLINED
            appointment.save()
            messages.info(request, 'Counter-suggestion declined.')

    return redirect('student_dashboard')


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
            appointment.status = Appointment.Status.CANCELLED
            appointment.save()
            messages.success(request, 'Appointment cancelled.')

    return redirect('student_dashboard')


# --- PROFESSOR PORTAL ---

@login_required
def professor_dashboard(request):
    if request.user.role != User.Role.PROFESSOR:
        return HttpResponseForbidden("Access denied: Professors only.")

    my_slots = AvailabilitySlot.objects.filter(professor=request.user).order_by('date', 'start_time')
    appointments = Appointment.objects.filter(professor=request.user).select_related('student', 'slot').order_by('-created_at')

    return render(request, 'sinta/professor_dashboard.html', {
        'my_slots': my_slots,
        'appointments': appointments,
    })


@login_required
def add_slot(request):
    if request.user.role != User.Role.PROFESSOR or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    date = request.POST.get('date')
    start_time_str = request.POST.get('start_time')
    end_time_str = request.POST.get('end_time')
    location = request.POST.get('location', '').strip()

    req_start = parse_time_str(start_time_str)
    req_end = parse_time_str(end_time_str)

    if not req_start or not req_end:
        messages.error(request, 'Please provide valid start and end times.')
        return redirect('professor_dashboard')

    if req_end <= req_start:
        messages.error(request, 'End time must be after start time.')
        return redirect('professor_dashboard')

    try:
        AvailabilitySlot.objects.create(
            professor=request.user,
            date=date,
            start_time=req_start,
            end_time=req_end,
            location=location,
        )
        messages.success(request, 'Availability slot added.')
    except IntegrityError:
        messages.error(request, 'You already created this exact schedule slot.')

    return redirect('professor_dashboard')


@login_required
def update_appointment_status(request, appointment_id, action):
    if request.user.role != User.Role.PROFESSOR or request.method != 'POST':
        return HttpResponseForbidden("Invalid request.")

    with transaction.atomic():
        appointment = get_object_or_404(
            Appointment.objects.select_for_update().select_related('slot'),
            id=appointment_id,
            professor=request.user,
        )

        location = request.POST.get('location', '').strip()

        if action == 'approve':
            if location:
                appointment.location = location
            elif not appointment.location and appointment.slot and appointment.slot.location:
                appointment.location = appointment.slot.location

            appointment.status = Appointment.Status.APPROVED
            appointment.save()
            messages.success(request, f'Appointment approved! Meeting location: {appointment.location or "Not specified"}.')

        elif action == 'decline':
            appointment.status = Appointment.Status.DECLINED
            appointment.save()
            messages.info(request, 'Appointment declined.')

        elif action == 'suggest':
            start_time_str = request.POST.get('start_time', '').strip()
            end_time_str = request.POST.get('end_time', '').strip()

            new_start = parse_time_str(start_time_str)
            new_end = parse_time_str(end_time_str)

            if not new_start or not new_end:
                messages.error(request, 'Please enter valid times for your counter-suggestion.')
                return redirect('professor_dashboard')

            if new_start >= new_end:
                messages.error(request, 'Suggested start time must be before end time.')
                return redirect('professor_dashboard')

            slot = appointment.slot
            if slot:
                if new_start < slot.start_time or new_end > slot.end_time:
                    messages.error(
                        request,
                        f"Suggested time must fall within your availability window ({slot.start_time.strftime('%I:%M %p')} – {slot.end_time.strftime('%I:%M %p')})."
                    )
                    return redirect('professor_dashboard')

            # Check overlap against other active appointments for this professor on this date
            has_overlap = Appointment.objects.filter(
                professor=appointment.professor,
                date=appointment.date,
            ).exclude(id=appointment.id).filter(
                status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED],
                start_time__lt=new_end,
                end_time__gt=new_start,
            ).exists()

            if has_overlap:
                messages.error(request, 'Suggested time conflicts with another pending, approved, or suggested booking on this date.')
                return redirect('professor_dashboard')

            appointment.start_time = new_start
            appointment.end_time = new_end
            if location:
                appointment.location = location
            elif not appointment.location and slot and slot.location:
                appointment.location = slot.location

            appointment.status = Appointment.Status.SUGGESTED
            appointment.save()
            messages.success(
                request,
                f"Suggested time ({new_start.strftime('%I:%M %p')} – {new_end.strftime('%I:%M %p')}) sent to {appointment.student.get_full_name() or appointment.student.username}."
            )

    return redirect('professor_dashboard')
