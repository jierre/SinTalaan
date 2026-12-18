from datetime import datetime
import hashlib
import hmac
import re
from django.conf import settings
from django.db import models
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.utils import timezone


_ROMAN_NUMERALS = {'II', 'III', 'IV', 'VI', 'VII', 'VIII', 'IX'}


def _normalize_name_segment(segment):
    if not segment or not any(ch.isalpha() for ch in segment):
        return segment
    upper_seg = segment.upper()
    if upper_seg in _ROMAN_NUMERALS:
        return upper_seg
    if segment.islower() or segment.isupper():
        return segment[0].upper() + segment[1:].lower()
    return segment[0].upper() + segment[1:]


def _normalize_name_word(word):
    parts = re.split(r"([-'])", word)
    return "".join(
        part if part in ("-", "'") else _normalize_name_segment(part)
        for part in parts
    )


def normalize_person_name(value):
    if not value:
        return ""
    collapsed = " ".join(str(value).split())
    if not collapsed:
        return ""
    return " ".join(_normalize_name_word(w) for w in collapsed.split(" "))


class Department(models.Model):
    name = models.CharField(max_length=100, unique=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class User(AbstractUser):
    class Role(models.TextChoices):
        STUDENT = 'STUDENT', 'Student'
        PROFESSOR = 'PROFESSOR', 'Professor'
        ADMIN = 'ADMIN', 'Admin'

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.STUDENT,
    )
    university_id = models.CharField(max_length=30, unique=True, null=True, blank=True)
    department = models.ForeignKey(
        Department,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='professors',
    )
    section = models.CharField(max_length=50, blank=True)
    default_room = models.CharField(max_length=150, blank=True, default='')
    is_faculty_admin = models.BooleanField(default=False)
    google_refresh_token = models.TextField(null=True, blank=True)
    google_connected_email = models.EmailField(null=True, blank=True)
    google_connected_at = models.DateTimeField(null=True, blank=True)

    @property
    def display_identity(self):
        name = self.get_full_name() or self.username
        if self.section and self.role != self.Role.PROFESSOR:
            return f"{name} ({self.section})"
        return name

    def clean(self):
        super().clean()
        self.first_name = normalize_person_name(self.first_name)
        self.last_name = normalize_person_name(self.last_name)
        if self.role == self.Role.PROFESSOR:
            self.section = ''

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        if update_fields is None:
            self.first_name = normalize_person_name(self.first_name)
            self.last_name = normalize_person_name(self.last_name)
        else:
            if 'first_name' in update_fields:
                self.first_name = normalize_person_name(self.first_name)
            if 'last_name' in update_fields:
                self.last_name = normalize_person_name(self.last_name)

        if self.role == self.Role.PROFESSOR:
            self.section = ''
            if update_fields is not None and 'role' in update_fields and 'section' not in update_fields:
                kwargs['update_fields'] = list(update_fields) + ['section']
        super().save(*args, **kwargs)

    @property
    def display_name_with_section(self):
        return self.display_identity

    def __str__(self):
        return f"{self.display_identity} ({self.get_role_display()})"


