import json
import tempfile
from io import BytesIO
from pathlib import Path
from unittest import mock

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, Client
from django.contrib.auth import get_user_model
from PIL import Image

from core.images import normalize_image
from newsfeed.models import FeedItem
from django.utils import timezone
import datetime

User = get_user_model()


class HealthCheckTests(TestCase):
    def test_returns_ok_with_working_database(self):
        response = Client().get('/healthz/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok'})

    def test_post_not_allowed(self):
        response = Client().post('/healthz/')
        self.assertEqual(response.status_code, 405)


class HomeViewTests(TestCase):
    def test_home_page_loads(self):
        c = Client()
        response = c.get('/')
        self.assertEqual(response.status_code, 200)

    def test_home_context_counts_active_members(self):
        from church.models import Member
        Member.objects.create(
            full_name='Active One', address='x', contact_phone='0900',
            date_of_birth=datetime.date(1990, 1, 1), gender='male', marital_status='single', is_active=True,
        )
        Member.objects.create(
            full_name='Inactive One', address='x', contact_phone='0900',
            date_of_birth=datetime.date(1990, 1, 1), gender='male', marital_status='single', is_active=False,
        )
        response = Client().get('/')
        self.assertEqual(response.context['member_count'], 1)


class SearchViewTests(TestCase):
    def setUp(self):
        FeedItem.objects.create(
            scope=FeedItem.Scope.MAIN, item_type=FeedItem.ItemType.NEWS, title='Christmas Service',
            summary='s', body='b', expires_at=timezone.now() + datetime.timedelta(days=1),
        )
        FeedItem.objects.create(
            scope=FeedItem.Scope.MAIN, item_type=FeedItem.ItemType.NEWS, title='Easter Program',
            summary='s', body='b', expires_at=timezone.now() + datetime.timedelta(days=1),
        )

    def test_search_matches_title(self):
        response = Client().get('/search/', {'q': 'Christmas'})
        titles = [r.title for r in response.context['results']]
        self.assertEqual(titles, ['Christmas Service'])

    def test_empty_query_returns_no_results(self):
        response = Client().get('/search/', {'q': ''})
        self.assertEqual(list(response.context['results']), [])


class PortalLoginTests(TestCase):
    def test_login_without_2fa_goes_straight_to_dashboard_redirect(self):
        User.objects.create_user(username='plainlogin', password='Sup3rSecure!123', role='church_info')
        c = Client()
        response = c.post('/portal/', {'username': 'plainlogin', 'password': 'Sup3rSecure!123'})
        self.assertRedirects(response, '/dashboard/redirect/', fetch_redirect_response=False)

    def test_login_with_2fa_enabled_redirects_to_verify_without_logging_in_yet(self):
        User.objects.create_user(
            username='has2falogin', password='Sup3rSecure!123', role='superadmin', two_factor_enabled=True,
        )
        c = Client()
        response = c.post('/portal/', {'username': 'has2falogin', 'password': 'Sup3rSecure!123'})
        self.assertRedirects(response, '/account/2fa/verify/', fetch_redirect_response=False)
        self.assertEqual(c.session.get('2fa_user_id'), User.objects.get(username='has2falogin').pk)
        # Not actually authenticated yet — a protected page should still bounce to login.
        response = c.get('/dashboard/redirect/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/portal/', response.url)


