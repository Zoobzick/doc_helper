from django.urls import path

from . import views

app_name = "journals"
urlpatterns = [
    path("ojr/", views.journal, name="ojr"),
    path("ojr/export.xlsx", views.export_journal, name="export"),
    path("ojr/add/", views.add, name="add"),
    path("ojr/<int:pk>/edit/", views.edit, name="edit"),
    path("ojr/<int:pk>/delete/", views.delete, name="delete"),
]