class AvailabilitySlot(models.Model):
    class Modality(models.TextChoices):
        IN_PERSON = 'IN_PERSON', 'In-Person'
        ONLINE = 'ONLINE', 'Online'

    professor = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='availability_slots',
        limit_choices_to={'role': User.Role.PROFESSOR},
    )
    date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    modality = models.CharField(
        max_length=20,
        choices=Modality.choices,
        default=Modality.IN_PERSON,
    )
    location = models.CharField(max_length=150, blank=True, default='')
    meeting_link = models.URLField(max_length=500, blank=True, default='')
    is_blocked = models.BooleanField(default=False)

    class Meta:
        ordering = ['date', 'start_time']
        constraints = [
            models.UniqueConstraint(
                fields=['professor', 'date', 'start_time', 'end_time'],
                name='unique_professor_slot',
            )
        ]

    def clean(self):
        if self.end_time <= self.start_time:
            raise ValidationError("End time must be after start time.")

    @property
    def live_status(self):
        """
        Live status comparing local date/time against date, start_time, and end_time:
        'Available', 'Ongoing', or 'Finished'.
        """
        now = timezone.localtime()
        tz = timezone.get_current_timezone()
        start_dt = timezone.make_aware(datetime.combine(self.date, self.start_time), tz)
        end_dt = timezone.make_aware(datetime.combine(self.date, self.end_time), tz)

        if now < start_dt:
            return 'Available'
        elif start_dt <= now <= end_dt:
            return 'Ongoing'
        else:
            return 'Finished'

    @property
    def active_appointments_count(self):
        return self.appointments.filter(
            status__in=[Appointment.Status.PENDING, Appointment.Status.APPROVED, Appointment.Status.SUGGESTED]
        ).count()

    def __str__(self):
        loc_str = f" @ {self.location}" if self.location else ""
        return f"Prof. {self.professor.display_identity} | {self.date} ({self.start_time:%H:%M}-{self.end_time:%H:%M}){loc_str}"


class Appointment(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        APPROVED = 'APPROVED', 'Approved'
        SUGGESTED = 'SUGGESTED', 'Suggested'
        COMPLETED = 'COMPLETED', 'Completed'
        DECLINED = 'DECLINED', 'Declined'
        CANCELLED = 'CANCELLED', 'Cancelled'

    class Modality(models.TextChoices):
        IN_PERSON = 'IN_PERSON', 'In-Person'
        ONLINE = 'ONLINE', 'Online'

    student = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='appointments',
        limit_choices_to={'role': User.Role.STUDENT},
    )
    professor = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='professor_appointments',
        limit_choices_to={'role': User.Role.PROFESSOR},
    )
    date = models.DateField()
    slot = models.ForeignKey(
        AvailabilitySlot,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='appointments',
    )
    start_time = models.TimeField()
    end_time = models.TimeField()
    modality = models.CharField(
        max_length=20,
        choices=Modality.choices,
        default=Modality.IN_PERSON,
    )
    location = models.CharField(max_length=150, blank=True, default='')
    meeting_link = models.URLField(max_length=500, blank=True, default='')
    google_event_id = models.CharField(max_length=255, null=True, blank=True)
    purpose = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def clean(self):
        if self.slot_id:
            if not self.professor_id:
                self.professor = self.slot.professor
            if not self.date:
                self.date = self.slot.date

        if self.start_time and self.end_time:
            if self.end_time <= self.start_time:
                raise ValidationError("End time must be after start time.")
            if self.slot_id:
                if self.start_time < self.slot.start_time or self.end_time > self.slot.end_time:
                    raise ValidationError("Appointment must fall within the availability slot window.")

    def save(self, *args, **kwargs):
        if self.slot_id:
            if not self.professor_id:
                self.professor = self.slot.professor
            if not self.date:
                self.date = self.slot.date
        super().save(*args, **kwargs)

    @property
    def availability_slot(self):
        return self.slot

    @property
    def display_location(self):
        if self.location:
            return self.location
        if self.slot and self.slot.location:
            return self.slot.location
        return ''

    @property
    def request_type(self):
        return 'Posted Slot' if self.slot_id else 'Custom Request'

    @property
    def live_session_state(self):
        """
        Live session state using timezone.localtime():
        - 'Ongoing' (if status is APPROVED and current local time is between start_time and end_time on date)
        - 'Finished' (if past end_time on date or date is in the past)
        - None for upcoming sessions
        """
        if self.status == self.Status.COMPLETED:
            return 'Finished'
        if not self.date or not self.start_time or not self.end_time:
            return None

        now = timezone.localtime()
        tz = timezone.get_current_timezone()
        start_dt = timezone.make_aware(datetime.combine(self.date, self.start_time), tz)
        end_dt = timezone.make_aware(datetime.combine(self.date, self.end_time), tz)

        if now > end_dt:
            return 'Finished'
        elif self.status == self.Status.APPROVED and (start_dt <= now <= end_dt):
            return 'Ongoing'
        return None

    @property
    def live_status(self):
        return self.live_session_state

    def __str__(self):
        if self.slot_id:
            target = f"{self.slot}"
        elif self.professor_id and self.date:
            target = f"Prof. {self.professor.display_identity} | {self.date}"
        else:
            target = "Custom Consultation"
        return f"{self.student.display_identity} -> {target} ({self.start_time:%H:%M}-{self.end_time:%H:%M}) [{self.status}]"


