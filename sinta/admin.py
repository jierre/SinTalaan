from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm
from .models import User, AvailabilitySlot, Appointment, Department, ConsultationMessage, DocumentRequest, normalize_person_name


class CustomUserChangeForm(UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()
        if 'first_name' in cleaned:
            cleaned['first_name'] = normalize_person_name(cleaned.get('first_name'))
        if 'last_name' in cleaned:
            cleaned['last_name'] = normalize_person_name(cleaned.get('last_name'))
        if cleaned.get('role') == User.Role.PROFESSOR:
            cleaned['section'] = ''
        return cleaned


class CustomUserCreationForm(AdminUserCreationForm):
    class Meta(AdminUserCreationForm.Meta):
        model = User
        fields = AdminUserCreationForm.Meta.fields + ('email', 'role', 'university_id', 'department', 'section', 'default_room', 'is_faculty_admin')

    def clean(self):
        cleaned = super().clean()
        if 'first_name' in cleaned:
            cleaned['first_name'] = normalize_person_name(cleaned.get('first_name'))
        if 'last_name' in cleaned:
            cleaned['last_name'] = normalize_person_name(cleaned.get('last_name'))
        if cleaned.get('role') == User.Role.PROFESSOR:
            cleaned['section'] = ''
        return cleaned


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('name',)
    search_fields = ('name',)
    ordering = ('name',)


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    form = CustomUserChangeForm
    add_form = CustomUserCreationForm
    list_display = ('username', 'university_id', 'email', 'first_name', 'last_name', 'role', 'department', 'display_section', 'is_faculty_admin', 'is_staff')
    list_filter = ('role', 'department', 'is_faculty_admin', 'is_staff', 'is_active')
    search_fields = ('username', 'university_id', 'first_name', 'last_name', 'email')
    fieldsets = UserAdmin.fieldsets + (
        ('Academic & Role Info', {'fields': ('role', 'university_id', 'department', 'section', 'default_room', 'is_faculty_admin')}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ('Academic & Role Info', {'fields': ('role', 'university_id', 'department', 'section', 'default_room', 'is_faculty_admin')}),
    )

    class Media:
        js = ('sinta/js/name_normalize.js', 'sinta/js/admin_user_section.js')

    @admin.display(description='Section', ordering='section')
    def display_section(self, obj):
        if obj.role == User.Role.PROFESSOR:
            return '-'
        return obj.section or '-'

    def save_model(self, request, obj, form, change):
        if obj.role == User.Role.PROFESSOR:
            obj.section = ''
        super().save_model(request, obj, form, change)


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


@admin.register(ConsultationMessage)
class ConsultationMessageAdmin(admin.ModelAdmin):
    list_display = ('appointment', 'sender', 'attachment_name', 'created_at')
    list_filter = ('created_at',)
    search_fields = ('body', 'attachment_name', 'sender__username')


@admin.register(DocumentRequest)
class DocumentRequestAdmin(admin.ModelAdmin):
    list_display = ('tracking_code', 'student', 'signatory', 'document_title', 'status', 'created_at')
    list_filter = ('status', 'created_at')
    search_fields = ('student__username', 'signatory__username', 'document_type', 'custom_title')
