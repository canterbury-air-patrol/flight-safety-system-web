"""
Middleware for the main app.
"""
from django.conf import settings
from django.http import HttpResponsePermanentRedirect
from django.urls import Resolver404, resolve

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

    Matches the way the URL dispatcher does, on path_info, so it holds when
    the app is mounted under a script prefix. A slashless /health gets the
    redirect CommonMiddleware would give it, but before the session is
    touched: CommonMiddleware runs after SessionMiddleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if _is_health(request.path_info):
            return health(request)
        if settings.APPEND_SLASH and not request.path_info.endswith('/') and _is_health(request.path_info + '/'):
            return HttpResponsePermanentRedirect(request.get_full_path(force_append_slash=True))
        return self.get_response(request)


def _is_health(path_info):
    try:
        return resolve(path_info).url_name == 'health'
    except Resolver404:
        return False
