"""HG-159: the projects that use an asset, and the part of its depreciation each of them carries.

One function (``parts``) says what a project carries, and the general ledger, the project's cost and the screens all read it.
It moves depreciation the company is charged anyway, so neither the company's profit nor the asset's cost ever changes.

* the uses of an asset never come to more than 100% of any day, nor of any month;
* recording, ending or withdrawing a use never changes a month that was closed. A mistake in a closed month is corrected
  from the next open month on;
* a finished or cancelled project is charged no further: finishing it ends its uses that day (``end_uses``), and what it
  carried until then stays.
"""

import calendar
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.models import AuditEventType, AuditLog
from config.money import money_round
from entities import scope as entity_scope

from . import from_purchase
from .models import AssetStatus, AssetUse, FixedAsset
from .services import charged_months

ZERO = Decimal("0")
WORDS = {
    "ar": {
        "over": "مجموع نسب استخدام الأصل أكبر من 100% في {day}.", "closed": "التعديل ده هيغيّر شهر مقفول ({month}). ابدأ من أول شهر مفتوح.",
        "not_active": "الأصل ده مش مستخدم.", "project": "اختار مشروع مفتوح.", "off": "ربط الأصول بالمشاريع مش متفعّل للشركة دي.",
        "end": "نهاية الاستخدام قبل بدايته.", "gone": "الاستخدام ده اتلغى قبل كده.", "finished": "المشروع ده خلص أو اتلغى، فاستخدام الأصل فيه مايتمدش.",
    },
    "en": {
        "over": "The uses of this asset come to more than 100% on {day}.", "closed": "This would change a closed month ({month}). Start from the first open month.",
        "not_active": "This asset is not in use.", "project": "Choose an open project.", "off": "Assets on projects are not switched on for this company.",
        "end": "The use ends before it starts.", "gone": "This use was already withdrawn.", "finished": "This project is done or cancelled, so its use of the asset cannot be extended.",
    },
}


def _terms(uses):
    return [(use.pk or id(use), use.share, use.start, use.end, use.basis) for use in uses]


def parts(asset, uses=None):
    """{month: [(use, its part)]} for every month the asset is charged. ``uses``: the asset's live ones unless given."""

    uses = list(asset.uses.filter(cancelled=False)) if uses is None else list(uses)
    if not uses:
        return {}
    by_key = {(use.pk or id(use)): use for use in uses}
    found = {}
    for month, amount in charged_months(asset):
        shared = from_purchase.split(amount, month, _terms(uses))
        if shared:
            found[month] = [(by_key[key], part) for key, part in shared.items()]
    return found


def carried(asset, as_of, uses=None):
    """{month: what projects carry of it} up to ``as_of``, for the general ledger."""

    return {month: sum((part for _, part in shares), ZERO) for month, shares in parts(asset, uses).items() if month <= as_of}


def project_uses(project):
    """The live uses on a project whose assets the entity being worked in owns."""

    return AssetUse.objects.filter(entity_scope.q("entity", "asset__"), project=project, cancelled=False).exclude(asset__status=AssetStatus.CANCELLED).select_related("asset")


def project_cost(project, as_of=None):
    """The depreciation this project carries up to today."""

    as_of = as_of or timezone.localdate()
    total = ZERO
    uses = list(project_uses(project))
    if not uses:
        return ZERO
    assets = {use.asset_id: use.asset for use in uses}
    live = {}
    for use in AssetUse.objects.filter(asset__in=assets, cancelled=False):  # every use of the same assets: the rounding is shared between them
        live.setdefault(use.asset_id, []).append(use)
    for pk, asset in assets.items():
        for month, shares in parts(asset, live[pk]).items():
            if month <= as_of:
                total += sum((part for use, part in shares if use.project_id == project.pk), ZERO)
    return money_round(total)


# ---- closed months ----

def closed_ranges():
    from closing.models import Period, PeriodStatus

    return list(Period.objects.exclude(status__in=(PeriodStatus.OPEN, PeriodStatus.REOPENED)).values_list("start_date", "end_date"))


def closed_month(months, ranges=None):
    """The first of ``months`` (their first days, when depreciation is charged) that falls in a closed period, or None."""

    ranges = closed_ranges() if ranges is None else ranges
    return next((month for month in sorted(months) if any(start <= month <= end for start, end in ranges)), None)


