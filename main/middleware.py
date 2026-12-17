"""
Middleware for the main app.
"""
from django.urls import reverse

from main.views import health


class HealthCheckMiddleware:  # pylint: disable=too-few-public-methods
    """
    Answer the health probe before the session and authentication middleware run.

    The probe exists to tell a monitor whether this process can reach its
    database. Behind SessionMiddleware it couldn't do that for any caller
    holding a session cookie: SESSION_SAVE_EVERY_REQUEST saves the session
    after every response, so with the database gone the save raised and the
    view's 503 became a 500. It also refreshed the session on every poll,
    so a monitor replaying an operator's cookie kept that session alive.
    Nothing about the probe needs a session, a user or a CSRF check.

    Sits after SecurityMiddleware and CorsMiddleware, so the probe keeps the
    transport behaviour every other URL gets, and before SessionMiddleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self.health_path = None

    def __call__(self, request):
        if self.health_path is None:
            self.health_path = reverse('health')
        if request.path_info == self.health_path:
            return health(request)
        return self.get_response(request)
