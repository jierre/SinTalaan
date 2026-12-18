from datetime import datetime
from django.urls import reverse
from django.utils import timezone
from django.utils.timesince import timesince

from .models import Appointment, ConsultationMessage, DocumentRequest, User


def _short_timesince(dt):
    if not dt:
        return ''
    now = timezone.now()
    diff = now - dt
    seconds = int(diff.total_seconds())
    if seconds < 60:
        return 'Just now'
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    local_dt = timezone.localtime(dt)
    if local_dt.year == timezone.localtime(now).year:
        return local_dt.strftime('%b %d')
    return local_dt.strftime('%b %d, %Y')


def _format_appt_slot(appt):
    if not appt.date or not appt.start_time:
        return ''
    day_str = appt.date.strftime('%b %d')
    time_str = appt.start_time.strftime('%I:%M %p').lstrip('0')
    return f"{day_str}, {time_str}"


def _truncate_text(text, max_len=72):
    cleaned = ' '.join((text or '').split())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 3].rstrip() + '...'


def get_portal_notifications(user, active_role=None):
    if not user or not getattr(user, 'is_authenticated', False):
        return {
            'total_count': 0,
            'badge_text': '',
            'groups': [],
            'footer_links': [],
        }

    role = active_role or getattr(user, 'role', None)
    groups = []

    if role == User.Role.PROFESSOR:
        consult_qs = (
            Appointment.objects.filter(
                professor=user,
                status__in=[Appointment.Status.PENDING, Appointment.Status.SUGGESTED],
            )
            .select_related('student')
            .order_by('-created_at', '-id')
        )
        consult_total = consult_qs.count()
        consult_items = []
        for appt in consult_qs[:5]:
            section = getattr(appt.student, 'section', '') or ''
            student_label = appt.student.display_identity
            if section:
                student_label = f"{student_label} ({section})"
            topic = _truncate_text(appt.purpose, 48)
            context_text = f"{student_label} - {topic}" if topic else student_label
            consult_items.append({
                'title': 'Confirm request' if appt.status == Appointment.Status.PENDING else 'Reschedule request',
                'context': context_text,
                'ref_code': f"APT-{appt.id:05d}",
                'badge': '',
                'timestamp': _format_appt_slot(appt),
                'url': reverse('appointment_detail', args=[appt.id]),
                'kind': 'consultation',
            })
        if consult_total > 0:
            groups.append({
                'key': 'action',
                'label': f"ACTION NEEDED ({consult_total})",
                'dot_color': 'amber',
                'count': consult_total,
                'items': consult_items,
                'overflow_text': f"+{consult_total - 5} more in Consultation Requests" if consult_total > 5 else '',
                'overflow_url': reverse('professor_requests') if consult_total > 5 else '',
            })

        unread_msgs_qs = (
            ConsultationMessage.objects.filter(
                appointment__professor=user,
                is_read=False,
            )
            .exclude(sender=user)
            .select_related('appointment', 'sender', 'appointment__student')
            .order_by('-created_at', '-id')
        )
        threads_by_appt = {}
        thread_order = []
        for msg in unread_msgs_qs:
            aid = msg.appointment_id
            if aid not in threads_by_appt:
                preview = _truncate_text(msg.body, 64)
                if not preview:
                    preview = f"Attachment: {msg.attachment_name}" if msg.attachment_name else 'New message'
                threads_by_appt[aid] = {
                    'title': msg.sender.display_identity,
                    'context': preview,
                    'ref_code': f"APT-{aid:05d}",
                    'count': 1,
                    'timestamp': _short_timesince(msg.created_at),
                    'url': reverse('professor_messages_thread', args=[aid]),
                    'kind': 'message',
                }
                thread_order.append(aid)
            else:
                threads_by_appt[aid]['count'] += 1

        msg_total = len(thread_order)
        msg_items = []
        for aid in thread_order[:5]:
            item = threads_by_appt[aid]
            item['badge'] = f"{item['count']} new"
            msg_items.append(item)
        if msg_total > 0:
            groups.append({
                'key': 'messages',
                'label': f"MESSAGES ({msg_total})",
                'dot_color': 'blue',
                'count': msg_total,
                'items': msg_items,
                'overflow_text': f"+{msg_total - 5} more in Student Messages" if msg_total > 5 else '',
                'overflow_url': reverse('professor_messages') if msg_total > 5 else '',
            })

        docs_qs = (
            DocumentRequest.objects.filter(
                signatory=user,
                status=DocumentRequest.Status.UNDER_REVIEW,
            )
            .select_related('student')
            .order_by('-created_at', '-id')
        )
        doc_total = docs_qs.count()
        doc_items = []
        for doc in docs_qs[:5]:
            section = getattr(doc.student, 'section', '') or ''
            student_label = doc.student.display_identity
            if section:
                student_label = f"{student_label} ({section})"
            doc_items.append({
                'title': 'Sign-off needed',
                'context': f"{doc.document_title} - {student_label}",
                'ref_code': doc.tracking_code,
                'badge': '',
                'timestamp': timezone.localtime(doc.created_at).strftime('%b %d') if doc.created_at else '',
                'url': f"{reverse('professor_documents')}?tab=pending",
                'kind': 'document',
            })
        if doc_total > 0:
            groups.append({
                'key': 'documents',
                'label': f"DOCUMENTS ({doc_total})",
                'dot_color': 'maroon',
                'count': doc_total,
                'items': doc_items,
                'overflow_text': f"+{doc_total - 5} more in Document Clearances" if doc_total > 5 else '',
                'overflow_url': f"{reverse('professor_documents')}?tab=pending" if doc_total > 5 else '',
            })

        total_count = consult_total + msg_total + doc_total
        footer_links = [
            {'label': 'Requests', 'url': reverse('professor_requests')},
            {'label': 'Messages', 'url': reverse('professor_messages')},
            {'label': 'Clearances', 'url': reverse('professor_documents')},
        ]

    elif role == User.Role.STUDENT:
        consult_qs = (
            Appointment.objects.filter(
                student=user,
                status=Appointment.Status.SUGGESTED,
            )
            .select_related('professor')
            .order_by('-created_at', '-id')
        )
        consult_total = consult_qs.count()
        consult_items = []
        for appt in consult_qs[:5]:
            topic = _truncate_text(appt.purpose, 44)
            prof_label = f"Prof. {appt.professor.display_identity}"
            context_text = f"{prof_label} - {topic}" if topic else prof_label
            consult_items.append({
                'title': 'Reschedule proposed',
                'context': context_text,
                'ref_code': f"APT-{appt.id:05d}",
                'badge': '',
                'timestamp': _format_appt_slot(appt),
                'url': reverse('appointment_detail', args=[appt.id]),
                'kind': 'consultation',
            })
        if consult_total > 0:
            groups.append({
                'key': 'action',
                'label': f"ACTION NEEDED ({consult_total})",
                'dot_color': 'amber',
                'count': consult_total,
                'items': consult_items,
                'overflow_text': f"+{consult_total - 5} more in My Appointments" if consult_total > 5 else '',
                'overflow_url': reverse('my_appointments') if consult_total > 5 else '',
            })

        unread_msgs_qs = (
            ConsultationMessage.objects.filter(
                appointment__student=user,
                is_read=False,
            )
            .exclude(sender=user)
            .select_related('appointment', 'sender', 'appointment__professor')
            .order_by('-created_at', '-id')
        )
        threads_by_appt = {}
        thread_order = []
        for msg in unread_msgs_qs:
            aid = msg.appointment_id
            if aid not in threads_by_appt:
                preview = _truncate_text(msg.body, 64)
                if not preview:
                    preview = f"Attachment: {msg.attachment_name}" if msg.attachment_name else 'New message'
                threads_by_appt[aid] = {
                    'title': f"Prof. {msg.sender.display_identity}",
                    'context': preview,
                    'ref_code': f"APT-{aid:05d}",
                    'count': 1,
                    'timestamp': _short_timesince(msg.created_at),
                    'url': reverse('consultation_chat_thread', args=[aid]),
                    'kind': 'message',
                }
                thread_order.append(aid)
            else:
                threads_by_appt[aid]['count'] += 1

        msg_total = len(thread_order)
        msg_items = []
        for aid in thread_order[:5]:
            item = threads_by_appt[aid]
            item['badge'] = f"{item['count']} new"
            msg_items.append(item)
        if msg_total > 0:
            groups.append({
                'key': 'messages',
                'label': f"MESSAGES ({msg_total})",
                'dot_color': 'blue',
                'count': msg_total,
                'items': msg_items,
                'overflow_text': f"+{msg_total - 5} more in Consultation Chat" if msg_total > 5 else '',
                'overflow_url': reverse('consultation_chat') if msg_total > 5 else '',
            })

        docs_qs = (
            DocumentRequest.objects.filter(
                student=user,
                status=DocumentRequest.Status.SIGNED,
            )
            .select_related('signatory')
            .order_by('-updated_at', '-id')
        )
        doc_total = docs_qs.count()
        doc_items = []
        for doc in docs_qs[:5]:
            doc_items.append({
                'title': 'Ready for pickup',
                'context': f"{doc.document_title} - {doc.signatory_name}",
                'ref_code': doc.tracking_code,
                'badge': '',
                'timestamp': timezone.localtime(doc.updated_at).strftime('%b %d') if doc.updated_at else '',
                'url': f"{reverse('document_requests')}?tab=signed",
                'kind': 'document',
            })
        if doc_total > 0:
            groups.append({
                'key': 'documents',
                'label': f"DOCUMENTS ({doc_total})",
                'dot_color': 'emerald',
                'count': doc_total,
                'items': doc_items,
                'overflow_text': f"+{doc_total - 5} more in Document Requests" if doc_total > 5 else '',
                'overflow_url': f"{reverse('document_requests')}?tab=signed" if doc_total > 5 else '',
            })

        total_count = consult_total + msg_total + doc_total
        footer_links = [
            {'label': 'Appointments', 'url': reverse('my_appointments')},
            {'label': 'Chat', 'url': reverse('consultation_chat')},
            {'label': 'Documents', 'url': reverse('document_requests')},
        ]
    else:
        total_count = 0
        footer_links = []

    badge_text = '99+' if total_count > 99 else (str(total_count) if total_count > 0 else '')
    return {
        'total_count': total_count,
        'badge_text': badge_text,
        'groups': groups,
        'footer_links': footer_links,
    }
