from datetime import date, time, timedelta, datetime
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from sinta.models import User, AvailabilitySlot, Appointment


class SintaRequirementsTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.professor = User.objects.create_user(
            username='prof_oak',
            password='password123',
            first_name='Samuel',
            last_name='Oak',
            role=User.Role.PROFESSOR,
        )
        self.student = User.objects.create_user(
            username='ash_ketchum',
            password='password123',
            first_name='Ash',
            last_name='Ketchum',
            role=User.Role.STUDENT,
            section='BSCS 1-1',
        )
        self.student2 = User.objects.create_user(
            username='gary_oak',
            password='password123',
            first_name='Gary',
            last_name='Oak',
            role=User.Role.STUDENT,
            section='BSCS 1-2',
        )
        self.slot = AvailabilitySlot.objects.create(
            professor=self.professor,
            date=date.today() + timedelta(days=2),
            start_time=time(13, 0),  # 1:00 PM
            end_time=time(17, 0),    # 5:00 PM
            location='Lab 101',
        )

    # 1. Student Section & Registration Tests
    def test_registration_with_section(self):
        response = self.client.post(reverse('register'), {
            'username': 'daniella_j',
            'first_name': 'Daniella',
            'last_name': 'Jarden',
            'section': 'BSCS 1-1',
            'email': 'daniella@university.edu',
            'password': 'password123',
        })
        self.assertEqual(response.status_code, 302)
        new_user = User.objects.get(username='daniella_j')
        self.assertEqual(new_user.section, 'BSCS 1-1')
        self.assertEqual(new_user.role, User.Role.STUDENT)
        self.assertEqual(new_user.display_name_with_section, 'Daniella Jarden (BSCS 1-1)')

    def test_registration_requires_section(self):
        response = self.client.post(reverse('register'), {
            'username': 'no_sec',
            'first_name': 'No',
            'last_name': 'Section',
            'section': '',
            'email': 'nosec@university.edu',
            'password': 'password123',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='no_sec').exists())

    def test_login_and_register_pages_content(self):
        # Register page
        res_reg = self.client.get(reverse('register'))
        self.assertEqual(res_reg.status_code, 200)
        self.assertContains(res_reg, 'Section')
        self.assertContains(res_reg, 'Student')

        # Login page
        res_login = self.client.get(reverse('login'))
        self.assertEqual(res_login.status_code, 200)
        self.assertContains(res_login, "Don't have an account? <a href=\"/register/\">Sign Up.</a>")

    # 2. Sub-Range Booking & Time Validation Tests
    def test_successful_subrange_booking(self):
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.post(reverse('book_appointment', args=[self.slot.id]), {
            'start_time': '13:30',
            'end_time': '14:30',
            'purpose': 'Thesis Consultation',
        })
        self.assertEqual(response.status_code, 302)
        appt = Appointment.objects.get(student=self.student, slot=self.slot)
        self.assertEqual(appt.start_time, time(13, 30))
        self.assertEqual(appt.end_time, time(14, 30))
        self.assertEqual(appt.status, Appointment.Status.PENDING)
        self.assertEqual(appt.location, 'Lab 101')
        self.assertEqual(appt.professor, self.professor)
        self.assertEqual(appt.date, self.slot.date)

    def test_booking_outside_slot_window_fails(self):
        self.client.login(username='ash_ketchum', password='password123')
        # Before slot start (12:00 < 13:00)
        response = self.client.post(reverse('book_appointment', args=[self.slot.id]), {
            'start_time': '12:00',
            'end_time': '14:00',
            'purpose': 'Invalid Time',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Appointment.objects.filter(student=self.student).count(), 0)

        # After slot end (18:00 > 17:00)
        response2 = self.client.post(reverse('book_appointment', args=[self.slot.id]), {
            'start_time': '16:00',
            'end_time': '18:00',
            'purpose': 'Invalid Time',
        })
        self.assertEqual(response2.status_code, 302)
        self.assertEqual(Appointment.objects.filter(student=self.student).count(), 0)

    def test_booking_start_time_after_end_time_fails(self):
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.post(reverse('book_appointment', args=[self.slot.id]), {
            'start_time': '15:00',
            'end_time': '14:00',
            'purpose': 'Backwards Time',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Appointment.objects.filter(student=self.student).count(), 0)

    def test_multiple_non_overlapping_bookings_allowed_on_same_slot(self):
        # Student 1 books 13:00 - 14:00
        Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(13, 0),
            end_time=time(14, 0),
            purpose='Session 1',
            status=Appointment.Status.APPROVED,
        )

        # Student 2 books 14:00 - 15:30 (adjacent, non-overlapping)
        self.client.login(username='gary_oak', password='password123')
        response = self.client.post(reverse('book_appointment', args=[self.slot.id]), {
            'start_time': '14:00',
            'end_time': '15:30',
            'purpose': 'Session 2',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.slot.appointments.count(), 2)

    def test_overlapping_booking_rejected(self):
        # Existing booking 14:00 - 15:30
        Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 30),
            purpose='Session 1',
            status=Appointment.Status.APPROVED,
        )

        self.client.login(username='gary_oak', password='password123')
        # Overlaps (15:00 - 16:00 overlaps 14:00 - 15:30)
        response = self.client.post(reverse('book_appointment', args=[self.slot.id]), {
            'start_time': '15:00',
            'end_time': '16:00',
            'purpose': 'Overlap attempt',
        })
        self.assertEqual(response.status_code, 302)
        # Gary's appointment should NOT be created
        self.assertFalse(Appointment.objects.filter(student=self.student2).exists())

    # 3. Counter-Suggestion & Location Tests
    def test_professor_suggest_counter_time_and_location(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(13, 30),
            end_time=time(14, 30),
            purpose='Consultation',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='prof_oak', password='password123')
        response = self.client.post(
            reverse('update_appointment_status', args=[appt.id, 'suggest']),
            {
                'start_time': '15:00',
                'end_time': '16:00',
                'location': 'Faculty Room 402',
            }
        )
        self.assertEqual(response.status_code, 302)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.SUGGESTED)
        self.assertEqual(appt.start_time, time(15, 0))
        self.assertEqual(appt.end_time, time(16, 0))
        self.assertEqual(appt.location, 'Faculty Room 402')

    def test_student_accepts_counter_suggestion(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(15, 0),
            end_time=time(16, 0),
            location='Online - MS Teams',
            purpose='Consultation',
            status=Appointment.Status.SUGGESTED,
        )

        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.post(reverse('respond_to_suggestion', args=[appt.id, 'accept']))
        self.assertEqual(response.status_code, 302)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.APPROVED)

    def test_student_declines_counter_suggestion(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(15, 0),
            end_time=time(16, 0),
            purpose='Consultation',
            status=Appointment.Status.SUGGESTED,
        )

        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.post(reverse('respond_to_suggestion', args=[appt.id, 'decline']))
        self.assertEqual(response.status_code, 302)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.DECLINED)

    def test_professor_approves_with_location(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(13, 0),
            end_time=time(14, 0),
            purpose='Consultation',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='prof_oak', password='password123')
        response = self.client.post(
            reverse('update_appointment_status', args=[appt.id, 'approve']),
            {'location': 'Conference Hall A'}
        )
        self.assertEqual(response.status_code, 302)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.APPROVED)
        self.assertEqual(appt.location, 'Conference Hall A')

    # 4. Live Status Badges & Dashboard Display
    def test_live_status_properties(self):
        now = timezone.localtime()
        today = now.date()

        # Slot in the future
        future_slot = AvailabilitySlot.objects.create(
            professor=self.professor,
            date=today + timedelta(days=5),
            start_time=time(9, 0),
            end_time=time(12, 0),
        )
        self.assertEqual(future_slot.live_status, 'Available')

        # Slot in the past
        past_slot = AvailabilitySlot.objects.create(
            professor=self.professor,
            date=today - timedelta(days=2),
            start_time=time(9, 0),
            end_time=time(12, 0),
        )
        self.assertEqual(past_slot.live_status, 'Finished')

    def test_professor_dashboard_displays_student_section(self):
        Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(13, 0),
            end_time=time(14, 0),
            purpose='Consultation on Pokemon Research',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='prof_oak', password='password123')
        response = self.client.get(reverse('professor_dashboard'))
        self.assertEqual(response.status_code, 200)
        # Verify Ash Ketchum (BSCS 1-1) is rendered
        self.assertContains(response, 'Ash Ketchum')
        self.assertContains(response, '(BSCS 1-1)')

    # 5. Proactive Custom Consultation Schedule Tests
    def test_custom_appointment_request_success(self):
        self.client.login(username='ash_ketchum', password='password123')
        future_date = date.today() + timedelta(days=7)
        response = self.client.post(reverse('request_custom_appointment'), {
            'professor_id': self.professor.id,
            'date': future_date.strftime('%Y-%m-%d'),
            'start_time': '10:00',
            'end_time': '11:00',
            'purpose': 'Custom Thesis Guidance',
        })
        self.assertEqual(response.status_code, 302)
        appt = Appointment.objects.get(student=self.student, date=future_date)
        self.assertIsNone(appt.slot)
        self.assertEqual(appt.professor, self.professor)
        self.assertEqual(appt.start_time, time(10, 0))
        self.assertEqual(appt.end_time, time(11, 0))
        self.assertEqual(appt.status, Appointment.Status.PENDING)
        self.assertEqual(appt.purpose, 'Custom Thesis Guidance')

    def test_custom_appointment_past_date_fails(self):
        self.client.login(username='ash_ketchum', password='password123')
        past_date = date.today() - timedelta(days=1)
        response = self.client.post(reverse('request_custom_appointment'), {
            'professor_id': self.professor.id,
            'date': past_date.strftime('%Y-%m-%d'),
            'start_time': '10:00',
            'end_time': '11:00',
            'purpose': 'Past Date Consultation',
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.filter(student=self.student, date=past_date).exists())

    def test_custom_appointment_invalid_time_range_fails(self):
        self.client.login(username='ash_ketchum', password='password123')
        future_date = date.today() + timedelta(days=7)
        response = self.client.post(reverse('request_custom_appointment'), {
            'professor_id': self.professor.id,
            'date': future_date.strftime('%Y-%m-%d'),
            'start_time': '11:00',
            'end_time': '10:00',
            'purpose': 'Inverted Time',
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.filter(student=self.student, date=future_date).exists())

    def test_custom_appointment_conflicts_with_existing_custom_appointment(self):
        target_date = date.today() + timedelta(days=5)
        # Ash has an existing custom appointment 09:00 - 10:30
        Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=target_date,
            start_time=time(9, 0),
            end_time=time(10, 30),
            purpose='Session 1',
            status=Appointment.Status.APPROVED,
        )

        self.client.login(username='gary_oak', password='password123')
        # Gary tries to book 10:00 - 11:00 (overlaps)
        response = self.client.post(reverse('request_custom_appointment'), {
            'professor_id': self.professor.id,
            'date': target_date.strftime('%Y-%m-%d'),
            'start_time': '10:00',
            'end_time': '11:00',
            'purpose': 'Session Overlap',
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.filter(student=self.student2, date=target_date).exists())

    def test_slot_booking_conflicts_with_custom_appointment(self):
        # A custom appointment exists on slot.date from 14:00 to 15:00
        Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            start_time=time(14, 0),
            end_time=time(15, 0),
            purpose='Custom Meeting',
            status=Appointment.Status.APPROVED,
        )

        self.client.login(username='gary_oak', password='password123')
        # Gary tries to book slot from 14:30 to 15:30 (overlaps)
        response = self.client.post(reverse('book_appointment', args=[self.slot.id]), {
            'start_time': '14:30',
            'end_time': '15:30',
            'purpose': 'Slot attempt colliding with custom',
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.filter(student=self.student2, slot=self.slot).exists())

    def test_custom_appointment_conflicts_with_slot_booking(self):
        # A slot booking exists on slot.date from 14:00 to 15:00
        Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 0),
            purpose='Slot Meeting',
            status=Appointment.Status.APPROVED,
        )

        self.client.login(username='gary_oak', password='password123')
        # Gary tries to request custom appointment from 13:30 to 14:30 (overlaps)
        response = self.client.post(reverse('request_custom_appointment'), {
            'professor_id': self.professor.id,
            'date': self.slot.date.strftime('%Y-%m-%d'),
            'start_time': '13:30',
            'end_time': '14:30',
            'purpose': 'Custom attempt colliding with slot',
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.filter(student=self.student2, date=self.slot.date).exists())

    def test_professor_dashboard_displays_custom_request_badge(self):
        target_date = date.today() + timedelta(days=6)
        Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=target_date,
            start_time=time(10, 0),
            end_time=time(11, 0),
            purpose='Urgent project inquiry',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='prof_oak', password='password123')
        response = self.client.get(reverse('professor_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Custom Request')
        self.assertContains(response, 'Urgent project inquiry')

    def test_professor_approves_custom_request_with_location(self):
        target_date = date.today() + timedelta(days=6)
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=target_date,
            start_time=time(10, 0),
            end_time=time(11, 0),
            purpose='Thesis inquiry',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='prof_oak', password='password123')
        response = self.client.post(
            reverse('update_appointment_status', args=[appt.id, 'approve']),
            {'location': 'Room 501'}
        )
        self.assertEqual(response.status_code, 302)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.APPROVED)
        self.assertEqual(appt.location, 'Room 501')
