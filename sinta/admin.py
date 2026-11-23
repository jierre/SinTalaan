from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User, AvailabilitySlot, Appointment, Department


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('name',)
    search_fields = ('name',)
    ordering = ('name',)


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'university_id', 'email', 'first_name', 'last_name', 'role', 'department', 'section', 'is_staff')
    list_filter = ('role', 'department', 'is_staff', 'is_active', 'section')
    search_fields = ('username', 'university_id', 'first_name', 'last_name', 'email')
    fieldsets = UserAdmin.fieldsets + (
        ('Academic & Role Info', {'fields': ('role', 'university_id', 'department', 'section')}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ('Academic & Role Info', {'fields': ('role', 'university_id', 'department', 'section')}),
    )


@admin.register(AvailabilitySlot)
class AvailabilitySlotAdmin(admin.ModelAdmin):
    list_display = ('professor', 'date', 'start_time', 'end_time', 'location', 'live_status')
    list_filter = ('date', 'professor')
    search_fields = ('professor__username', 'professor__first_name', 'professor__last_name', 'location')


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = (
        'student',
        'professor',
        'date',
        'start_time',
        'end_time',
        'location',
        'status',
        'request_type',
        'live_session_state',
        'created_at',
    )
    list_filter = ('status', 'date', 'professor', 'created_at')
    search_fields = (
        'student__username',
        'student__first_name',
        'student__last_name',
        'student__section',
        'professor__username',
        'professor__first_name',
        'professor__last_name',
        'location',
        'purpose',
    )
