from .notifications import get_portal_notifications


def portal_roles(request):
    user = getattr(request, 'user', None)
    is_faculty_admin = bool(
        user
        and user.is_authenticated
        and getattr(user, 'role', None) == 'PROFESSOR'
        and getattr(user, 'is_faculty_admin', False)
    )
    return {
        'is_faculty_admin': is_faculty_admin,
        'portal_notifications': get_portal_notifications(user),
    }