def _guard(asset, before, after, words):
    """Refuse a change of uses that goes over 100% or moves a closed month."""

    for day in {use.start for use in after} | {month for month, _ in charged_months(asset)}:
        if sum((Decimal(use.share) for use in after if use.start <= day and (use.end is None or day <= use.end)), ZERO) > 100:
            raise ValidationError(words["over"].format(day=day))
    for month, _ in charged_months(asset):
        if sum((Decimal(use.share) * from_purchase.weight(month, use.start, use.end, use.basis) for use in after), ZERO) > 100 * from_purchase.days_in(month):
            raise ValidationError(words["over"].format(day=month.strftime("%Y-%m")))

    def by_project(uses):
        rows = {}
        for month, shares in parts(asset, uses).items():
            for use, part in shares:
                rows[month, use.project_id] = rows.get((month, use.project_id), ZERO) + part
        return rows

    old, new = by_project(before), by_project(after)
    month = closed_month({key[0] for key in set(old) | set(new) if old.get(key) != new.get(key)})
    if month is not None:
        raise ValidationError(words["closed"].format(month=month.strftime("%Y-%m")))


def _audit(asset, user, action, use, event=AuditEventType.UPDATE):
    AuditLog.objects.create(event_type=event, actor=user, module="fixed_assets", action=action, object_type="fixed_assets.FixedAsset", object_id=str(asset.pk),
                            after_data={"use": use.pk, "project": use.project_id, "share": str(use.share), "from": str(use.start), "to": str(use.end or ""), "basis": use.basis, "cancelled": use.cancelled})


def _locked(asset):
    return FixedAsset.objects.select_for_update(of=("self",)).get(pk=asset.pk)


@transaction.atomic
def add_use(asset, project, user, *, share, start, end=None, lang="ar"):
    from projects.models import Project
    from projects.services import OPEN

    words, typed = WORDS[lang], from_purchase.WORDS[lang]
    if not from_purchase.approver():
        raise ValidationError(words["off"])
    project = Project.objects.select_for_update().filter(pk=getattr(project, "pk", None)).first()  # before the asset, as ``end_uses`` does
    asset = _locked(asset)
    if asset.status != AssetStatus.ACTIVE:
        raise ValidationError(words["not_active"])
    if project is None or project.status not in OPEN:
        raise ValidationError(words["project"])
    share = Decimal(share).quantize(Decimal("0.01"))
    if not 1 <= share <= 100:
        raise ValidationError(typed["share"])
    if end is not None and end < start:
        raise ValidationError(words["end"])
    if start < asset.in_service_on:
        raise ValidationError(typed["project_before"])
    before = list(asset.uses.filter(cancelled=False))
    use = AssetUse(asset=asset, project=project, share=share, start=start, end=end, basis=from_purchase.config()["basis"], created_by=user)
    _guard(asset, before, before + [use], words)
    use.save()
    _audit(asset, user, "add_asset_use", use, AuditEventType.CREATE)
    return use


@transaction.atomic
def change_use(use, user, *, end=None, cancel=False, lang="ar"):
    """Set the day a use ends, or withdraw it."""

    from projects.models import Project
    from projects.services import OPEN

    words = WORDS[lang]
    project = Project.objects.select_for_update().get(pk=use.project_id)
    asset = _locked(use.asset)
    before = list(asset.uses.filter(cancelled=False))
    current = next((one for one in before if one.pk == use.pk), None)
    if current is None:
        raise ValidationError(words["gone"])
    if not cancel and (end is None or end < current.start):
        raise ValidationError(words["end"])
    if not cancel and project.status not in OPEN and current.end is not None and end > current.end:
        raise ValidationError(words["finished"])
    changed = AssetUse.objects.get(pk=use.pk)
    changed.end, changed.cancelled = current.end if cancel else end, cancel
    _guard(asset, before, [one for one in before if one.pk != use.pk] + ([] if cancel else [changed]), words)
    changed.save(update_fields=["end", "cancelled"])
    _audit(asset, user, "withdraw_asset_use" if cancel else "end_asset_use", changed)
    return changed


@transaction.atomic
def end_uses(project, user, lang="ar"):
    """The project (locked by the caller) is finished or cancelled: end its uses today, in every entity. Nothing it carried in an
    earlier month moves. When today's month is already closed the use runs to that month's end, because a closed month never
    changes. A use that had not begun is withdrawn. Returns how many were ended."""

    today, ended = timezone.localdate(), 0
    day = today
    if closed_month([today.replace(day=1)]) is not None:
        day = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    for use in AssetUse.objects.filter(project=project, cancelled=False).select_related("asset").order_by("asset_id", "pk"):
        if use.end is not None and use.end <= day:
            continue
        if use.start > day:
            change_use(use, user, cancel=True, lang=lang)
        else:
            change_use(use, user, end=day, lang=lang)
        ended += 1
    return ended
