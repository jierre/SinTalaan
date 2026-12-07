from datetime import date, time, timedelta, datetime
import io
import json
from contextlib import redirect_stdout
from unittest.mock import patch, MagicMock
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone
from sinta.models import User, AvailabilitySlot, Appointment, Department, PendingRegistration


class SintaConsultationSystemTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.cs_dept = Department.objects.get(name='Computer Science')
        self.professor = User.objects.create_user(
            username='prof_oak',
            university_id='EMP-2005-0891',
            email='oak@pup.edu.ph',
            password='password123',
            first_name='Samuel',
            last_name='Oak',
            role=User.Role.PROFESSOR,
            department=self.cs_dept,
        )
        self.student = User.objects.create_user(
            username='ash_ketchum',
            university_id='2026-00001-MN-0',
            email='ash@iskolarngbayan.pup.edu.ph',
            password='password123',
            first_name='Ash',
            last_name='Ketchum',
            role=User.Role.STUDENT,
            section='BSCS 1-1',
        )
        self.student2 = User.objects.create_user(
            username='gary_oak',
            university_id='2026-00002-MN-0',
            email='gary@iskolarngbayan.pup.edu.ph',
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

    def test_seeded_departments_and_ordering(self):
        expected_depts = [
            'Accountancy and Finance',
            'Arts and Letters',
            'Computer Science',
            'Education',
            'Engineering',
            'Information Technology',
            'Mathematics',
            'Science',
        ]
        dept_names = list(Department.objects.values_list('name', flat=True))
        self.assertEqual(dept_names, expected_depts)
        self.assertEqual(self.professor.department.name, 'Computer Science')
        self.assertIn(self.professor, self.cs_dept.professors.all())

    def test_registration_with_section_and_hardcoded_student_role(self):
        with patch('sinta.views.secrets.randbelow', return_value=424242):
            buf = io.StringIO()
            with redirect_stdout(buf):
                response = self.client.post(reverse('register'), {
                    'username': 'brock_pewter',
                    'university_id': '2026-00003-MN-0',
                    'first_name': 'Brock',
                    'last_name': 'Harrison',
                    'section': 'BSCS 2-1',
                    'email': 'brock@pewter.edu',
                    'password': 'password123',
                })
        self.assertRedirects(response, reverse('verify_email'))
        self.assertIn('424242', buf.getvalue())
        self.assertIn('brock@pewter.edu', buf.getvalue())
        self.assertFalse(User.objects.filter(username='brock_pewter').exists())

        pending = PendingRegistration.objects.get(email='brock@pewter.edu')
        self.assertTrue(pending.verify_otp('424242'))
        self.assertFalse(pending.verify_otp('000000'))
        self.assertFalse(pending.is_expired())

        verify_resp = self.client.post(reverse('verify_email'), {
            'action': 'verify',
            'code': '424242',
        })
        self.assertRedirects(verify_resp, reverse('student_dashboard'))

        user = User.objects.get(username='brock_pewter')
        self.assertEqual(user.section, 'BSCS 2-1')
        self.assertEqual(user.role, User.Role.STUDENT)
        self.assertEqual(user.university_id, '2026-00003-MN-0')
        self.assertEqual(user.display_identity, 'Brock Harrison (BSCS 2-1)')
        self.assertTrue(user.check_password('password123'))
        self.assertFalse(PendingRegistration.objects.filter(email='brock@pewter.edu').exists())
        self.assertNotIn('pending_reg_email', self.client.session)

    def test_registration_rejects_duplicate_email(self):
        response = self.client.post(reverse('register'), {
            'username': 'ash_clone2',
            'university_id': '2026-00099-MN-0',
            'first_name': 'Ash',
            'last_name': 'Clone',
            'section': 'BSCS 1-1',
            'email': 'ASH@ISKOLARNGBAYAN.PUP.EDU.PH',
            'password': 'password123',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'University Email already registered.')
        self.assertFalse(PendingRegistration.objects.exists())

    def test_verify_email_requires_session_and_pending_row(self):
        response = self.client.get(reverse('verify_email'))
        self.assertRedirects(response, reverse('register'))

    def test_verify_email_attempts_limit_and_expiry(self):
        with patch('sinta.views.secrets.randbelow', return_value=123456):
            self.client.post(reverse('register'), {
                'username': 'misty_otp',
                'university_id': '2026-00005-MN-0',
                'first_name': 'Misty',
                'last_name': 'Waterflower',
                'section': 'BSCS 1-1',
                'email': 'misty@cerulean.edu',
                'password': 'password123',
            })

        for idx in range(4):
            resp = self.client.post(reverse('verify_email'), {'action': 'verify', 'code': '999999'})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(PendingRegistration.objects.get(email='misty@cerulean.edu').attempts, idx + 1)

        # 5th failed attempt deletes PendingRegistration and redirects to register
        resp = self.client.post(reverse('verify_email'), {'action': 'verify', 'code': '999999'})
        self.assertRedirects(resp, reverse('register'))
        self.assertFalse(PendingRegistration.objects.filter(email='misty@cerulean.edu').exists())

        # Expired pending registration test
        with patch('sinta.views.secrets.randbelow', return_value=654321):
            self.client.post(reverse('register'), {
                'username': 'misty_otp',
                'university_id': '2026-00005-MN-0',
                'first_name': 'Misty',
                'last_name': 'Waterflower',
                'section': 'BSCS 1-1',
                'email': 'misty@cerulean.edu',
                'password': 'password123',
            })
        pending = PendingRegistration.objects.get(email='misty@cerulean.edu')
        pending.expires_at = timezone.now() - timedelta(minutes=1)
        pending.save()

        resp = self.client.post(reverse('verify_email'), {'action': 'verify', 'code': '654321'})
        self.assertRedirects(resp, reverse('register'))
        self.assertFalse(PendingRegistration.objects.filter(email='misty@cerulean.edu').exists())

    def test_verify_email_resend_cooldown_and_brevo_api_call(self):
        with override_settings(BREVO_API_KEY='test-key', BREVO_SENDER_EMAIL='noreply@pup.edu.ph', BREVO_SENDER_NAME='SinTalaan'):
            mock_resp = MagicMock()
            mock_resp.__enter__.return_value.read.return_value = b'{"messageId":"1"}'
            with patch('sinta.emails.urllib.request.urlopen', return_value=mock_resp) as mock_urlopen:
                with patch('sinta.views.secrets.randbelow', return_value=111222):
                    resp = self.client.post(reverse('register'), {
                        'username': 'tracey_s',
                        'university_id': '2026-00006-MN-0',
                        'first_name': 'Tracey',
                        'last_name': 'Sketchit',
                        'section': 'BSCS 1-1',
                        'email': 'tracey@orange.edu',
                        'password': 'password123',
                    })
                self.assertRedirects(resp, reverse('verify_email'))
                self.assertEqual(mock_urlopen.call_count, 1)
                req_obj = mock_urlopen.call_args[0][0]
                self.assertEqual(req_obj.full_url, 'https://api.brevo.com/v3/smtp/email')
                self.assertEqual(req_obj.get_header('Api-key'), 'test-key')
                body = json.loads(req_obj.data.decode('utf-8'))
                self.assertIn('111222', body['textContent'])
                self.assertIn('111222', body['htmlContent'])

                # Immediate resend blocked by 60s cooldown
                cooldown_resp = self.client.post(reverse('verify_email'), {'action': 'resend'})
                self.assertEqual(cooldown_resp.status_code, 200)
                self.assertEqual(mock_urlopen.call_count, 1)

                # Simulate cooldown elapsed
                pending = PendingRegistration.objects.get(email='tracey@orange.edu')
                pending.last_sent_at = timezone.now() - timedelta(seconds=61)
                pending.attempts = 3
                pending.save()

                with patch('sinta.views.secrets.randbelow', return_value=333444):
                    resend_resp = self.client.post(reverse('verify_email'), {'action': 'resend'})
                self.assertRedirects(resend_resp, reverse('verify_email'))
                self.assertEqual(mock_urlopen.call_count, 2)
                pending.refresh_from_db()
                self.assertEqual(pending.attempts, 0)
                self.assertTrue(pending.verify_otp('333444'))

    def test_registration_requires_section(self):
        response = self.client.post(reverse('register'), {
            'username': 'misty_water',
            'university_id': '2026-00004-MN-0',
            'first_name': 'Misty',
            'last_name': 'Waterflower',
            'section': '',
            'email': 'misty@cerulean.edu',
            'password': 'password123',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='misty_water').exists())

    def test_registration_requires_university_id(self):
        response = self.client.post(reverse('register'), {
            'username': 'misty_water',
            'university_id': '',
            'first_name': 'Misty',
            'last_name': 'Waterflower',
            'section': 'BSCS 1-1',
            'email': 'misty@cerulean.edu',
            'password': 'password123',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'PUP Student Number is required.')
        self.assertFalse(User.objects.filter(username='misty_water').exists())

    def test_registration_rejects_duplicate_university_id(self):
        response = self.client.post(reverse('register'), {
            'username': 'ash_clone',
            'university_id': '2026-00001-MN-0',  # already taken by ash
            'first_name': 'Ash',
            'last_name': 'Duplicate',
            'section': 'BSCS 1-1',
            'email': 'clone@pup.edu.ph',
            'password': 'password123',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'PUP Student Number already registered.')
        self.assertFalse(User.objects.filter(username='ash_clone').exists())

    def test_auth_pages_labels(self):
        reg_resp = self.client.get(reverse('register'))
        self.assertEqual(reg_resp.status_code, 200)
        self.assertContains(reg_resp, 'Student')
        self.assertContains(reg_resp, 'Section')
        self.assertContains(reg_resp, 'PUP Student Number')
        self.assertContains(reg_resp, '2026-00000-MN-0')

        login_resp = self.client.get(reverse('login'))
        self.assertEqual(login_resp.status_code, 200)
        self.assertContains(login_resp, 'Sign In')
        self.assertContains(login_resp, 'Student')
        self.assertContains(login_resp, 'Faculty')
        self.assertContains(login_resp, 'PUP Student Number / Email')
        self.assertContains(login_resp, '2026-00000-MN-0')
        self.assertContains(login_resp, 'EMP-2005-0891')
        self.assertContains(login_resp, 'Forgot password?')
        self.assertContains(login_resp, 'SIGN IN')
        self.assertContains(login_resp, 'New to SinTalaan?')
        self.assertContains(login_resp, 'PUP ICTO Support')

    def test_login_by_student_number_success(self):
        # Case-insensitive university_id lookup
        response = self.client.post(reverse('login'), {
            'username': '2026-00001-mn-0',
            'password': 'password123',
            'login_role': 'STUDENT',
        })
        self.assertRedirects(response, reverse('student_dashboard'))

    def test_login_by_email_success(self):
        # Case-insensitive email lookup
        response = self.client.post(reverse('login'), {
            'username': 'ASH@ISKOLARNGBAYAN.PUP.EDU.PH',
            'password': 'password123',
            'login_role': 'STUDENT',
        })
        self.assertRedirects(response, reverse('student_dashboard'))

    def test_login_by_faculty_id_success(self):
        # Faculty login with EMP ID
        response = self.client.post(reverse('login'), {
            'username': 'emp-2005-0891',
            'password': 'password123',
            'login_role': 'PROFESSOR',
        })
        self.assertRedirects(response, reverse('professor_dashboard'))

    def test_login_role_mismatch_student_in_faculty_tab_rejected(self):
        # Student credentials submitted with login_role=PROFESSOR
        response = self.client.post(reverse('login'), {
            'username': 'ash_ketchum',
            'password': 'password123',
            'login_role': 'PROFESSOR',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Role mismatch: This account is registered as Student.')

    def test_login_role_mismatch_faculty_in_student_tab_rejected(self):
        # Faculty credentials submitted with login_role=STUDENT
        response = self.client.post(reverse('login'), {
            'username': 'prof_oak',
            'password': 'password123',
            'login_role': 'STUDENT',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Role mismatch: This account is registered as Faculty.')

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
        self.assertContains(response, 'has been cancelled.')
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

    # --- 10. STUDENT BOOK DIRECTORY TESTS ---

    def test_student_book_directory_context_and_rendering(self):
        dept = self.cs_dept

        # Inactive professor should not be listed
        inactive_prof = User.objects.create_user(
            username='inactive_prof',
            password='password123',
            role=User.Role.PROFESSOR,
            first_name='Ghost',
            last_name='Professor',
            is_active=False,
        )

        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.get(reverse('student_book'))
        self.assertEqual(response.status_code, 200)

        # Context assertions
        self.assertIn('professors', response.context)
        self.assertIn('departments', response.context)
        self.assertIsNone(response.context['selected_professor'])
        self.assertIn(dept, response.context['departments'])

        prof_list = response.context['professors']
        self.assertTrue(any(p.id == self.professor.id for p in prof_list))
        self.assertFalse(any(p.id == inactive_prof.id for p in prof_list))

        prof_in_ctx = next(p for p in prof_list if p.id == self.professor.id)
        self.assertIsNotNone(prof_in_ctx.next_available)
        self.assertEqual(prof_in_ctx.next_available.id, self.slot.id)

        # HTML markup assertions
        self.assertContains(response, 'Find your professor')
        self.assertContains(response, 'Choose a professor and book an available office-hour slot.')
        self.assertContains(response, 'View all')
        self.assertContains(response, 'Search by name or department')
        self.assertContains(response, 'All departments')
        self.assertContains(response, 'Computer Science')
        self.assertContains(response, 'data-name="Samuel Oak"')
        self.assertContains(response, 'data-department="Computer Science"')
        self.assertContains(response, 'NEXT AVAILABLE')
        self.assertContains(response, 'View availability')
        self.assertContains(response, f'?professor={self.professor.id}#booking-workspace')
        self.assertContains(response, 'id="booking-workspace"')
        self.assertContains(response, 'id="directory_empty_state"')

    def test_student_book_directory_selected_professor_highlight(self):
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.get(f"{reverse('student_book')}?professor={self.professor.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_professor'].id, self.professor.id)
        self.assertContains(response, 'is-selected')

    # --- 11. DEDICATED APPOINTMENT DETAIL & COMPACT TABLES TESTS ---

    def test_appointment_detail_login_required(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 0),
            purpose='Project Consultation',
            status=Appointment.Status.PENDING,
        )
        response = self.client.get(reverse('appointment_detail', args=[appt.id]))
        self.assertNotEqual(response.status_code, 200)
        self.assertRedirects(response, f"{reverse('login')}?next={reverse('appointment_detail', args=[appt.id])}")

    def test_appointment_detail_student_access_and_rendering(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 0),
            location='Room 304',
            purpose='Reviewing Algorithm Proofs',
            status=Appointment.Status.PENDING,
        )
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.get(reverse('appointment_detail', args=[appt.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'CONSULTATION RECORD')
        self.assertContains(response, 'Back to My Appointments')
        self.assertContains(response, 'Prof. Samuel Oak')
        self.assertContains(response, 'Reviewing Algorithm Proofs')
        self.assertContains(response, 'Room 304')
        self.assertContains(response, 'Cancel Request')

    def test_appointment_detail_professor_access_and_rendering(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 0),
            purpose='Thesis Consultation',
            status=Appointment.Status.PENDING,
        )
        self.client.login(username='prof_oak', password='password123')
        response = self.client.get(reverse('appointment_detail', args=[appt.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'CONSULTATION RECORD')
        self.assertContains(response, 'Back to Booking Requests')
        self.assertContains(response, 'Ash Ketchum')
        self.assertContains(response, 'Thesis Consultation')
        self.assertContains(response, 'Approve &amp; Set Location')
        self.assertContains(response, 'Counter-Suggest Schedule')
        self.assertContains(response, 'Decline')

    def test_appointment_detail_idor_protection(self):
        # Appointment between Ash and Prof. Oak
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 0),
            purpose='Confidential Meeting',
            status=Appointment.Status.PENDING,
        )
        # Gary Oak tries to view Ash's consultation
        self.client.login(username='gary_oak', password='password123')
        response = self.client.get(reverse('appointment_detail', args=[appt.id]))
        self.assertEqual(response.status_code, 404)

    def test_appointment_detail_safe_next_redirect_on_student_actions(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 0),
            purpose='Counter Time Discussion',
            status=Appointment.Status.SUGGESTED,
        )
        self.client.login(username='ash_ketchum', password='password123')
        detail_url = reverse('appointment_detail', args=[appt.id])

        # Accept suggestion with safe next redirect
        response = self.client.post(
            reverse('respond_to_suggestion', args=[appt.id, 'accept']),
            {'next': detail_url}
        )
        self.assertRedirects(response, detail_url)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.APPROVED)

        # Cancel appointment with safe next redirect
        response = self.client.post(
            reverse('cancel_appointment', args=[appt.id]),
            {'next': detail_url}
        )
        self.assertRedirects(response, detail_url)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.CANCELLED)

    def test_appointment_detail_safe_next_redirect_on_professor_actions(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 0),
            purpose='Research Project',
            status=Appointment.Status.PENDING,
        )
        self.client.login(username='prof_oak', password='password123')
        detail_url = reverse('appointment_detail', args=[appt.id])

        # Approve with safe next redirect
        response = self.client.post(
            reverse('update_appointment_status', args=[appt.id, 'approve']),
            {'location': 'Room 101', 'next': detail_url}
        )
        self.assertRedirects(response, detail_url)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.APPROVED)
        self.assertEqual(appt.location, 'Room 101')

        # Cancel by professor with safe next redirect
        response = self.client.post(
            reverse('update_appointment_status', args=[appt.id, 'cancel']),
            {'next': detail_url}
        )
        self.assertRedirects(response, detail_url)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.CANCELLED)

    def test_unsafe_next_redirect_falls_back_to_dashboard(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 0),
            purpose='Unsafe Redirect Test',
            status=Appointment.Status.PENDING,
        )
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.post(
            reverse('cancel_appointment', args=[appt.id]),
            {'next': 'https://evil.com/phishing'}
        )
        self.assertRedirects(response, reverse('student_dashboard'))

    def test_compact_dashboard_tables_render_view_links_and_data_href(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(14, 0),
            end_time=time(15, 0),
            location='Lab A',
            purpose='Super Sensitive Secret Purpose',
            status=Appointment.Status.PENDING,
        )
        detail_url = reverse('appointment_detail', args=[appt.id])

        # Student dashboard check
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.get(reverse('student_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'data-href="{detail_url}"')
        self.assertContains(response, f'href="{detail_url}"')
        self.assertNotContains(response, 'Super Sensitive Secret Purpose')

        # Professor dashboard check
        self.client.login(username='prof_oak', password='password123')
        response = self.client.get(reverse('professor_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'data-href="{detail_url}"')
        self.assertContains(response, f'href="{detail_url}"')
        self.assertNotContains(response, 'Super Sensitive Secret Purpose')


