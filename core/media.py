import posixpath

from django.conf import settings
from django.http import Http404, HttpResponseNotFound
from django.views.decorators.http import require_safe
from django.views.static import serve

# Folders whose files appear on public pages. Anything not listed is private,
# so a new upload_to folder stays hidden until it is added here on purpose.
PUBLIC_FOLDERS = (
    'newsfeed/',
    'church/activities/',
    'church/leaders/',
    'church/library/',
    'church/members/',  # shown on the public ID-card verification page
    'gym/activities/',
    'aff/activities/',
)
GIVING_PROOFS_FOLDER = 'church/giving/proofs/'


def _can_view_private(user, path):
    if not user.is_authenticated:
        return False
    if user.is_superadmin():
        return True
    return path.startswith(GIVING_PROOFS_FOLDER) and user.role == 'church_finance'


@require_safe
def serve_media(request, path):
    """Serve uploaded files in every environment. Django's static() helper does
    nothing when DEBUG is off, and whitenoise only handles static files."""
    path = posixpath.normpath(path).lstrip('/')  # before the checks, so `..` can't dodge them
    is_public = path.startswith(PUBLIC_FOLDERS)
    try:
        if not is_public and not _can_view_private(request.user, path):
            raise Http404
        response = serve(request, path, document_root=settings.MEDIA_ROOT)
    except Http404:
        # Otherwise Cloudflare tells browsers to remember the 404 for 4 hours,
        # hiding the image from those visitors even once it is available.
        return HttpResponseNotFound("File not found", headers={'Cache-Control': 'no-store'})
    # Cloudflare caches image URLs by default, so private files must opt out.
    response['Cache-Control'] = 'public, max-age=86400' if is_public else 'private, no-store'
    return response
