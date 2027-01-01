"""Local Django response benchmark. Uses only an isolated in-memory SQLite database."""
import argparse
import os
import sys
from datetime import date
from pathlib import Path
from statistics import median
from time import perf_counter

import django

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["DJANGO_SETTINGS_MODULE"] = "settings.acts_test_settings"


def run(size, repeats):
    django.setup()
    from django.contrib.auth import get_user_model
    from django.db import connection
    from django.test import Client
    from django.test.utils import CaptureQueriesContext, setup_databases, teardown_databases
    from django.urls import reverse
    from acts_app.models import Act
    from directive_app.models import Directive
    from orgs_app.models import Organization
    from projects_app.models import Project, ProjectRevision

    if connection.vendor != "sqlite" or connection.settings_dict["NAME"] != ":memory:":
        raise RuntimeError("The benchmark requires in-memory SQLite")
    db = setup_databases(verbosity=0, interactive=False)
    try:
        user = get_user_model().objects.create(username="demo", email="demo@example.org",
                                                is_superuser=True, is_staff=True)
        client = Client(HTTP_HOST="localhost")
        client.force_login(user)
        org = Organization.objects.create(full_name="Бетон", short_name="Бетон", inn="1001001001", ogrn="1001001001001")
        projects = Project.objects.bulk_create([Project(full_code=f"ПР-{i:06}") for i in range(size)])
        ProjectRevision.objects.bulk_create([
            ProjectRevision(project=p, revision="01", file_name="test.pdf", file_path="test.pdf", is_latest=True)
            for p in projects
        ])
        day = date(2026, 12, 1)
        Directive.objects.bulk_create([
            Directive(number=str(i), date=day, issuer_organization=org) for i in range(size)
        ])
        acts = Act.objects.bulk_create([
            Act(number=str(i), act_date=day, act_year=day.year, act_month=day.month,
                work_name="Укладка бетона В25", created_by=user, sheets_total=3) for i in range(size)
        ])
        link = Act.projects.through
        link.objects.bulk_create([link(act=a, project=p) for a, p in zip(acts, projects)])
        for route, query in [
            ("projects:projects_list", {}), ("directive_app:directive_list", {}),
            ("acts_app:act_list", {}), ("statistics_app:dashboard", {}),
            ("authapp:search", {"q": "бетон В25"}), ("authapp:home", {}),
        ]:
            url = reverse(route)
            with CaptureQueriesContext(connection) as sql:
                response = client.get(url, query)
            query_count = len(sql)
            if response.status_code != 200:
                raise RuntimeError((route, response.status_code))
            samples = []
            for _ in range(repeats):
                start = perf_counter()
                response = client.get(url, query)
                samples.append(1000 * (perf_counter() - start))
            print(f"{size:6} {route:32} {median(samples):8.1f} ms {len(response.content):10} bytes {query_count:3} SQL",
                  flush=True)
    finally:
        teardown_databases(db, verbosity=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=int, default=2400)
    parser.add_argument("--repeats", type=int, default=10)
    args = parser.parse_args()
    run(args.size, args.repeats)
