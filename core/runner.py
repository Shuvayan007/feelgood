"""Running the tests without a language model provider.

``.env`` usually holds working credentials, and a test that forgets to replace the provider would
use them: it would send test data to a real model, and pay for it. So the tests run as if no
provider was set up. One that needs a provider sets up a made-up one (``override_settings``) and
replaces the call itself.
"""
from django.conf import settings
from django.test.runner import DiscoverRunner


class OfflineRunner(DiscoverRunner):
    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        settings.AZURE_OPENAI_API_KEY = settings.AZURE_OPENAI_HEAVY_API_KEY = ''
