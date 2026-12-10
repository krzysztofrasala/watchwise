from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.http import HttpResponse
from django.views.generic import RedirectView
from django.templatetags.static import static as static_url

urlpatterns = [
    path('healthz', lambda request: HttpResponse('ok'), name='healthz'),  # keep-alive ping target
    path('robots.txt', lambda request: HttpResponse(
        "User-agent: *\nDisallow: /admin/\nDisallow: /transfer/\n",
        content_type='text/plain'), name='robots'),
    path('favicon.ico', RedirectView.as_view(url=static_url('icons/icon-192.png'), permanent=True)),
    path('admin/', admin.site.urls),
    path('', include('movies.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)

handler404 = 'movies.views.errors.not_found'
handler500 = 'movies.views.errors.server_error'
