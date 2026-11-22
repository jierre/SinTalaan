from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User, AvailabilitySlot, Appointment


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'email', 'first_name', 'last_name', 'role', 'section', 'is_staff')
    list_filter = ('role', 'is_staff', 'is_active')
    fieldsets = UserAdmin.fieldsets + (
        ('Academic & Role Info', {'fields': ('role', 'section')}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ('Academic & Role Info', {'fields': ('role', 'section')}),
    )


@admin.register(AvailabilitySlot)
class AvailabilitySlotAdmin(admin.ModelAdmin):
    list_display = ('professor', 'date', 'start_time', 'end_time', 'location', 'live_status')
    list_filter = ('date', 'professor')


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ('student', 'professor', 'date', 'start_time', 'end_time', 'slot', 'location', 'status', 'live_status', 'created_at')
    list_filter = ('status', 'date', 'professor', 'created_at')
