from datetime import date, time, timedelta, datetime, timezone as dt_timezone
import io
import json
from contextlib import redirect_stdout
from unittest.mock import patch, MagicMock
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone
from sinta.models import User, AvailabilitySlot, Appointment, Department, PendingRegistration, PasswordResetOTP, DocumentRequest, ConsultationMessage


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
        self.assertContains(login_resp, 'FORGOT PASSWORD?')
        self.assertContains(login_resp, reverse('forgot_password'))
        self.assertContains(login_resp, 'SIGN IN')
        self.assertContains(login_resp, 'New to SinTalaan?')
        self.assertNotContains(login_resp, 'PUP ICTO Support')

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
        self.assertContains(response, 'Schedule Faculty Advising')
        self.assertContains(response, 'Book a consultation')
        self.assertContains(response, 'Select Faculty Advisor')
        self.assertContains(response, 'Filter by college or specialization.')
        self.assertContains(response, 'All Colleges')
        self.assertContains(response, 'Search advisor or department...')
        self.assertContains(response, 'Computer Science')
        self.assertContains(response, 'data-name="Samuel Oak"')
        self.assertContains(response, 'data-department="Computer Science"')
        self.assertContains(response, 'Select Advisor')
        self.assertContains(response, f'data-select-prof="{self.professor.id}"')
        self.assertContains(response, 'id="stepPanel2"')
        self.assertContains(response, 'id="stepPanel3"')
        self.assertContains(response, 'id="directory_empty_state"')

    def test_student_book_directory_selected_professor_highlight(self):
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.get(f"{reverse('student_book')}?professor={self.professor.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_professor'].id, self.professor.id)
        self.assertContains(response, 'is-selected')

    def test_student_book_multislot_and_roster_submission(self):
        self.client.login(username='ash_ketchum', password='password123')
        payload = json.dumps([
            {'date': self.slot.date.strftime('%Y-%m-%d'), 'start_time': '13:00', 'end_time': '13:30'},
            {'date': self.slot.date.strftime('%Y-%m-%d'), 'start_time': '13:30', 'end_time': '14:00'},
        ])
        response = self.client.post(reverse('student_book'), {
            'professor_id': self.professor.id,
            'date': self.slot.date.strftime('%Y-%m-%d'),
            'start_time': '13:00',
            'end_time': '13:30',
            'selected_slots_json': payload,
            'purpose': 'Chapter 2 review',
            'roster_name': ['Ash Ketchum', 'Misty Waterflower'],
            'roster_id': ['2024-0001', '2024-0002'],
            'prep_notes': 'Bring revised methodology.',
        })
        self.assertEqual(response.status_code, 302)
        created = Appointment.objects.filter(student=self.student, professor=self.professor)
        self.assertEqual(created.count(), 2)
        self.assertIn('Group Roster: Ash Ketchum (2024-0001), Misty Waterflower (2024-0002)', created.first().purpose)
        self.assertIn('Preparation Notes: Bring revised methodology.', created.first().purpose)

    def test_my_appointments_rendering_and_reschedule(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(13, 0),
            end_time=time(13, 30),
            purpose='Thesis Outline\n\nGroup Roster: Ketchum (2026-00001-MN-0)',
            status=Appointment.Status.PENDING,
        )
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.get(reverse('my_appointments'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Schedule &amp; Consultation Archive')
        self.assertContains(response, f'APT-{appt.id:05d}')
        self.assertContains(response, 'Thesis Outline')
        self.assertContains(response, 'ATTENDANCE ROSTER (1)')
        self.assertContains(response, 'Open Chat &amp; Files')
        self.assertContains(response, 'Completed &amp; Signed Archive (0)')

        resched = self.client.post(reverse('my_appointments'), {
            'action': 'reschedule',
            'appointment_id': appt.id,
            'date': self.slot.date.strftime('%Y-%m-%d'),
            'start_time': '14:00',
            'end_time': '14:30',
        })
        self.assertEqual(resched.status_code, 302)
        appt.refresh_from_db()
        self.assertEqual(appt.start_time, time(14, 0))
        self.assertEqual(appt.end_time, time(14, 30))

    def test_professor_cannot_access_my_appointments(self):
        self.client.login(username='prof_oak', password='password123')
        response = self.client.get(reverse('my_appointments'))
        self.assertEqual(response.status_code, 403)

    def test_consultation_chat_rendering_send_and_poll(self):
        import tempfile
        from django.core.files.uploadedfile import SimpleUploadedFile
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(13, 0),
            end_time=time(13, 30),
            purpose='Chapter 3 Consultation',
            status=Appointment.Status.APPROVED,
        )
        self.client.login(username='ash_ketchum', password='password123')
        response = self.client.get(reverse('consultation_chat_thread', args=[appt.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Advising Messages &amp; Files')
        self.assertContains(response, 'Consultation Threads')
        self.assertContains(response, f'APT-{appt.id:05d}')
        self.assertContains(response, 'Attached revised draft PDF')
        self.assertContains(response, 'No messages in this thread yet.')

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                pdf = SimpleUploadedFile('draft.pdf', b'%PDF-1.4 sample', content_type='application/pdf')
                post_res = self.client.post(
                    reverse('consultation_chat_messages', args=[appt.id]),
                    {'body': 'Attached revised draft PDF', 'attachment': pdf},
                )
                self.assertEqual(post_res.status_code, 201)
                payload = json.loads(post_res.content)
                self.assertEqual(payload['message']['body'], 'Attached revised draft PDF')
                self.assertEqual(payload['message']['attachment_name'], 'draft.pdf')

                poll_res = self.client.get(f"{reverse('consultation_chat_messages', args=[appt.id])}?after=0")
                self.assertEqual(poll_res.status_code, 200)
                poll_data = json.loads(poll_res.content)
                self.assertEqual(len(poll_data['messages']), 1)

                dl_res = self.client.get(payload['message']['attachment_url'])
                self.assertEqual(dl_res.status_code, 200)
                dl_res.close()

        # Peer student cannot access or poll another student's thread
        self.client.login(username='gary_oak', password='password123')
        forbid_res = self.client.get(reverse('consultation_chat_messages', args=[appt.id]))
        self.assertEqual(forbid_res.status_code, 404)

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

    # --- 12. PASSWORD RESET EMAIL OTP FLOW TESTS ---

    def test_password_reset_full_flow_with_brevo_and_student_number(self):
        with override_settings(
            BREVO_API_KEY='test-key',
            BREVO_SENDER_EMAIL='noreply@pup.edu.ph',
            BREVO_SENDER_NAME='SinTalaan',
        ):
            mock_resp = MagicMock()
            mock_resp.__enter__.return_value.read.return_value = b'{"messageId":"reset-1"}'
            with patch('sinta.emails.urllib.request.urlopen', return_value=mock_resp) as mock_urlopen:
                with patch('sinta.views.secrets.randbelow', return_value=789012):
                    resp = self.client.post(reverse('forgot_password'), {
                        'identifier': '2026-00001-MN-0',
                    })
                self.assertRedirects(resp, reverse('reset_password_verify'))
                self.assertEqual(mock_urlopen.call_count, 1)
                req_obj = mock_urlopen.call_args[0][0]
                body = json.loads(req_obj.data.decode('utf-8'))
                self.assertEqual(body['subject'], 'SinTalaan — Password Reset Code')
                self.assertIn('789012', body['textContent'])
                self.assertIn('789012', body['htmlContent'])

        otp = PasswordResetOTP.objects.get(user=self.student)
        self.assertTrue(otp.verify_otp('789012'))
        self.assertFalse(otp.verify_otp('000000'))
        self.assertFalse(otp.is_verified)

        verify_page = self.client.get(reverse('reset_password_verify'))
        self.assertEqual(verify_page.status_code, 200)
        self.assertContains(verify_page, 'a***@iskolarngbayan.pup.edu.ph')

        verify_resp = self.client.post(reverse('reset_password_verify'), {
            'action': 'verify',
            'code': '789012',
        })
        self.assertRedirects(verify_resp, reverse('reset_password_confirm'))
        otp.refresh_from_db()
        self.assertTrue(otp.is_verified)

        # Mismatched passwords rejected cleanly
        mismatch_resp = self.client.post(reverse('reset_password_confirm'), {
            'new_password': 'StrongNewPassword2026!',
            'confirm_password': 'DifferentPassword2026!',
        })
        self.assertEqual(mismatch_resp.status_code, 200)
        self.assertContains(mismatch_resp, 'Passwords do not match.')

        # Valid password update completes reset and clears OTP + session
        confirm_resp = self.client.post(reverse('reset_password_confirm'), {
            'new_password': 'StrongNewPassword2026!',
            'confirm_password': 'StrongNewPassword2026!',
        })
        self.assertRedirects(confirm_resp, reverse('login'))
        self.assertFalse(PasswordResetOTP.objects.filter(user=self.student).exists())
        self.assertNotIn('pw_reset_verified_uid', self.client.session)

        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password('StrongNewPassword2026!'))

        login_resp = self.client.post(reverse('login'), {
            'username': '2026-00001-MN-0',
            'password': 'StrongNewPassword2026!',
            'login_role': 'STUDENT',
        })
        self.assertRedirects(login_resp, reverse('student_dashboard'))

    def test_password_reset_unknown_identifier_avoids_enumeration(self):
        with override_settings(BREVO_API_KEY='test-key', BREVO_SENDER_EMAIL='noreply@pup.edu.ph'):
            with patch('sinta.emails.urllib.request.urlopen') as mock_urlopen:
                resp = self.client.post(reverse('forgot_password'), {
                    'identifier': 'nobody@gmail.com',
                })
                self.assertRedirects(resp, reverse('reset_password_verify'))
                self.assertEqual(mock_urlopen.call_count, 0)
        self.assertFalse(PasswordResetOTP.objects.exists())

    def test_password_reset_attempts_limit_expiry_and_resend_cooldown(self):
        with override_settings(BREVO_API_KEY='', BREVO_SENDER_EMAIL=''):
            with patch('sinta.views.secrets.randbelow', return_value=246810):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    self.client.post(reverse('forgot_password'), {
                        'identifier': 'ash@iskolarngbayan.pup.edu.ph',
                    })
            self.assertIn('246810', buf.getvalue())

            # Cooldown blocks immediate resend
            early_resend = self.client.post(reverse('reset_password_verify'), {'action': 'resend'})
            self.assertEqual(early_resend.status_code, 200)
            self.assertContains(early_resend, 'Please wait')

            # Simulate cooldown elapsed -> resend sends new code & resets attempts
            otp = PasswordResetOTP.objects.get(user=self.student)
            otp.last_sent_at = timezone.now() - timedelta(seconds=61)
            otp.attempts = 2
            otp.save()
            with patch('sinta.views.secrets.randbelow', return_value=654321):
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    resend_resp = self.client.post(reverse('reset_password_verify'), {'action': 'resend'})
            self.assertRedirects(resend_resp, reverse('reset_password_verify'))
            self.assertIn('654321', buf2.getvalue())
            otp.refresh_from_db()
            self.assertEqual(otp.attempts, 0)
            self.assertTrue(otp.verify_otp('654321'))

            # 4 wrong attempts increment attempts; 5th deletes OTP and redirects
            for idx in range(4):
                resp = self.client.post(reverse('reset_password_verify'), {
                    'action': 'verify',
                    'code': '111111',
                })
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(PasswordResetOTP.objects.get(user=self.student).attempts, idx + 1)

            fifth = self.client.post(reverse('reset_password_verify'), {
                'action': 'verify',
                'code': '111111',
            })
            self.assertRedirects(fifth, reverse('forgot_password'))
            self.assertFalse(PasswordResetOTP.objects.filter(user=self.student).exists())

            # Expired OTP deletes row and redirects
            with patch('sinta.views.secrets.randbelow', return_value=999000):
                with redirect_stdout(io.StringIO()):
                    self.client.post(reverse('forgot_password'), {'identifier': 'ash@iskolarngbayan.pup.edu.ph'})
            expired_otp = PasswordResetOTP.objects.get(user=self.student)
            expired_otp.expires_at = timezone.now() - timedelta(minutes=1)
            expired_otp.save()
            exp_resp = self.client.post(reverse('reset_password_verify'), {'action': 'verify', 'code': '999000'})
            self.assertRedirects(exp_resp, reverse('forgot_password'))
            self.assertFalse(PasswordResetOTP.objects.filter(user=self.student).exists())

            # Direct access to confirm without verified OTP redirects
            unverified_confirm = self.client.get(reverse('reset_password_confirm'))
            self.assertRedirects(unverified_confirm, reverse('forgot_password'))




        # Professor dashboard check
        self.client.login(username='prof_oak', password='password123')
        response = self.client.get(reverse('professor_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'data-href="{detail_url}"')
        self.assertContains(response, f'href="{detail_url}"')
        self.assertNotContains(response, 'Super Sensitive Secret Purpose')

    # --- 12. PASSWORD RESET EMAIL OTP FLOW TESTS ---

    def test_password_reset_full_flow_with_brevo_and_student_number(self):
        with override_settings(
            BREVO_API_KEY='test-key',
            BREVO_SENDER_EMAIL='noreply@pup.edu.ph',
            BREVO_SENDER_NAME='SinTalaan',
        ):
            mock_resp = MagicMock()
            mock_resp.__enter__.return_value.read.return_value = b'{"messageId":"reset-1"}'
            with patch('sinta.emails.urllib.request.urlopen', return_value=mock_resp) as mock_urlopen:
                with patch('sinta.views.secrets.randbelow', return_value=789012):
                    resp = self.client.post(reverse('forgot_password'), {
                        'identifier': '2026-00001-MN-0',
                    })
                self.assertRedirects(resp, reverse('reset_password_verify'))
                self.assertEqual(mock_urlopen.call_count, 1)
                req_obj = mock_urlopen.call_args[0][0]
                body = json.loads(req_obj.data.decode('utf-8'))
                self.assertEqual(body['subject'], 'SinTalaan — Password Reset Code')
                self.assertIn('789012', body['textContent'])
                self.assertIn('789012', body['htmlContent'])

        otp = PasswordResetOTP.objects.get(user=self.student)
        self.assertTrue(otp.verify_otp('789012'))
        self.assertFalse(otp.verify_otp('000000'))
        self.assertFalse(otp.is_verified)

        verify_page = self.client.get(reverse('reset_password_verify'))
        self.assertEqual(verify_page.status_code, 200)
        self.assertContains(verify_page, 'a***@iskolarngbayan.pup.edu.ph')

        verify_resp = self.client.post(reverse('reset_password_verify'), {
            'action': 'verify',
            'code': '789012',
        })
        self.assertRedirects(verify_resp, reverse('reset_password_confirm'))
        otp.refresh_from_db()
        self.assertTrue(otp.is_verified)

        # Mismatched passwords rejected cleanly
        mismatch_resp = self.client.post(reverse('reset_password_confirm'), {
            'new_password': 'StrongNewPassword2026!',
            'confirm_password': 'DifferentPassword2026!',
        })
        self.assertEqual(mismatch_resp.status_code, 200)
        self.assertContains(mismatch_resp, 'Passwords do not match.')

        # Valid password update completes reset and clears OTP + session
        confirm_resp = self.client.post(reverse('reset_password_confirm'), {
            'new_password': 'StrongNewPassword2026!',
            'confirm_password': 'StrongNewPassword2026!',
        })
        self.assertRedirects(confirm_resp, reverse('login'))
        self.assertFalse(PasswordResetOTP.objects.filter(user=self.student).exists())
        self.assertNotIn('pw_reset_verified_uid', self.client.session)

        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password('StrongNewPassword2026!'))

        login_resp = self.client.post(reverse('login'), {
            'username': '2026-00001-MN-0',
            'password': 'StrongNewPassword2026!',
            'login_role': 'STUDENT',
        })
        self.assertRedirects(login_resp, reverse('student_dashboard'))

    def test_password_reset_unknown_identifier_avoids_enumeration(self):
        with override_settings(BREVO_API_KEY='test-key', BREVO_SENDER_EMAIL='noreply@pup.edu.ph'):
            with patch('sinta.emails.urllib.request.urlopen') as mock_urlopen:
                resp = self.client.post(reverse('forgot_password'), {
                    'identifier': 'nobody@gmail.com',
                })
                self.assertRedirects(resp, reverse('reset_password_verify'))
                self.assertEqual(mock_urlopen.call_count, 0)
        self.assertFalse(PasswordResetOTP.objects.exists())

    def test_password_reset_attempts_limit_expiry_and_resend_cooldown(self):
        with override_settings(BREVO_API_KEY='', BREVO_SENDER_EMAIL=''):
            with patch('sinta.views.secrets.randbelow', return_value=246810):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    self.client.post(reverse('forgot_password'), {
                        'identifier': 'ash@iskolarngbayan.pup.edu.ph',
                    })
            self.assertIn('246810', buf.getvalue())

            # Cooldown blocks immediate resend
            early_resend = self.client.post(reverse('reset_password_verify'), {'action': 'resend'})
            self.assertEqual(early_resend.status_code, 200)
            self.assertContains(early_resend, 'Please wait')

            # Simulate cooldown elapsed -> resend sends new code & resets attempts
            otp = PasswordResetOTP.objects.get(user=self.student)
            otp.last_sent_at = timezone.now() - timedelta(seconds=61)
            otp.attempts = 2
            otp.save()
            with patch('sinta.views.secrets.randbelow', return_value=654321):
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    resend_resp = self.client.post(reverse('reset_password_verify'), {'action': 'resend'})
            self.assertRedirects(resend_resp, reverse('reset_password_verify'))
            self.assertIn('654321', buf2.getvalue())
            otp.refresh_from_db()
            self.assertEqual(otp.attempts, 0)
            self.assertTrue(otp.verify_otp('654321'))

            # 4 wrong attempts increment attempts; 5th deletes OTP and redirects
            for idx in range(4):
                resp = self.client.post(reverse('reset_password_verify'), {
                    'action': 'verify',
                    'code': '111111',
                })
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(PasswordResetOTP.objects.get(user=self.student).attempts, idx + 1)

            fifth = self.client.post(reverse('reset_password_verify'), {
                'action': 'verify',
                'code': '111111',
            })
            self.assertRedirects(fifth, reverse('forgot_password'))
            self.assertFalse(PasswordResetOTP.objects.filter(user=self.student).exists())

            # Expired OTP deletes row and redirects
            with patch('sinta.views.secrets.randbelow', return_value=999000):
                with redirect_stdout(io.StringIO()):
                    self.client.post(reverse('forgot_password'), {'identifier': 'ash@iskolarngbayan.pup.edu.ph'})
            expired_otp = PasswordResetOTP.objects.get(user=self.student)
            expired_otp.expires_at = timezone.now() - timedelta(minutes=1)
            expired_otp.save()
            exp_resp = self.client.post(reverse('reset_password_verify'), {'action': 'verify', 'code': '999000'})
            self.assertRedirects(exp_resp, reverse('forgot_password'))
            self.assertFalse(PasswordResetOTP.objects.filter(user=self.student).exists())

            # Direct access to confirm without verified OTP redirects
            unverified_confirm = self.client.get(reverse('reset_password_confirm'))
            self.assertRedirects(unverified_confirm, reverse('forgot_password'))

    def test_document_requests_flow_and_permissions(self):
        # Professor cannot access student document requests page
        self.client.login(username='prof_oak', password='password123')
        prof_resp = self.client.get(reverse('document_requests'))
        self.assertEqual(prof_resp.status_code, 403)
        self.client.logout()

        # Student sees empty state initially
        self.client.login(username='ash_ketchum', password='password123')
        empty_resp = self.client.get(reverse('document_requests'))
        self.assertEqual(empty_resp.status_code, 200)
        self.assertContains(empty_resp, 'No document requests submitted yet.')
        self.assertContains(empty_resp, 'Endorsements &amp; Clearances')

        # Selecting "Other" without custom_title shows validation error
        bad_other = self.client.post(reverse('document_requests'), {
            'document_type': 'Other',
            'custom_title': '',
            'signatory_id': self.professor.id,
        }, follow=True)
        self.assertContains(bad_other, 'Enter a custom document title when selecting Other.')
        self.assertEqual(DocumentRequest.objects.count(), 0)

        # Submit standard and custom "Other" document requests
        self.client.post(reverse('document_requests'), {
            'document_type': 'Departmental Clearance',
            'signatory_id': self.professor.id,
        })
        self.client.post(reverse('document_requests'), {
            'document_type': 'Other',
            'custom_title': 'Thesis Ethics Clearance',
            'signatory_id': self.professor.id,
        })
        self.assertEqual(DocumentRequest.objects.count(), 2)

        list_resp = self.client.get(reverse('document_requests'))
        self.assertContains(list_resp, '2 Total')
        self.assertContains(list_resp, 'Departmental Clearance')
        self.assertContains(list_resp, 'Thesis Ethics Clearance')
        self.assertContains(list_resp, 'Under Review')

        # Signed request enables slip/download and updates ready_docs_count
        clearance = DocumentRequest.objects.get(document_type='Departmental Clearance')
        clearance.status = DocumentRequest.Status.SIGNED
        clearance.save()

        dash_resp = self.client.get(reverse('student_dashboard'))
        self.assertContains(dash_resp, '1 documents ready')

        slip_resp = self.client.get(reverse('document_request_download', args=[clearance.id]))
        self.assertEqual(slip_resp.status_code, 200)
        self.assertContains(slip_resp, clearance.tracking_code)

        # Cancel under-review request
        other_req = DocumentRequest.objects.get(document_type='Other')
        self.client.post(reverse('cancel_document_request', args=[other_req.id]))
        other_req.refresh_from_db()
        self.assertEqual(other_req.status, DocumentRequest.Status.CANCELLED)

    def test_professor_calendar_month_week_and_slot_actions(self):
        self.client.login(username='prof_oak', password='password123')

        # Month view
        month_resp = self.client.get(reverse('professor_calendar'))
        self.assertEqual(month_resp.status_code, 200)
        self.assertContains(month_resp, 'Faculty Advising Schedule')
        self.assertContains(month_resp, 'Consultation Calendar')
        self.assertContains(month_resp, 'Full Month')
        self.assertContains(month_resp, 'Week View')

        # Week view
        week_resp = self.client.get(f"{reverse('professor_calendar')}?view=week&date={self.slot.date.strftime('%Y-%m-%d')}")
        self.assertEqual(week_resp.status_code, 200)
        self.assertContains(week_resp, 'Open Consultation Slot')

        # Block and unblock slot
        block_resp = self.client.post(reverse('toggle_block_slot', args=[self.slot.id]))
        self.assertEqual(block_resp.status_code, 302)
        self.slot.refresh_from_db()
        self.assertTrue(self.slot.is_blocked)

        self.client.post(reverse('toggle_block_slot', args=[self.slot.id]))
        self.slot.refresh_from_db()
        self.assertFalse(self.slot.is_blocked)

        # Edit slot
        self.client.post(reverse('edit_slot', args=[self.slot.id]), {
            'date': self.slot.date.strftime('%Y-%m-%d'),
            'start_time': '14:00',
            'end_time': '16:00',
            'location': 'Main Bldg. Rm. S-304',
        })
        self.slot.refresh_from_db()
        self.assertEqual(self.slot.location, 'Main Bldg. Rm. S-304')

        # Professor messages & document clearances
        msg_resp = self.client.get(reverse('professor_messages'))
        self.assertEqual(msg_resp.status_code, 200)
        doc_resp = self.client.get(reverse('professor_documents'))
        self.assertEqual(doc_resp.status_code, 200)

    def test_professor_availability_tabs_and_custom_windows(self):
        self.client.login(username='prof_oak', password='password123')

        # Default active tab and explicit publish tab
        active_resp = self.client.get(reverse('professor_availability'))
        self.assertEqual(active_resp.status_code, 200)
        self.assertContains(active_resp, 'Consultation Slots &amp; Office Hours')
        self.assertContains(active_resp, 'Active &amp; Blocked Slots')
        self.assertContains(active_resp, 'Publish Slots')

        publish_resp = self.client.get(f"{reverse('professor_availability')}?tab=publish")
        self.assertEqual(publish_resp.status_code, 200)
        self.assertContains(publish_resp, 'custom-start-time')
        self.assertContains(publish_resp, 'Google Calendar Sync')

        # Publish custom windows via JSON payload and redirect to ?tab=active
        target_date = timezone.localdate() + timedelta(days=8)
        post_resp = self.client.post(reverse('professor_availability'), {
            'date': target_date.strftime('%Y-%m-%d'),
            'modality': 'Online',
            'location': 'https://meet.google.com/abc-defg-hij',
            'custom_windows': '[{"start":"09:00","end":"10:30"},{"start":"13:30","end":"14:15"}]',
        })
        self.assertRedirects(post_resp, f"{reverse('professor_availability')}?tab=active")
        self.assertTrue(AvailabilitySlot.objects.filter(
            professor=self.professor, date=target_date, start_time=time(9, 0), end_time=time(10, 30)
        ).exists())
        self.assertTrue(AvailabilitySlot.objects.filter(
            professor=self.professor, date=target_date, start_time=time(13, 30), end_time=time(14, 15)
        ).exists())

        # Overlapping window skipped, invalid range rejected back to ?tab=publish
        overlap_resp = self.client.post(reverse('professor_availability'), {
            'date': target_date.strftime('%Y-%m-%d'),
            'modality': 'In-Person',
            'location': 'Main Bldg. Rm. S-304',
            'custom_windows': '[{"start":"09:30","end":"11:00"}]',
        })
        self.assertRedirects(overlap_resp, f"{reverse('professor_availability')}?tab=active")
        self.assertFalse(AvailabilitySlot.objects.filter(
            professor=self.professor, date=target_date, start_time=time(9, 30), end_time=time(11, 0)
        ).exists())

        invalid_resp = self.client.post(reverse('professor_availability'), {
            'date': target_date.strftime('%Y-%m-%d'),
            'custom_windows': '[{"start":"15:00","end":"14:00"}]',
        })
        self.assertRedirects(invalid_resp, f"{reverse('professor_availability')}?tab=publish")

    def test_professor_requests_queue_actions_and_archive(self):
        # Student cannot access professor_requests
        self.client.login(username='ash_ketchum', password='password123')
        self.assertEqual(self.client.get(reverse('professor_requests')).status_code, 403)

        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(13, 0),
            end_time=time(13, 30),
            location='Main Bldg. Rm. S-304',
            purpose='Thesis Outline\n\nGroup Roster: Ketchum (2026-00001-MN-0)\n\nPreparation Notes: None',
            status=Appointment.Status.PENDING,
        )

        self.client.login(username='prof_oak', password='password123')
        resp = self.client.get(reverse('professor_requests'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Advising Queue &amp; Archive')
        self.assertContains(resp, f'APT-{appt.id:05d}')
        self.assertContains(resp, 'Thesis Outline')
        self.assertContains(resp, 'ATTENDANCE ROSTER (1)')
        self.assertContains(resp, 'Message &amp; Files')
        self.assertNotContains(resp, 'Notes: None')

        # Confirm -> Approved
        confirm_resp = self.client.post(reverse('update_appointment_status', args=[appt.id, 'approve']), {
            'location': 'Main Bldg. Rm. S-304',
            'next': reverse('professor_requests'),
        })
        self.assertRedirects(confirm_resp, reverse('professor_requests'))
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.APPROVED)

        # Mark Completed -> Completed & Archived
        complete_resp = self.client.post(reverse('update_appointment_status', args=[appt.id, 'complete']), {
            'next': reverse('professor_requests'),
        })
        self.assertRedirects(complete_resp, reverse('professor_requests'))
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.COMPLETED)

        after_resp = self.client.get(reverse('professor_requests'))
        self.assertContains(after_resp, 'ACTIVE QUEUE (0)')
        self.assertContains(after_resp, 'Completed &amp; Signed Archive (1)')

    def test_professor_messages_threads_quick_chips_and_reply(self):
        appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(13, 0),
            end_time=time(13, 30),
            location='Main Bldg. Rm. S-304',
            purpose='Chapter 4 Review',
            status=Appointment.Status.APPROVED,
        )
        self.client.login(username='prof_oak', password='password123')
        resp = self.client.get(reverse('professor_messages_thread', args=[appt.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Advising Threads &amp; Files')
        self.assertContains(resp, 'Student Threads')
        self.assertContains(resp, 'Search student, ref ID, topic...')
        self.assertContains(resp, 'Write a message to student...')
        self.assertContains(resp, 'Please upload your latest draft PDF')
        self.assertContains(resp, 'View Slip')

        post_resp = self.client.post(
            reverse('consultation_chat_messages', args=[appt.id]),
            {'body': 'Confirmed — bring all group members'},
        )
        self.assertEqual(post_resp.status_code, 201)
        self.assertTrue(ConsultationMessage.objects.filter(
            appointment=appt,
            sender=self.professor,
            body='Confirmed — bring all group members',
        ).exists())

    def test_professor_documents_queue_and_sign_off(self):
        doc_req = DocumentRequest.objects.create(
            student=self.student,
            signatory=self.professor,
            document_type='Thesis Endorsement Form',
        )
        self.client.login(username='prof_oak', password='password123')
        resp = self.client.get(reverse('professor_documents'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Sign-Off &amp; Clearance Queue')
        self.assertContains(resp, 'CLEARANCE QUEUE')
        self.assertContains(resp, '1 Pending')
        self.assertContains(resp, 'Thesis Endorsement Form')
        self.assertContains(resp, 'Mark Ready for Pickup')

        sign_resp = self.client.post(reverse('update_document_request_status', args=[doc_req.id, 'sign']))
        self.assertRedirects(sign_resp, reverse('professor_documents'))
        doc_req.refresh_from_db()
        self.assertEqual(doc_req.status, DocumentRequest.Status.SIGNED)

        after_resp = self.client.get(reverse('professor_documents'))
        self.assertContains(after_resp, '0 Pending')
        self.assertContains(after_resp, 'Ready for Pickup')
        self.assertContains(after_resp, 'View Signed Slip')


class ChatDeduplicationAndRBACTests(TestCase):
    def setUp(self):
        self.dept, _ = Department.objects.get_or_create(name='Computer Science')
        self.professor = User.objects.create_user(
            username='prof_dedup',
            password='password123',
            email='prof_dedup@pup.edu.ph',
            role=User.Role.PROFESSOR,
            first_name='Samuel',
            last_name='Oak',
            department=self.dept,
            university_id='FAC-9001',
        )
        self.student = User.objects.create_user(
            username='stud_dedup',
            password='password123',
            email='stud_dedup@iskolarngbayan.pup.edu.ph',
            role=User.Role.STUDENT,
            first_name='Ash',
            last_name='Ketchum',
            section='BSCS 3-1',
            university_id='2024-90001-MN-0',
        )
        self.outsider = User.objects.create_user(
            username='outsider_dedup',
            password='password123',
            email='outsider_dedup@iskolarngbayan.pup.edu.ph',
            role=User.Role.STUDENT,
            first_name='Gary',
            last_name='Oak',
            section='BSCS 3-1',
            university_id='2024-90002-MN-0',
        )
        self.slot = AvailabilitySlot.objects.create(
            professor=self.professor,
            date=date.today() + timedelta(days=2),
            start_time=time(10, 0),
            end_time=time(11, 0),
        )
        self.appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=self.slot.date,
            slot=self.slot,
            start_time=time(10, 0),
            end_time=time(10, 30),
            purpose='Thesis Review',
            status=Appointment.Status.APPROVED,
        )
        self.ref_code = f'APT-{self.appt.id:05d}'
        self.send_url = reverse('chat_send_message', args=[self.ref_code])
        self.poll_url = reverse('chat_poll_messages', args=[self.ref_code])

    def test_1_single_student_send_and_cursor_poll(self):
        self.client.login(username='stud_dedup', password='password123')
        res = self.client.post(self.send_url, {'body': 'Hello Professor', 'client_message_id': 'stud-cid-1'})
        self.assertEqual(res.status_code, 201)
        data = json.loads(res.content)
        self.assertFalse(data['duplicate'])
        msg_id = data['message']['id']
        self.assertEqual(ConsultationMessage.objects.filter(appointment=self.appt).count(), 1)

        poll0 = self.client.get(f'{self.poll_url}?after_id=0')
        self.assertEqual(poll0.status_code, 200)
        p0_msgs = json.loads(poll0.content)['messages']
        self.assertEqual(len(p0_msgs), 1)
        self.assertEqual(p0_msgs[0]['id'], msg_id)

        poll1 = self.client.get(f'{self.poll_url}?after_id={msg_id}')
        self.assertEqual(poll1.status_code, 200)
        self.assertEqual(len(json.loads(poll1.content)['messages']), 0)

    def test_2_single_professor_send_and_cursor_poll(self):
        self.client.login(username='prof_dedup', password='password123')
        res = self.client.post(self.send_url, {'body': 'Hello Student', 'client_message_id': 'prof-cid-1'})
        self.assertEqual(res.status_code, 201)
        msg_id = json.loads(res.content)['message']['id']
        self.assertEqual(ConsultationMessage.objects.filter(appointment=self.appt).count(), 1)

        poll1 = self.client.get(f'{self.poll_url}?after_id={msg_id}')
        self.assertEqual(poll1.status_code, 200)
        self.assertEqual(len(json.loads(poll1.content)['messages']), 0)

    def test_3_duplicate_client_message_id_returns_200_and_single_notification(self):
        from .notifications import get_portal_notifications
        self.client.login(username='stud_dedup', password='password123')
        res1 = self.client.post(self.send_url, {'body': 'Retryable msg', 'client_message_id': 'same-cid-99'})
        self.assertEqual(res1.status_code, 201)
        self.assertFalse(json.loads(res1.content)['duplicate'])

        res2 = self.client.post(self.send_url, {'body': 'Retryable msg', 'client_message_id': 'same-cid-99'})
        self.assertEqual(res2.status_code, 200)
        d2 = json.loads(res2.content)
        self.assertTrue(d2['duplicate'])
        self.assertEqual(d2['message']['id'], json.loads(res1.content)['message']['id'])
        self.assertEqual(ConsultationMessage.objects.filter(appointment=self.appt).count(), 1)

        notif = get_portal_notifications(self.professor, active_role=User.Role.PROFESSOR)
        msg_groups = [g for g in notif['groups'] if g['key'] == 'messages']
        self.assertEqual(len(msg_groups), 1)
        self.assertEqual(msg_groups[0]['count'], 1)

    def test_4_rapid_duplicate_body_within_2s_without_and_with_different_ids(self):
        self.client.login(username='stud_dedup', password='password123')
        r1 = self.client.post(self.send_url, {'body': '  Spam test  '})
        self.assertEqual(r1.status_code, 201)
        r2 = self.client.post(self.send_url, {'body': 'Spam test'})
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(json.loads(r2.content)['duplicate'])
        r3 = self.client.post(self.send_url, {'body': 'Spam test', 'client_message_id': 'diff-cid-1'})
        self.assertEqual(r3.status_code, 200)
        self.assertTrue(json.loads(r3.content)['duplicate'])
        self.assertEqual(ConsultationMessage.objects.filter(appointment=self.appt).count(), 1)

    def test_5_identical_text_after_2s_window_saves_second_row(self):
        self.client.login(username='prof_dedup', password='password123')
        r1 = self.client.post(self.send_url, {'body': 'OK', 'client_message_id': 'ok-cid-1'})
        self.assertEqual(r1.status_code, 201)
        first_id = json.loads(r1.content)['message']['id']
        ConsultationMessage.objects.filter(id=first_id).update(
            created_at=timezone.now() - timedelta(seconds=5)
        )
        r2 = self.client.post(self.send_url, {'body': 'OK', 'client_message_id': 'ok-cid-2'})
        self.assertEqual(r2.status_code, 201)
        self.assertFalse(json.loads(r2.content)['duplicate'])
        self.assertEqual(ConsultationMessage.objects.filter(appointment=self.appt).count(), 2)

    def test_6_cross_role_flow_student_and_professor_see_one_copy_each(self):
        self.client.login(username='stud_dedup', password='password123')
        s_res = self.client.post(self.send_url, {'body': 'Student question', 'client_message_id': 'cr-1'})
        self.assertEqual(s_res.status_code, 201)
        s_id = json.loads(s_res.content)['message']['id']

        self.client.login(username='prof_dedup', password='password123')
        p_poll = self.client.get(f'{self.poll_url}?after_id=0')
        p_msgs = json.loads(p_poll.content)['messages']
        self.assertEqual(len(p_msgs), 1)
        self.assertEqual(p_msgs[0]['body'], 'Student question')

        p_res = self.client.post(self.send_url, {'body': 'Professor answer', 'client_message_id': 'cr-2'})
        self.assertEqual(p_res.status_code, 201)

        self.client.login(username='stud_dedup', password='password123')
        s_poll = self.client.get(f'{self.poll_url}?after_id={s_id}')
        s_msgs = json.loads(s_poll.content)['messages']
        self.assertEqual(len(s_msgs), 1)
        self.assertEqual(s_msgs[0]['body'], 'Professor answer')

    def test_7_rbac_idor_unrelated_user_blocked(self):
        self.client.login(username='outsider_dedup', password='password123')
        self.assertEqual(self.client.get(self.poll_url).status_code, 403)
        self.assertEqual(self.client.post(self.send_url, {'body': 'Hack'}).status_code, 403)
        legacy_url = reverse('consultation_chat_messages', args=[self.appt.id])
        self.assertEqual(self.client.get(legacy_url).status_code, 404)
        self.assertEqual(self.client.post(legacy_url, {'body': 'Hack'}).status_code, 404)


@override_settings(TIME_ZONE='UTC')
class ChatPHTTimezoneTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.dept = Department.objects.get(name='Computer Science')
        self.professor = User.objects.create_user(
            username='prof_pht',
            university_id='EMP-2026-0101',
            email='prof_pht@pup.edu.ph',
            password='password123',
            role=User.Role.PROFESSOR,
            department=self.dept,
            first_name='Maria',
            last_name='Santos',
        )
        self.student = User.objects.create_user(
            username='stud_pht',
            university_id='2023-00101-MN-0',
            email='stud_pht@iskolarngbayan.pup.edu.ph',
            password='password123',
            role=User.Role.STUDENT,
            department=self.dept,
            section='BSCS 3-1',
            first_name='Juan',
            last_name='Dela Cruz',
        )
        self.appt = Appointment.objects.create(
            student=self.student,
            professor=self.professor,
            date=date(2026, 12, 19),
            start_time=time(14, 0),
            end_time=time(14, 30),
            modality=Appointment.Modality.ONLINE,
            purpose='Thesis Review',
            status=Appointment.Status.APPROVED,
        )
        self.ref_code = f"APT-{self.appt.id:05d}"
        self.send_url = reverse('chat_send_message', args=[self.ref_code])
        self.poll_url = reverse('chat_poll_messages', args=[self.ref_code])

    def test_1_pht_formatting_across_ssr_send_and_poll_under_utc_setting(self):
        target_utc = datetime(2026, 12, 19, 6, 5, 0, tzinfo=dt_timezone.utc)

        self.client.login(username='stud_pht', password='password123')
        with patch('django.utils.timezone.now', return_value=target_utc):
            send_res = self.client.post(
                self.send_url,
                {'body': 'Hello at 2:05 PM PHT', 'client_message_id': 'pht-cid-1'},
            )
        self.assertEqual(send_res.status_code, 201)
        sent_msg = json.loads(send_res.content)['message']
        ConsultationMessage.objects.filter(id=sent_msg['id']).update(created_at=target_utc)

        # Re-fetch via poll for both student and professor under TIME_ZONE='UTC'
        stud_poll = self.client.get(f'{self.poll_url}?after_id=0')
        self.assertEqual(stud_poll.status_code, 200)
        stud_msg = json.loads(stud_poll.content)['messages'][0]
        self.assertEqual(stud_msg['timestamp'], 'Dec 19, 2026, 2:05 PM')
        self.assertEqual(stud_msg['timestamp_iso'], '2026-12-19T14:05:00+08:00')

        # Student SSR
        stud_ssr = self.client.get(reverse('consultation_chat_thread', args=[self.appt.id]))
        self.assertEqual(stud_ssr.status_code, 200)
        self.assertContains(stud_ssr, 'Dec 19, 2026, 2:05 PM')

        # Professor poll + SSR
        self.client.login(username='prof_pht', password='password123')
        prof_poll = self.client.get(f'{self.poll_url}?after_id=0')
        self.assertEqual(prof_poll.status_code, 200)
        prof_msg = json.loads(prof_poll.content)['messages'][0]
        self.assertEqual(prof_msg['timestamp'], 'Dec 19, 2026, 2:05 PM')
        self.assertEqual(prof_msg['timestamp_iso'], '2026-12-19T14:05:00+08:00')

        prof_ssr = self.client.get(reverse('professor_messages_thread', args=[self.appt.id]))
        self.assertEqual(prof_ssr.status_code, 200)
        self.assertContains(prof_ssr, 'Dec 19, 2026, 2:05 PM')

    def test_2_day_rollover_1630_utc_is_dec_19_1230_am_pht(self):
        rollover_utc = datetime(2026, 12, 18, 16, 30, 0, tzinfo=dt_timezone.utc)
        msg = ConsultationMessage.objects.create(
            appointment=self.appt,
            sender=self.student,
            body='Midnight rollover PHT',
            client_message_id='pht-rollover-1',
        )
        ConsultationMessage.objects.filter(id=msg.id).update(created_at=rollover_utc)

        self.client.login(username='stud_pht', password='password123')
        poll_res = self.client.get(f'{self.poll_url}?after_id=0')
        payload = json.loads(poll_res.content)['messages'][0]
        self.assertEqual(payload['timestamp'], 'Dec 19, 2026, 12:30 AM')
        self.assertEqual(payload['timestamp_iso'], '2026-12-19T00:30:00+08:00')

        # Thread preview on a different PHT day (e.g., Dec 20 PHT) shows Dec 19, not Dec 18
        with patch('django.utils.timezone.now', return_value=datetime(2026, 12, 20, 4, 0, 0, tzinfo=dt_timezone.utc)):
            ssr_res = self.client.get(reverse('consultation_chat_thread', args=[self.appt.id]))
        self.assertContains(ssr_res, 'data-thread-time>Dec 19</span>')

    def test_3_thread_preview_matches_bubble_time_after_student_send_and_prof_reply(self):
        t_stud = datetime(2026, 12, 19, 6, 5, 0, tzinfo=dt_timezone.utc)   # 2:05 PM PHT
        t_prof = datetime(2026, 12, 19, 6, 12, 0, tzinfo=dt_timezone.utc)  # 2:12 PM PHT

        self.client.login(username='stud_pht', password='password123')
        s_res = self.client.post(self.send_url, {'body': 'Student msg', 'client_message_id': 'pht-tp-1'})
        s_id = json.loads(s_res.content)['message']['id']
        ConsultationMessage.objects.filter(id=s_id).update(created_at=t_stud)

        with patch('django.utils.timezone.now', return_value=t_stud):
            s_poll = json.loads(self.client.get(f'{self.poll_url}?after_id=0').content)['messages'][0]
            self.assertEqual(s_poll['thread_time'], '2:05 PM')
            s_ssr = self.client.get(reverse('consultation_chat_thread', args=[self.appt.id]))
            self.assertContains(s_ssr, 'data-thread-time>2:05 PM</span>')

        self.client.login(username='prof_pht', password='password123')
        p_res = self.client.post(self.send_url, {'body': 'Prof reply', 'client_message_id': 'pht-tp-2'})
        p_id = json.loads(p_res.content)['message']['id']
        ConsultationMessage.objects.filter(id=p_id).update(created_at=t_prof)

        with patch('django.utils.timezone.now', return_value=t_prof):
            p_poll = json.loads(self.client.get(f'{self.poll_url}?after_id={s_id}').content)['messages'][0]
            self.assertEqual(p_poll['thread_time'], '2:12 PM')
            p_ssr = self.client.get(reverse('professor_messages_thread', args=[self.appt.id]))
            self.assertContains(p_ssr, 'data-thread-time>2:12 PM</span>')

    def test_4_duplicate_send_preserves_original_pht_timestamp(self):
        t_orig = datetime(2026, 12, 19, 6, 5, 0, tzinfo=dt_timezone.utc)
        self.client.login(username='stud_pht', password='password123')
        r1 = self.client.post(self.send_url, {'body': 'Retry check', 'client_message_id': 'pht-dup-1'})
        self.assertEqual(r1.status_code, 201)
        orig_id = json.loads(r1.content)['message']['id']
        ConsultationMessage.objects.filter(id=orig_id).update(created_at=t_orig)

        r2 = self.client.post(self.send_url, {'body': 'Retry check', 'client_message_id': 'pht-dup-1'})
        self.assertEqual(r2.status_code, 200)
        d2 = json.loads(r2.content)
        self.assertTrue(d2['duplicate'])
        self.assertEqual(d2['message']['timestamp'], 'Dec 19, 2026, 2:05 PM')
        self.assertEqual(d2['message']['timestamp_iso'], '2026-12-19T14:05:00+08:00')

    @override_settings(TIME_ZONE='Asia/Manila')
    def test_5_google_calendar_event_body_uses_pht_offset_no_8h_shift(self):
        from sinta.google_calendar import _build_event_body
        body, _ = _build_event_body(self.appt)
        self.assertEqual(body['start']['dateTime'], '2026-12-19T14:00:00+08:00')
        self.assertEqual(body['end']['dateTime'], '2026-12-19T14:30:00+08:00')