class PendingRegistration(models.Model):
    student_number = models.CharField(max_length=30)
    username = models.CharField(max_length=150)
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    section = models.CharField(max_length=50)
    email = models.EmailField(unique=True)
    password_hash = models.CharField(max_length=255)
    otp_hash = models.CharField(max_length=64)
    attempts = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField()
    last_sent_at = models.DateTimeField()

    @staticmethod
    def hash_otp(email, code):
        normalized_email = (email or "").strip().lower()
        payload = f"{normalized_email}:{code}:{settings.SECRET_KEY}".encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def verify_otp(self, code):
        expected = self.hash_otp(self.email, code)
        return hmac.compare_digest(self.otp_hash, expected)

    def is_expired(self):
        return timezone.now() > self.expires_at

    def __str__(self):
        return f"{self.email} ({self.username})"


class PasswordResetOTP(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='password_reset_otp',
    )
    otp_hash = models.CharField(max_length=128)
    attempts = models.PositiveSmallIntegerField(default=0)
    is_verified = models.BooleanField(default=False)
    expires_at = models.DateTimeField()
    last_sent_at = models.DateTimeField()

    @staticmethod
    def hash_otp(user_id, code):
        payload = f"{user_id}:{code}:{settings.SECRET_KEY}".encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def verify_otp(self, code):
        expected = self.hash_otp(self.user_id, code)
        return hmac.compare_digest(self.otp_hash, expected)

    def is_expired(self):
        return timezone.now() > self.expires_at

    def __str__(self):
        return f"PasswordResetOTP(user_id={self.user_id}, verified={self.is_verified})"


class ConsultationMessage(models.Model):
    appointment = models.ForeignKey(
        Appointment,
        on_delete=models.CASCADE,
        related_name='chat_messages',
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='sent_consultation_messages',
    )
    body = models.TextField(blank=True)
    attachment = models.FileField(upload_to='consultation_attachments/%Y/%m/', null=True, blank=True)
    attachment_name = models.CharField(max_length=255, blank=True)
    is_read = models.BooleanField(default=False)
    client_message_id = models.CharField(max_length=64, null=True, blank=True, default=None)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']
        indexes = [
            models.Index(fields=['appointment', 'id']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['appointment', 'sender', 'client_message_id'],
                condition=models.Q(client_message_id__isnull=False) & ~models.Q(client_message_id=''),
                name='uniq_consultation_msg_client_id',
            ),
        ]

    def __str__(self):
        return f"Msg({self.appointment_id}) by {self.sender.username}"


class DocumentRequest(models.Model):
    class Status(models.TextChoices):
        UNDER_REVIEW = 'UNDER_REVIEW', 'Under Review'
        SIGNED = 'SIGNED', 'Signed / Ready'
        CANCELLED = 'CANCELLED', 'Cancelled'

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='document_requests',
        limit_choices_to={'role': User.Role.STUDENT},
    )
    signatory = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='signatory_document_requests',
        limit_choices_to={'role': User.Role.PROFESSOR},
    )
    document_type = models.CharField(max_length=120)
    custom_title = models.CharField(max_length=200, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.UNDER_REVIEW,
    )
    signed_file = models.FileField(upload_to='signed_documents/', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']

    @property
    def tracking_code(self):
        return f"DOC-{self.id:05d}"

    @property
    def document_title(self):
        if self.document_type == 'Other' and self.custom_title.strip():
            return self.custom_title.strip()
        return self.document_type

    @property
    def signatory_name(self):
        return f"Prof. {self.signatory.display_identity}"

    def __str__(self):
        return f"{self.tracking_code} | {self.document_title} ({self.student.display_identity})"
