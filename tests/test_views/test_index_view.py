from django.test import TestCase
from django.urls import reverse
from freezegun import freeze_time

from webcaf.webcaf.models import Configuration


@freeze_time("2026-06-15 12:00:00")
class IndexViewTests(TestCase):
    def setUp(self):
        Configuration.objects.all().delete()
        self.url = reverse("index")

    def test_renders_caf_version_from_default_configuration(self):
        for framework, expected_version in (("caf40", "4.0"), ("caf32", "3.2")):
            with self.subTest(framework=framework):
                Configuration.objects.all().delete()
                Configuration.objects.create(
                    name=f"Config {framework}",
                    config_data={
                        "current_assessment_period": "25/26",
                        "assessment_period_end": "31 August 2026 11:59pm",
                        "default_framework": framework,
                    },
                )

                response = self.client.get(self.url)

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, f"WebCAF uses version {expected_version} of the")

    def test_renders_gracefully_without_default_configuration(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "WebCAF uses the")
        self.assertNotContains(response, "WebCAF uses version")
