from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from apps.studio.urls import team_patterns
from apps.studio.views import join_landing

admin.site.site_header = "Stunnin admin"
admin.site.site_title = "Stunnin admin"
admin.site.index_title = "Platform data"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("apps.core.urls")),
    path("", include("apps.accounts.urls")),
    path("", include("apps.catalog.urls")),
    path("", include("apps.events.urls")),
    path("", include("apps.contests.urls")),
    path("", include("apps.payments.urls")),
    path("join/", join_landing, name="join"),
    path("studio/", include("apps.studio.urls")),
    path("team/", include(team_patterns)),
]

handler404 = "apps.core.views.page_not_found"
handler500 = "apps.core.views.server_error"

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
