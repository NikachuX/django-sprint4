import re
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Category, Comment, Post

User = get_user_model()


@override_settings(DEBUG=False)
class BlogWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = User.objects.create_user(
            username='author', email='author@example.com',
            password='Initial-password-728!',
        )
        cls.reader = User.objects.create_user(username='reader')
        cls.category = Category.objects.create(
            title='Новости', slug='news', description='Новости проекта',
        )
        cls.post = Post.objects.create(
            title='Публикация', text='Текст публикации', author=cls.author,
            category=cls.category, pub_date=timezone.now(),
        )
        cls.comment = Comment.objects.create(
            post=cls.post, author=cls.reader, text='Первый комментарий',
        )

    def test_registration_login_and_post_logout(self):
        response = self.client.post(reverse('registration'), {
            'username': 'new_user',
            'password1': 'New-strong-password-739!',
            'password2': 'New-strong-password-739!',
        })
        self.assertRedirects(response, reverse('login'))
        self.assertTrue(self.client.login(
            username='new_user', password='New-strong-password-739!',
        ))
        response = self.client.post(reverse('logout'))
        self.assertTemplateUsed(response, 'registration/logged_out.html')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_password_reset_email_and_new_password(self):
        with TemporaryDirectory() as email_directory:
            with self.settings(
                EMAIL_BACKEND=(
                    'django.core.mail.backends.filebased.EmailBackend'
                ),
                EMAIL_FILE_PATH=email_directory,
            ):
                response = self.client.post(reverse('password_reset'), {
                    'email': self.author.email,
                })
                self.assertRedirects(response, reverse('password_reset_done'))
            email_files = list(Path(email_directory).glob('*.log'))
            self.assertEqual(len(email_files), 1)
            message = email_files[0].read_text(encoding='utf-8')
            reset_path = re.search(
                r'http://testserver(/auth/reset/[^\s]+)', message,
            ).group(1)
            response = self.client.get(reset_path, follow=True)
            confirm_path = response.redirect_chain[-1][0]
            response = self.client.post(confirm_path, {
                'new_password1': 'Changed-password-937!',
                'new_password2': 'Changed-password-937!',
            })
            self.assertRedirects(response, reverse('password_reset_complete'))
            self.assertTrue(self.client.login(
                username='author', password='Changed-password-937!',
            ))

    def test_csrf_error_uses_custom_template(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.author)
        response = client.post(reverse('blog:create_post'), {})
        self.assertEqual(response.status_code, 403)
        self.assertTemplateUsed(response, 'pages/403csrf.html')

    def test_internal_error_uses_custom_template(self):
        client = Client(raise_request_exception=False)
        with patch('blog.views.paginate_posts', side_effect=RuntimeError):
            response = client.get(reverse('blog:index'))
        self.assertEqual(response.status_code, 500)
        self.assertTemplateUsed(response, 'pages/500.html')

    def test_post_author_and_moderation_cannot_be_forged(self):
        self.client.force_login(self.reader)
        response = self.client.post(reverse('blog:create_post'), {
            'title': 'Новая публикация', 'text': 'Текст',
            'pub_date': timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
            'category': self.category.pk,
            'author': self.author.pk, 'is_published': '',
        })
        self.assertRedirects(response, reverse(
            'blog:profile', args=[self.reader.username],
        ))
        post = Post.objects.get(title='Новая публикация')
        self.assertEqual(post.author, self.reader)
        self.assertTrue(post.is_published)

    def test_empty_post_submission_keeps_validation_errors(self):
        self.client.force_login(self.author)
        response = self.client.post(reverse('blog:create_post'), {})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].errors)
        self.assertEqual(Post.objects.count(), 1)

    def test_comment_cannot_be_managed_through_another_post(self):
        self.client.force_login(self.reader)
        other_post = Post.objects.create(
            title='Другой пост', text='Текст', author=self.author,
            category=self.category, pub_date=timezone.now(),
        )
        for action in ('edit_comment', 'delete_comment'):
            with self.subTest(action=action):
                response = self.client.post(reverse(
                    f'blog:{action}', args=[other_post.pk, self.comment.pk],
                ), {'text': 'Изменённый текст'})
                self.assertEqual(response.status_code, 404)
        self.comment.refresh_from_db()
        self.assertEqual(self.comment.text, 'Первый комментарий')

    def test_comment_author_cannot_be_forged(self):
        self.client.force_login(self.reader)
        self.client.post(reverse('blog:add_comment', args=[self.post.pk]), {
            'text': 'Новый комментарий', 'author': self.author.pk,
        })
        comment = Comment.objects.get(text='Новый комментарий')
        self.assertEqual(comment.author, self.reader)

    def test_deletion_requires_confirmation_post(self):
        self.client.force_login(self.author)
        response = self.client.get(reverse(
            'blog:delete_post', args=[self.post.pk],
        ))
        self.assertContains(response, self.post.text)
        self.assertTrue(Post.objects.filter(pk=self.post.pk).exists())
        self.client.force_login(self.reader)
        response = self.client.get(reverse(
            'blog:delete_comment', args=[self.post.pk, self.comment.pk],
        ))
        self.assertContains(response, self.comment.text)
        self.assertTrue(Comment.objects.filter(pk=self.comment.pk).exists())

    def test_scheduled_post_becomes_public_at_publication_time(self):
        publication_time = timezone.now() + timedelta(days=1)
        self.post.pub_date = publication_time
        self.post.save()
        detail_url = reverse('blog:post_detail', args=[self.post.pk])
        self.assertEqual(self.client.get(detail_url).status_code, 404)
        with patch('blog.views.timezone.now', return_value=publication_time):
            self.assertEqual(self.client.get(detail_url).status_code, 200)
            self.assertContains(
                self.client.get(reverse('blog:index')), self.post.title,
            )
