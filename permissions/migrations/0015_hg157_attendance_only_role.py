"""HG-157: the ready role «حضور وانصراف فقط», for a person who only clocks in and out.

The role holds **no permission**. What it can open comes from ``attendance.only`` (the fence and the menu), keyed on the
role's code: its holder starts on «حضوري وانصرافي» (the page that needs only a login linked to an employee), sees only it
and their profile, and every other screen is closed to them. No existing role is changed and no permission is added.

The role code is not limited to a list of choices since ``0011_role_code_custom``, so this is a seed only.
"""

from django.db import migrations

ROLE = ("attendance_only", "حضور وانصراف فقط", "Attendance only",
        "يسجّل حضوره وانصرافه ويطلب إجازة من شاشة «حضوري وانصرافي» بس؛ مفيش أي شاشة تانية ولا أرقام.")


def seed(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    code, name_ar, name_en, description = ROLE
    Role.objects.update_or_create(code=code, defaults={"name_ar": name_ar, "name_en": name_en, "description": description,
                                                       "is_system_role": True, "active": True})


def unseed(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    Role.objects.filter(code=ROLE[0], is_system_role=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("permissions", "0014_hg156_change_request_permission"),
    ]

    operations = [migrations.RunPython(seed, unseed)]
