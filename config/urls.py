from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.urls import path, include

from core.media import serve_media
from core.sitemaps import StaticViewSitemap

urlpatterns = [
    path('admin/', admin.site.urls),
    path('sitemap.xml', sitemap, {'sitemaps': {'static': StaticViewSitemap}}, name='sitemap'),
    path('media/<path:path>', serve_media, name='media'),
    path('', include('core.urls')),
    path('feed/', include('newsfeed.urls')),
    path('church/', include('church.urls')),
    path('gym/', include('gym.urls')),
    path('aff/', include('aff.urls')),
    path('finance/', include('finance.urls')),
    path('notifications/', include('notifications.urls')),
    path('dashboard/', include('dashboard.urls')),
    path('account/', include('accounts.urls')),
]
