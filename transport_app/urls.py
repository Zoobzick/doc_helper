from django.urls import path
from . import dispatch, views

app_name = "transport"
urlpatterns = [
    path("", views.request_list, name="list"),
    path("legacy/create/", views.edit, name="legacy_create"),
    path("create/", dispatch.prepare, name="create"),
    path("<int:pk>/copy/", dispatch.prepare, {"copy": True}, name="copy"),
    path("<int:pk>/word/", dispatch.document, name="word"),
    path("<int:pk>/archive/", dispatch.document, {"archive": True}, name="archive"),
    path("slingers/", dispatch.directory, name="slingers"),
    path("slingers/<int:pk>/", dispatch.directory, name="slinger"),
    path("slingers/<int:pk>/remove/", dispatch.forget, name="forget"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/edit/", views.edit, name="edit"),
    path("<int:pk>/delete/", views.delete, name="delete"),
    path("<int:pk>/generate/", views.create_pdf, name="generate"),
    path("<int:pk>/pdf/<int:revision>/", views.download, name="download"),
]
