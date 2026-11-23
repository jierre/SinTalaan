from datetime import date, time, timedelta, datetime
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from sinta.models import User, AvailabilitySlot, Appointment


class SintaConsultationSystemTests(TestCase):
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
        self.future_date = timezone.localdate() + timedelta(days=3)
        self.slot = AvailabilitySlot.objects.create(
            professor=self.professor,
            date=self.future_date,
            start_time=time(13, 0),  # 1:00 PM
            end_time=time(17, 0),    # 5:00 PM
            location='Lab 101',
        )

    # --- 1. MODELS & PROPERTIES TESTS ---

    def test_user_display_identity(self):
        self.assertEqual(self.student.display_identity, 'Ash Ketchum (BSCS 1-1)')
        self.assertEqual(self.student.display_name_with_section, 'Ash Ketchum (BSCS 1-1)')
        self.assertEqual(self.professor.display_identity, 'Samuel Oak')

    def test_availability_slot_live_status(self):
        now = timezone.localtime()
        # Future slot
        self.assertEqual(self.slot.live_status, 'Available')

        # Past slot
        past_slot = AvailabilitySlot.objects.create(
            professor=self.professor,
            date=now.date() - timedelta(days=2),
            start_time=time(9, 0),
            end_time=time(11, 0),
        )
        self.assertEqual(past_slot.live_status, 'Finished')

    def test_appointment_request_type_and_live_state(self):
        # Linked to slot
        slot_appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(13, 30),
            end_time=time(14, 30),
            purpose='Review lab results',
            status=Appointment.Status.APPROVED,
        )
        self.assertEqual(slot_appt.request_type, 'Posted Slot')
        self.assertIsNone(slot_appt.live_session_state)  # Upcoming in future

        # Custom request (slot=None)
        custom_appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.future_date + timedelta(days=1),
            start_time=time(10, 0),
            end_time=time(11, 0),
            purpose='Career guidance',
            status=Appointment.Status.PENDING,
        )
        self.assertEqual(custom_appt.request_type, 'Custom Request')

        # Finished appointment (past date)
        past_appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=timezone.localdate() - timedelta(days=1),
            start_time=time(10, 0),
            end_time=time(11, 0),
            purpose='Past session',
            status=Appointment.Status.APPROVED,
        )
        self.assertEqual(past_appt.live_session_state, 'Finished')

    # --- 2. AUTHENTICATION & REGISTRATION TESTS ---

    def test_registration_with_section_and_hardcoded_student_role(self):
        response = self.client.post(reverse('register'), {
            'username': 'brock_pewter',
            'first_name': 'Brock',
            'last_name': 'Harrison',
            'section': 'BSCS 2-1',
            'email': 'brock@pewter.edu',
            'password': 'password123',
        })
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username='brock_pewter')
        self.assertEqual(user.section, 'BSCS 2-1')
        self.assertEqual(user.role, User.Role.STUDENT)
        self.assertEqual(user.display_identity, 'Brock Harrison (BSCS 2-1)')

    def test_registration_requires_section(self):
        response = self.client.post(reverse('register'), {
            'username': 'misty_water',
            'first_name': 'Misty',
            'last_name': 'Waterflower',
            'section': '',
            'email': 'misty@cerulean.edu',
            'password': 'password123',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='misty_water').exists())

    def test_auth_pages_labels(self):
        reg_resp = self.client.get(reverse('register'))
        self.assertEqual(reg_resp.status_code, 200)
        self.assertContains(reg_resp, 'Student')
        self.assertContains(reg_resp, 'Section')

        login_resp = self.client.get(reverse('login'))
        self.assertEqual(login_resp.status_code, 200)
        self.assertContains(login_resp, "Don't have an account? <a href=\"/register/\">Sign Up.</a>")

    # --- 3. UNIFIED BOOKING & CUSTOM REQUEST HANDLER TESTS ---

    def test_unified_booking_enclosed_in_slot(self):
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.post(reverse('student_book'), {
            'professor_id': self.professor.id,
            'date': self.slot.date.strftime('%Y-%m-%d'),
            'start_time': '14:00',
            'end_time': '15:00',
            'purpose': 'Discuss Research Proposal',
        })
        self.assertEqual(response.status_code, 302)
        appt = Appointment.objects.get(student=self.student, purpose='Discuss Research Proposal')
        self.assertEqual(appt.slot, self.slot)
        self.assertEqual(appt.location, 'Lab 101')  # Inherited default location
        self.assertEqual(appt.request_type, 'Posted Slot')
        self.assertEqual(appt.status, Appointment.Status.PENDING)

    def test_unified_booking_outside_slot_creates_custom_request(self):
        self.client.login(username='ash_ketchum', password='password123')
        # Time outside posted slot window (09:00 - 10:00 vs 13:00 - 17:00)
        response = self.client.post(reverse('student_book'), {
            'professor_id': self.professor.id,
            'date': self.slot.date.strftime('%Y-%m-%d'),
            'start_time': '09:00',
            'end_time': '10:00',
            'purpose': 'Morning Custom Request',
        })
        self.assertEqual(response.status_code, 302)
        appt = Appointment.objects.get(student=self.student, purpose='Morning Custom Request')
        self.assertIsNone(appt.slot)
        self.assertEqual(appt.request_type, 'Custom Request')
        self.assertEqual(appt.status, Appointment.Status.PENDING)

    def test_booking_rejects_overlapping_timeframes(self):
        # Existing booking 14:00 - 15:30
        Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 30),
            purpose='Existing Consultation',
            status=Appointment.Status.APPROVED,
        )

        self.client.login(username='gary_oak', password='password123')
        # Overlapping request: 15:00 - 16:00
        response = self.client.post(reverse('student_book'), {
            'professor_id': self.professor.id,
            'date': self.slot.date.strftime('%Y-%m-%d'),
            'start_time': '15:00',
            'end_time': '16:00',
            'purpose': 'Overlap attempt',
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.filter(student=self.student2).exists())

    def test_booking_validates_start_before_end(self):
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.post(reverse('student_book'), {
            'professor_id': self.professor.id,
            'date': self.slot.date.strftime('%Y-%m-%d'),
            'start_time': '15:00',
            'end_time': '14:00',
            'purpose': 'Inverted time',
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.filter(student=self.student).exists())

    def test_booking_validates_future_date(self):
        self.client.login(username='ash_ketchum', password='password123')
        past_date = timezone.localdate() - timedelta(days=1)
        response = self.client.post(reverse('student_book'), {
            'professor_id': self.professor.id,
            'date': past_date.strftime('%Y-%m-%d'),
            'start_time': '14:00',
            'end_time': '15:00',
            'purpose': 'Past date request',
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.filter(student=self.student, date=past_date).exists())

    # --- 4. PROFESSOR ACTIONS TESTS ---

    def test_professor_approve_with_custom_location(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            start_time=time(13, 0),
            end_time=time(14, 0),
            purpose='Approve test',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='prof_oak', password='password123')
        response = self.client.post(
            reverse('update_appointment_status', args=[appt.id, 'approve']),
            {'location': 'Room 304 - Chemistry Wing'}
        )
        self.assertEqual(response.status_code, 302)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.APPROVED)
        self.assertEqual(appt.location, 'Room 304 - Chemistry Wing')

    def test_professor_suggest_new_timeframe(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            start_time=time(13, 0),
            end_time=time(14, 0),
            purpose='Suggest test',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='prof_oak', password='password123')
        response = self.client.post(
            reverse('update_appointment_status', args=[appt.id, 'suggest']),
            {
                'start_time': '16:00',
                'end_time': '17:00',
                'location': 'Virtual MS Teams',
            }
        )
        self.assertEqual(response.status_code, 302)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.SUGGESTED)
        self.assertEqual(appt.start_time, time(16, 0))
        self.assertEqual(appt.end_time, time(17, 0))
        self.assertEqual(appt.location, 'Virtual MS Teams')

    def test_professor_suggest_rejects_conflicting_time(self):
        # Active approved booking at 15:00 - 16:00
        Appointment.objects.create(
            student=self.student2,
            professor=self.professor,
            date=self.slot.date,
            start_time=time(15, 0),
            end_time=time(16, 0),
            purpose='Gary meeting',
            status=Appointment.Status.APPROVED,
        )

        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            start_time=time(13, 0),
            end_time=time(14, 0),
            purpose='Ash meeting',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='prof_oak', password='password123')
        # Professor suggests 15:30 - 16:30 (overlaps with Gary)
        response = self.client.post(
            reverse('update_appointment_status', args=[appt.id, 'suggest']),
            {
                'start_time': '15:30',
                'end_time': '16:30',
                'location': 'Virtual',
            }
        )
        self.assertEqual(response.status_code, 302)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.PENDING)

    def test_professor_decline_appointment(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            start_time=time(13, 0),
            end_time=time(14, 0),
            purpose='Decline test',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='prof_oak', password='password123')
        response = self.client.post(reverse('update_appointment_status', args=[appt.id, 'decline']))
        self.assertEqual(response.status_code, 302)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.DECLINED)

    # --- 5. STUDENT ACTIONS TESTS ---

    def test_student_accepts_counter_suggestion(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            start_time=time(16, 0),
            end_time=time(17, 0),
            location='Room 101',
            purpose='Suggest accept',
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
            start_time=time(16, 0),
            end_time=time(17, 0),
            purpose='Suggest decline',
            status=Appointment.Status.SUGGESTED,
        )

        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.post(reverse('respond_to_suggestion', args=[appt.id, 'decline']))
        self.assertEqual(response.status_code, 302)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.DECLINED)

    def test_student_cancels_appointment(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            start_time=time(13, 0),
            end_time=time(14, 0),
            purpose='Cancel test',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.post(reverse('cancel_appointment', args=[appt.id]), follow=True)
        self.assertEqual(response.status_code, 200)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.CANCELLED)

    def test_student_cancels_custom_appointment_renders_history(self):
        # Custom appointment without slot (slot=None) and empty location
        custom_appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.future_date + timedelta(days=2),
            slot=None,
            start_time=time(10, 0),
            end_time=time(11, 0),
            location='',
            purpose='Custom cancel test',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='ash_ketchum', password='password123')
        # Cancelling should redirect to student_dashboard and render history without VariableDoesNotExist
        response = self.client.post(reverse('cancel_appointment', args=[custom_appt.id]), follow=True)
        self.assertEqual(response.status_code, 200)
        custom_appt.refresh_from_db()
        self.assertEqual(custom_appt.status, Appointment.Status.CANCELLED)
        self.assertContains(response, 'Consultation cancelled.')
        self.assertContains(response, 'Consultation History')

    # --- 6. PROFESSOR AVAILABILITY MANAGEMENT TESTS ---

    def test_professor_posts_availability_slot(self):
        self.client.login(username='prof_oak', password='password123')
        target_date = timezone.localdate() + timedelta(days=5)
        response = self.client.post(reverse('professor_availability'), {
            'date': target_date.strftime('%Y-%m-%d'),
            'start_time': '09:00',
            'end_time': '12:00',
            'location': 'Faculty Lounge 200',
        })
        self.assertEqual(response.status_code, 302)
        slot = AvailabilitySlot.objects.get(date=target_date, start_time=time(9, 0))
        self.assertEqual(slot.location, 'Faculty Lounge 200')
        self.assertEqual(slot.professor, self.professor)

    def test_delete_slot_prevented_when_active_appointment_linked(self):
        # Link active pending appointment to self.slot
        Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(13, 0),
            end_time=time(14, 0),
            purpose='Active consultation',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='prof_oak', password='password123')
        response = self.client.post(reverse('delete_slot', args=[self.slot.id]))
        self.assertEqual(response.status_code, 302)
        # Slot must still exist
        self.assertTrue(AvailabilitySlot.objects.filter(id=self.slot.id).exists())

    def test_delete_slot_succeeds_when_no_active_appointment(self):
        new_slot = AvailabilitySlot.objects.create(
            professor=self.professor,
            date=timezone.localdate() + timedelta(days=6),
            start_time=time(10, 0),
            end_time=time(11, 0),
        )

        self.client.login(username='prof_oak', password='password123')
        response = self.client.post(reverse('delete_slot', args=[new_slot.id]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(AvailabilitySlot.objects.filter(id=new_slot.id).exists())

    # --- 7. MULTI-TAB ARCHITECTURE & ROLE CHECKS ---

    def test_student_cannot_access_professor_routes(self):
        self.client.login(username='ash_ketchum', password='password123')
        for route_name in ['professor_dashboard', 'professor_availability', 'professor_calendar']:
            response = self.client.get(reverse(route_name))
            self.assertEqual(response.status_code, 403)

    def test_professor_cannot_access_student_routes(self):
        self.client.login(username='prof_oak', password='password123')
        for route_name in ['student_dashboard', 'student_book']:
            response = self.client.get(reverse(route_name))
            self.assertEqual(response.status_code, 403)

    def test_student_dashboard_renders_subnav_and_identity(self):
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.get(reverse('student_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'My Appointments')
        self.assertContains(response, 'Book Consultation')
        self.assertContains(response, 'Ash Ketchum (BSCS 1-1)')

    def test_professor_dashboard_renders_subnav_and_identity(self):
        self.client.login(username='prof_oak', password='password123')
        response = self.client.get(reverse('professor_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Booking Requests')
        self.assertContains(response, 'My Availability')
        self.assertContains(response, 'Calendar')
        self.assertContains(response, 'Samuel Oak')

    # --- 8. STUDENT CALENDAR PRIVACY TESTS ---

    def test_student_calendar_protects_peer_privacy(self):
        # Gary Oak has a private appointment with Samuel Oak
        Appointment.objects.create(
            student=self.student2,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 0),
            purpose='Confidential Personal Issues',
            status=Appointment.Status.APPROVED,
        )

        # Ash views the booking calendar for Samuel Oak
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.get(f"{reverse('student_book')}?professor={self.professor.id}")
        self.assertEqual(response.status_code, 200)

        # Confirm gray "Busy" block is present in JavaScript payload
        self.assertContains(response, "title: 'Busy'")

        # Confirm Gary's name, section, and confidential purpose are NOT exposed
        self.assertNotContains(response, 'Gary Oak')
        self.assertNotContains(response, 'BSCS 1-2')
        self.assertNotContains(response, 'Confidential Personal Issues')

    # --- 9. PROFESSOR CALENDAR TESTS ---

    def test_professor_calendar_displays_details_to_professor(self):
        Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 0),
            location='Room 202',
            purpose='Senior Thesis Defense Prep',
            status=Appointment.Status.APPROVED,
        )

        self.client.login(username='prof_oak', password='password123')
        response = self.client.get(reverse('professor_calendar'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ash Ketchum')
        self.assertContains(response, 'BSCS')
        self.assertContains(response, 'Senior Thesis Defense Prep')
        self.assertContains(response, 'Room 202')
