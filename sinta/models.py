from datetime import datetime
from django.db import models
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.utils import timezone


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
    section = models.CharField(max_length=50, blank=True)

    @property
    def display_name_with_section(self):
        name = self.get_full_name() or self.username
        if self.section:
            return f"{name} ({self.section})"
        return name

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


class AvailabilitySlot(models.Model):
    professor = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='availability_slots',
        limit_choices_to={'role': User.Role.PROFESSOR},
    )
    date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    location = models.CharField(max_length=150, blank=True, default='')

    class Meta:
        ordering = ['date', 'start_time']
        constraints = [
            # Prevents a professor from creating identical duplicate slots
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
        Real-time Microsoft Teams-style status:
        Available (active/upcoming window), Ongoing (currently within window), or Finished (past end time).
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

    def __str__(self):
        loc_str = f" @ {self.location}" if self.location else ""
        return f"Prof. {self.professor.last_name or self.professor.username} | {self.date} ({self.start_time:%H:%M}-{self.end_time:%H:%M}){loc_str}"


class Appointment(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        APPROVED = 'APPROVED', 'Approved'
        DECLINED = 'DECLINED', 'Declined'
        CANCELLED = 'CANCELLED', 'Cancelled'
        SUGGESTED = 'SUGGESTED', 'Suggested'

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
    location = models.CharField(max_length=150, blank=True, default='')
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
    def live_status(self):
        """
        Real-time Microsoft Teams-style status:
        Ongoing (currently within meeting timeframe), Finished (past end time), or Upcoming.
        """
        if not self.date or not self.start_time or not self.end_time:
            return 'Upcoming'

        now = timezone.localtime()
        tz = timezone.get_current_timezone()
        start_dt = timezone.make_aware(datetime.combine(self.date, self.start_time), tz)
        end_dt = timezone.make_aware(datetime.combine(self.date, self.end_time), tz)

        if now < start_dt:
            return 'Upcoming'
        elif start_dt <= now <= end_dt:
            return 'Ongoing'
        else:
            return 'Finished'

    def __str__(self):
        if self.slot_id:
            target = f"{self.slot}"
        elif self.professor_id and self.date:
            target = f"Prof. {self.professor.last_name or self.professor.username} | {self.date}"
        else:
            target = "Custom Consultation"
        return f"{self.student.username} -> {target} ({self.start_time:%H:%M}-{self.end_time:%H:%M}) [{self.status}]"
