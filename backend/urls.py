from django.contrib import admin
from accounts.expiry_schedule import health as expiry_health
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.views.static import serve

urlpatterns = [
    path('health/membership-expiry/', expiry_health),
    path('admin/', admin.site.urls),
    path('api/accounts/', include('accounts.urls')),
    path('api/config/', include('config.urls')),
    path('api/faults/', include('faults.urls')),
    path('api/orders/', include('orders.urls')),
    path('api/forms/', include('forms.urls')),
    path('api/news/', include('news.urls')),
    path('api/notifications/', include('notifications.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

    urlpatterns += [
        re_path(
            r'^media/(?P<path>.*)$',
            serve,
            {'document_root': settings.MEDIA_ROOT}
        ),
    ]