class AiAssistantReplyTests(TestCase):
    def test_get_not_allowed(self):
        response = Client().get('/ai-assistant/reply/')
        self.assertEqual(response.status_code, 405)

    def test_known_keyword_returns_matching_faq_answer(self):
        response = Client().post(
            '/ai-assistant/reply/', data=json.dumps({'message': 'what time is sunday service?'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('9:00 AM', response.json()['reply'])

    def test_unknown_message_returns_default_reply(self):
        response = Client().post(
            '/ai-assistant/reply/', data=json.dumps({'message': 'gibberish unrelated text'}),
            content_type='application/json',
        )
        self.assertIn('Thanks for reaching out', response.json()['reply'])

    def test_malformed_json_returns_400(self):
        response = Client().post('/ai-assistant/reply/', data='not json', content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def _ask(self, message):
        response = Client().post(
            '/ai-assistant/reply/', data=json.dumps({'message': message}), content_type='application/json',
        )
        return response.json()['reply']

    def test_word_boundary_matching_avoids_false_positive_substrings(self):
        # 'aff' must not match as a substring of unrelated words like 'affair'.
        self.assertIn('Thanks for reaching out', self._ask('I need to fix my affair with my landlord'))
        # 'give' must not match as a substring of 'given'.
        self.assertIn('Thanks for reaching out', self._ask('given the circumstances, what should I do?'))

    def test_greeting_and_thanks_are_recognized(self):
        self.assertIn('Hello', self._ask('hello there'))
        self.assertIn("You're very welcome", self._ask('thank you so much'))

    def test_live_status_reflects_real_live_service_state(self):
        from church.models import LiveService
        self.assertIn('not live right now', self._ask('are you live?'))

        LiveService.objects.create(platform='youtube', stream_url='https://youtube.com/x', title='Sunday Service', is_live=True)
        self.assertIn('live right now on YouTube', self._ask('are you live?'))

    def test_branches_answer_reflects_real_branch_data(self):
        from church.models import Branch
        Branch.objects.create(name='Juba Main', location='Juba Town')
        reply = self._ask('where is your branch located?')
        self.assertIn('Juba Main', reply)
        self.assertIn('Juba Town', reply)

    def test_gym_answer_reflects_real_school_count(self):
        from gym.models import School
        School.objects.create(name='Test School', location='Juba')
        reply = self._ask('tell me about gym')
        self.assertIn('1 school', reply)

    def test_aff_keyword_does_not_match_substring_in_other_words(self):
        # Regression: 'aff' is a real keyword, but must be word-boundary matched.
        self.assertNotIn('Apostles', self._ask('affording rent is hard for me'))


def image_upload(name, image_format, mode='RGB', size=(40, 20), **save_kwargs):
    buffer = BytesIO()
    Image.new(mode, size, 'red').save(buffer, image_format, **save_kwargs)
    return SimpleUploadedFile(name, buffer.getvalue())


class NormalizeImageTests(SimpleTestCase):
    def test_browser_formats_are_stored_unchanged(self):
        for name, image_format in [
            ('a.jpg', 'JPEG'), ('a.JPEG', 'JPEG'), ('a.png', 'PNG'),
            ('a.gif', 'GIF'), ('a.webp', 'WEBP'), ('a.avif', 'AVIF'),
        ]:
            with self.subTest(name=name):
                upload = image_upload(name, image_format)
                original = upload.read()
                result = normalize_image(upload)
                self.assertEqual(result.name, name)
                self.assertEqual(result.read(), original)

    def test_other_formats_become_jpeg(self):
        for name, image_format in [
            ('a.heic', 'HEIF'), ('a.tiff', 'TIFF'), ('a.bmp', 'BMP'), ('a.jp2', 'JPEG2000'), ('a.ppm', 'PPM'),
        ]:
            with self.subTest(name=name):
                result = normalize_image(image_upload(name, image_format))
                self.assertEqual(result.name, 'a.jpg')
                self.assertEqual(result.content_type, 'image/jpeg')
                self.assertEqual(Image.open(result).format, 'JPEG')

    def test_phone_mpo_photo_is_kept_as_jpeg(self):
        second_frame = Image.new('RGB', (40, 20), 'blue')
        upload = image_upload('a.jpg', 'MPO', save_all=True, append_images=[second_frame])
        self.assertEqual(Image.open(upload).format, 'MPO')
        self.assertEqual(normalize_image(upload).name, 'a.jpg')

    def test_transparency_survives_conversion(self):
        result = normalize_image(image_upload('logo.tiff', 'TIFF', mode='RGBA'))
        self.assertEqual(result.name, 'logo.png')
        self.assertEqual(Image.open(result).mode, 'RGBA')

    def test_rotation_is_applied_when_converting(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # "rotate 90 degrees to display"
        result = normalize_image(image_upload('a.tiff', 'TIFF', exif=exif))
        self.assertEqual(Image.open(result).size, (20, 40))

    def test_extension_follows_the_actual_contents(self):
        self.assertEqual(normalize_image(image_upload('a.jfif', 'JPEG')).name, 'a.jpg')
        self.assertEqual(normalize_image(image_upload('photo', 'PNG')).name, 'photo.png')
        self.assertEqual(normalize_image(image_upload('page.html', 'GIF')).name, 'page.gif')
        mislabelled_heic = normalize_image(image_upload('iphone.jpg', 'HEIF'))
        self.assertEqual(Image.open(mislabelled_heic).format, 'JPEG')

    def test_large_converted_images_are_scaled_down(self):
        result = normalize_image(image_upload('a.bmp', 'BMP', size=(4000, 1000)))
        self.assertEqual(Image.open(result).size, (2560, 640))

    def test_non_images_are_rejected(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        for name, content in [('a.jpg', b'not an image'), ('a.svg', svg), ('a.png', b'%PDF-1.4')]:
            with self.subTest(name=name), self.assertRaises(ValidationError):
                normalize_image(SimpleUploadedFile(name, content))

    def test_damaged_image_is_rejected(self):
        content = image_upload('a.tiff', 'TIFF').read()
        with self.assertRaises(ValidationError):
            normalize_image(SimpleUploadedFile('a.tiff', content[:len(content) // 2]))

    def test_too_many_pixels_rejected(self):
        with mock.patch('core.images.MAX_PIXELS', 100), self.assertRaisesMessage(ValidationError, 'too large'):
            normalize_image(image_upload('a.png', 'PNG'))

    def test_converted_formats_have_a_lower_pixel_limit(self):
        with mock.patch('core.images.MAX_CONVERTED_PIXELS', 100):
            normalize_image(image_upload('a.png', 'PNG'))
            with self.assertRaisesMessage(ValidationError, 'too large'):
                normalize_image(image_upload('a.heic', 'HEIF'))


class ServeMediaTests(TestCase):
    """The test runner forces DEBUG=False, so these behave like production."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        override = self.settings(MEDIA_ROOT=folder.name)
        override.enable()
        self.addCleanup(override.disable)
        self.root = Path(folder.name)

    def add_file(self, path):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b'data')
        return f'/media/{path}'

    def login_as(self, role):
        self.client.force_login(User.objects.create_user(username=role, password='x', role=role))

    def test_public_images_are_served_with_an_image_type(self):
        for name, content_type in [
            ('a.jpg', 'image/jpeg'), ('a.webp', 'image/webp'), ('a.avif', 'image/avif'), ('old.jfif', 'image/jpeg'),
        ]:
            with self.subTest(name=name):
                response = self.client.get(self.add_file(f'newsfeed/{name}'))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Type'], content_type)
                self.assertIn('public', response['Cache-Control'])
                self.assertEqual(b''.join(response.streaming_content), b'data')

    def test_missing_file_is_404(self):
        response = self.client.get('/media/newsfeed/nope.jpg')
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_giving_proofs_hidden_from_public_and_other_roles(self):
        url = self.add_file('church/giving/proofs/slip.jpg')
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get('/media/newsfeed/../church/giving/proofs/slip.jpg').status_code, 404)
        self.assertEqual(self.client.get('/media/newsfeed/%2e%2e/church/giving/proofs/slip.jpg').status_code, 404)
        self.login_as('church_media')
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_finance_can_view_giving_proofs_uncached(self):
        url = self.add_file('church/giving/proofs/slip.jpg')
        user = User.objects.create_user(username='fin', password='x', role='church_finance', two_factor_enabled=True)
        self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertEqual(b''.join(response.streaming_content), b'data')

    def test_unlisted_folders_are_private(self):
        self.assertEqual(self.client.get(self.add_file('profile_photos/me.jpg')).status_code, 404)

    def test_published_feed_image_displays_on_the_home_page(self):
        self.login_as('church_info')
        now = timezone.now()
        response = self.client.post('/church/feed/new/', {
            'item_type': 'news', 'title': 'Sunday photos', 'summary': 's', 'body': 'b', 'is_active': 'on',
            'published_at': now.strftime('%Y-%m-%dT%H:%M'),
            'expires_at': (now + datetime.timedelta(days=7)).strftime('%Y-%m-%dT%H:%M'),
            'image': image_upload('IMG_0001.HEIC', 'HEIF'),
        })
        self.assertEqual(response.status_code, 302)
        item = FeedItem.objects.get(title='Sunday photos')
        self.assertEqual(item.image.name, 'newsfeed/IMG_0001.jpg')
        self.client.logout()
        self.assertContains(self.client.get('/church/'), item.image.url)
        image = self.client.get(item.image.url)
        self.assertEqual(image.status_code, 200)
        self.assertEqual(Image.open(BytesIO(b''.join(image.streaming_content))).format, 'JPEG')
