"""Render isolated Django pages and check them in Edge without a live server."""
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import django

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DJANGO_SETTINGS_MODULE"] = "settings.acts_test_settings"


def render():
    django.setup()
    from django.contrib.auth import get_user_model
    from django.db import connection
    from django.test import Client
    from django.test.utils import setup_databases, teardown_databases
    from django.urls import reverse

    from acts_app.models import Act
    from projects_app.models import Project

    if connection.vendor != "sqlite" or connection.settings_dict["NAME"] != ":memory:":
        raise RuntimeError("Only in-memory SQLite is supported")
    db = setup_databases(verbosity=0, interactive=False)
    try:
        client = Client(HTTP_HOST="localhost")
        user = get_user_model().objects.create(username="engineer", is_superuser=True, is_staff=True)
        day = date(2027, 1, 2)
        act = Act.objects.create(number="АОСР-1234", act_date=day, work_name="Устройство монолитных стен",
                                 created_by=user, sheets_total=3)
        project = Project.objects.create(full_code="ПР-2027.01-КЖ-12.345")
        act.projects.add(project)
        pages = {}
        for route in (
            "authapp:login", "authapp:home", "authapp:profile", "projects:projects_list",
            "directive_app:directive_list", "passports:passports_list", "passports:passports_add",
            "acts_app:act_list", "acts_app:act_create", "acts_app:aook_create",
            "acts_app:appendix_search", "statistics_app:dashboard",
            "acts_app:protocol_list", "acts_app:act_bulk_export", "approvals:done", "approvals:pending",
            "orgs_app:organization_list", "orgs_app:person_list", "orgs_app:personnrs_list",
            "documents:id_handover_batch_list", "transport:list",
        ):
            url = reverse(route)
            response = client.get(url)
            if response.status_code != 200:
                raise RuntimeError((route, response.status_code))
            pages[route] = [url, response.content.decode()]
            if route == "authapp:login":
                client.force_login(user)
        url = reverse("acts_app:aook_create") + f"?project={project.pk}"
        response = client.get(url)
        if response.status_code != 200:
            raise RuntimeError((url, response.status_code))
        pages["aook_with_project"] = [url, response.content.decode()]
        search_url = reverse("authapp:search")
        search = client.get(search_url, {"q": "1234"}).json()
        return {"pages": pages, "searchUrl": search_url, "search": search}
    finally:
        teardown_databases(db, verbosity=0)


if __name__ == "__main__":
    subprocess.run(["node", "scripts/check_release_ui.cjs"], cwd=ROOT, check=True,
                   input=json.dumps(render()).encode())
